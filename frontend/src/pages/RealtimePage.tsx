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
  const [networkRtt, setNetworkRtt] = useState<number | null>(null)
  const [serverPipelineLatency, setServerPipelineLatency] = useState<number | null>(null)
  const [queueWait, setQueueWait] = useState<number | null>(null)
  const [gpuWait, setGpuWait] = useState<number | null>(null)
  const [sessionCapacity, setSessionCapacity] = useState<number | null>(null)
  const [watermark, setWatermark] = useState<{
    watermark_id: string
    disclosure: string
  } | null>(null)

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
    setNetworkRtt(null)
    setServerPipelineLatency(null)
    setQueueWait(null)
    setGpuWait(null)
    setSessionCapacity(null)
    setWatermark(null)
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
          project_id: projectId || null,
          sample_rate: sampleRate,
          block_ms: BLOCK_MS,
          auth_token: ticket.token,
        }))
      }
      ws.onmessage = (e) => {
        if (typeof e.data === 'string') {
          const msg = JSON.parse(e.data)
          if (msg.type === 'ready') {
            if (
              typeof msg.synthetic_audio?.watermark_id !== 'string'
              || typeof msg.synthetic_audio?.disclosure !== 'string'
            ) {
              setMessage('The realtime worker did not provide a synthetic-audio disclosure.')
              setPhase('error')
              stop(false)
              return
            }
            setWatermark({
              watermark_id: msg.synthetic_audio.watermark_id,
              disclosure: msg.synthetic_audio.disclosure,
            })
            setGpuWait(Number.isFinite(msg.gpu_wait_ms) ? Math.round(msg.gpu_wait_ms) : null)
            setSessionCapacity(
              Number.isInteger(msg.concurrent_session_capacity)
                ? msg.concurrent_session_capacity
                : null,
            )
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
            setNetworkRtt(Math.round(performance.now() - msg.t))
          } else if (msg.type === 'audio_metrics') {
            if (Number.isFinite(msg.server_pipeline_ms)) {
              setServerPipelineLatency(Math.round(msg.server_pipeline_ms))
            }
            if (Number.isFinite(msg.queue_wait_ms)) {
              setQueueWait(Math.round(msg.queue_wait_ms))
            }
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
          <Link to={projectPath(projectId, 'speakers')} className="text-violet-300 underline underline-offset-2">
            {projectId ? 'project speakers' : 'speaker registry'}
          </Link>
          , use “Promote to voice profile” on a speaker, then open the Voice library and
          use “Curate data…” followed by “Queue RVC training”.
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
            {(serverPipelineLatency != null || networkRtt != null) && (
              <span
                className="ml-auto text-right font-mono text-xs text-zinc-400"
                title="Server audio timing covers receipt of one complete input block through converted output. Network RTT is measured separately and neither value includes browser playback buffering."
              >
                {serverPipelineLatency != null
                  ? `audio pipeline ${serverPipelineLatency} ms`
                  : 'audio pipeline measuring…'}
                {networkRtt != null ? <><br />network RTT {networkRtt} ms</> : null}
                {queueWait != null && queueWait >= BLOCK_MS
                  ? <><br /><span className="text-amber-300">queue {queueWait} ms</span></>
                  : null}
              </span>
            )}
          </div>

          {message && <ErrorNote error={message} />}

          <div className="rounded-md border border-amber-400/25 bg-amber-400/10 px-3 py-2 text-[11px] leading-relaxed text-amber-100">
            Live converted speech is synthetic audio. Studio continuously embeds its
            in-band marker before playback and supplies a signed disclosure in the
            session handshake.
            {watermark ? (
              <span className="ml-1 font-mono text-amber-300">
                marker {watermark.watermark_id.slice(0, 8)}
              </span>
            ) : null}
          </div>

          <p className="text-[11px] leading-relaxed text-zinc-600">
            Block size {BLOCK_MS} ms. First start loads the model (a few seconds). Reported
            audio-pipeline latency measures worker receipt through converted output; browser
            capture, network transit, and playback buffering are additional.
            This worker admits {sessionCapacity ?? 1} active GPU session at a time;
            additional sessions wait for the current session to end.
            {gpuWait != null && gpuWait > 0 ? ` This session waited ${gpuWait} ms for GPU ownership.` : ''}
            Uploaded and trained models are loaded only from Studio's content-addressed storage.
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
