// Realtime voice conversion (phase 7): mic → worker WebSocket (RVC on GPU) → playback,
// with a live latency meter. Requires a trained RVC profile and the Compose GPU worker.

import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { RealtimeTokenOut, VoiceProfileOut } from '../lib/api'
import { projectPath, useProjectScope } from '../lib/projectScope'
import { Empty, ErrorNote, Loading, PageHeader } from '../components/bits'

type Phase = 'idle' | 'connecting' | 'loading' | 'live' | 'error'

const BLOCK_MS = 250
// The API relays this same-origin socket to the private Compose GPU worker.
function wsUrl(): string {
  const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${protocol}://${window.location.host}/api/v1/realtime`
}

export function RealtimePage() {
  const { projectId, project } = useProjectScope()
  const profiles = useQuery({
    queryKey: ['voice-profiles'],
    queryFn: () => api.get<VoiceProfileOut[]>('/voice-profiles'),
  })
  const trained = (profiles.data ?? []).filter(
    (p) => ['rvc-native', 'rvc-applio'].includes(p.engine_id ?? '') && p.status === 'ready',
  )

  const [profileId, setProfileId] = useState('')
  const [phase, setPhase] = useState<Phase>('idle')
  const [message, setMessage] = useState('')
  const [latency, setLatency] = useState<number | null>(null)

  const ctxRef = useRef<AudioContext | null>(null)
  const wsRef = useRef<WebSocket | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const playbackRef = useRef<AudioWorkletNode | null>(null)
  const pingRef = useRef<number | undefined>(undefined)

  useEffect(() => {
    if (trained.length && !profileId) setProfileId(trained[0].id)
  }, [trained, profileId])

  const stop = (resetPhase = true) => {
    window.clearInterval(pingRef.current)
    wsRef.current?.close()
    wsRef.current = null
    streamRef.current?.getTracks().forEach((t) => t.stop())
    streamRef.current = null
    ctxRef.current?.close()
    ctxRef.current = null
    playbackRef.current = null
    if (resetPhase) setPhase('idle')
    setLatency(null)
  }

  useEffect(() => () => stop(), [])

  const start = async () => {
    try {
      setPhase('connecting')
      setMessage('')
      const ticket = await api.post<RealtimeTokenOut>('/auth/realtime-token')
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      })
      streamRef.current = stream
      const ctx = new AudioContext()
      ctxRef.current = ctx
      await ctx.audioWorklet.addModule('/rt-worklets.js')
      const sampleRate = ctx.sampleRate
      const blockSize = Math.round((sampleRate * BLOCK_MS) / 1000)

      const source = ctx.createMediaStreamSource(stream)
      const capture = new AudioWorkletNode(ctx, 'capture-processor', {
        processorOptions: { blockSize },
      })
      const playback = new AudioWorkletNode(ctx, 'playback-processor')
      playbackRef.current = playback
      source.connect(capture)
      playback.connect(ctx.destination)

      const ws = new WebSocket(wsUrl())
      ws.binaryType = 'arraybuffer'
      wsRef.current = ws

      ws.onopen = () => {
        setPhase('loading')
        ws.send(JSON.stringify({
          profile_id: profileId,
          sample_rate: sampleRate,
          block_ms: BLOCK_MS,
          auth_token: ticket.token,
        }))
      }
      ws.onmessage = (e) => {
        if (typeof e.data === 'string') {
          const msg = JSON.parse(e.data)
          if (msg.type === 'ready') {
            setPhase('live')
            capture.port.onmessage = (ev: MessageEvent<Int16Array>) => {
              if (ws.readyState === WebSocket.OPEN) {
                // Copy out of the (possibly Shared) worklet buffer into a plain ArrayBuffer.
                ws.send(new Uint8Array(ev.data.buffer as ArrayBuffer).slice().buffer)
              }
            }
            pingRef.current = window.setInterval(() => {
              if (ws.readyState === WebSocket.OPEN)
                ws.send(JSON.stringify({ type: 'ping', t: performance.now() }))
            }, 1000)
          } else if (msg.type === 'pong') {
            setLatency(Math.round(performance.now() - msg.t))
          } else if (msg.type === 'error') {
            setMessage(msg.message)
            setPhase('error')
            stop(false)
          }
        } else {
          playback.port.postMessage(new Int16Array(e.data as ArrayBuffer))
        }
      }
      ws.onerror = () => {
        setMessage(
          'WebSocket failed. Is the Compose GPU worker running and healthy?',
        )
        setPhase('error')
      }
      ws.onclose = () => setPhase((p) => (p === 'error' ? p : 'idle'))
    } catch (err) {
      setMessage(err instanceof Error ? err.message : String(err))
      setPhase('error')
      stop(false)
    }
  }

  if (profiles.isLoading) return <Loading />
  if (profiles.error) return <ErrorNote error={profiles.error} />

  return (
    <div className="mx-auto max-w-2xl">
      <PageHeader
        title={projectId ? 'Project realtime' : 'Realtime lab'}
        sub={projectId
          ? `Live RVC monitoring for ${project?.name ?? 'this project'}, using a ready voice from its workspace catalog.`
          : 'Test any trained RVC voice live before using it in a project render.'}
      />

      {trained.length === 0 ? (
        <Empty>
          No trained RVC profiles yet. Go to the{' '}
          <Link to={projectPath(projectId, 'speakers')} className="text-violet-300 hover:underline">
            {projectId ? 'project speakers' : 'speaker registry'}
          </Link>
          , promote a speaker, and check “also train an RVC model”.
        </Empty>
      ) : (
        <div className="card space-y-4 px-5 py-5">
          <label className="block">
            <span className="text-xs text-zinc-500">Voice profile</span>
            <select
              className="input mt-1 w-full"
              value={profileId}
              disabled={phase !== 'idle' && phase !== 'error'}
              onChange={(e) => setProfileId(e.target.value)}
            >
              {trained.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>

          <div className="flex items-center gap-3">
            {phase === 'idle' || phase === 'error' ? (
              <button className="btn btn-accent" disabled={!profileId} onClick={start}>
                ● Start
              </button>
            ) : (
              <button className="btn" onClick={() => stop()}>
                ■ Stop
              </button>
            )}
            <StatusPill phase={phase} />
            {latency != null && (
              <span className="ml-auto font-mono text-xs text-zinc-400" title="mic → converted → back round-trip">
                round-trip ~{latency} ms
              </span>
            )}
          </div>

          {message && <ErrorNote error={message} />}

          <p className="text-[11px] leading-relaxed text-zinc-600">
            Block size {BLOCK_MS} ms. First start loads the model (a few seconds). With the
            V4 managed SOLA engine, latency is ~120 ms and keeps up with live speech.
            Uploaded and trained models are loaded only from V4's content-addressed storage.
            Headphones recommended to avoid a feedback loop.
          </p>
        </div>
      )}
    </div>
  )
}

function StatusPill({ phase }: { phase: Phase }) {
  const map: Record<Phase, [string, string]> = {
    idle: ['idle', 'bg-zinc-500/20 text-zinc-400'],
    connecting: ['connecting…', 'bg-amber-400/20 text-amber-300 animate-pulse'],
    loading: ['loading model…', 'bg-amber-400/20 text-amber-300 animate-pulse'],
    live: ['● live', 'bg-emerald-400/20 text-emerald-300'],
    error: ['error', 'bg-red-400/20 text-red-300'],
  }
  const [label, cls] = map[phase]
  return <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${cls}`}>{label}</span>
}
