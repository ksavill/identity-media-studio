import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AdvancedSection, AdvancedSummaryChip } from '../components/AdvancedSection'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { api } from '../lib/api'
import type {
  CaptureKind,
  CaptureParticipant,
  CaptureSessionOut,
} from '../lib/api'
import {
  captureExtension,
  capturePreset,
  captureStartBlockers,
  selectCaptureMime,
} from '../lib/captureCore.mjs'
import type { CaptureSources } from '../lib/captureCore.mjs'
import { loadCaptureBlob, saveCaptureChunk } from '../lib/captureStorage'
import { bytesToMB, formatDate, msToClock } from '../lib/format'
import { useProjectScope } from '../lib/projectScope'
import { showToast } from '../lib/toast'
import { useUploads } from '../lib/uploads'

type Phase =
  | 'idle'
  | 'preparing'
  | 'recording'
  | 'paused'
  | 'stopping'
  | 'error'

interface CaptureStats {
  chunkCount: number
  recordedBytes: number
  durationMs: number
}

const KINDS: Array<{ id: CaptureKind; label: string; detail: string }> = [
  { id: 'podcast', label: 'Podcast', detail: 'Microphone-first, high-quality audio' },
  { id: 'meeting', label: 'Meeting', detail: 'Shared display/tab audio plus microphone' },
  { id: 'interview', label: 'Interview', detail: 'Camera and microphone' },
  { id: 'screen', label: 'Screen', detail: 'Display with optional narration' },
  { id: 'camera', label: 'Camera', detail: 'Camera and microphone' },
  { id: 'voice_note', label: 'Voice note', detail: 'Fast microphone capture' },
]

function safeFilename(title: string): string {
  const normalized = title
    .trim()
    .replaceAll(/[^a-zA-Z0-9._-]+/g, '-')
    .replaceAll(/^-+|-+$/g, '')
    .slice(0, 120)
  return normalized || 'studio-capture'
}

function numberStat(capture: CaptureSessionOut, key: string): number {
  const value = capture.stats[key]
  return typeof value === 'number' && Number.isFinite(value) ? value : 0
}

export function CapturePage() {
  const { projectId: scopedProjectId, project } = useProjectScope()
  const projectId = scopedProjectId ?? ''
  const uploads = useUploads()
  const queryClient = useQueryClient()
  const [kind, setKind] = useState<CaptureKind>('podcast')
  const [title, setTitle] = useState('New podcast recording')
  const [participants, setParticipants] = useState<CaptureParticipant[]>([])
  const [sources, setSources] = useState<CaptureSources>(capturePreset('podcast'))
  const [audioQuality, setAudioQuality] = useState<'speech' | 'standard' | 'high'>('high')
  const [videoQuality, setVideoQuality] = useState<'720p' | '1080p'>('1080p')
  const [echoCancellation, setEchoCancellation] = useState(true)
  const [noiseSuppression, setNoiseSuppression] = useState(true)
  const [autoGainControl, setAutoGainControl] = useState(false)
  const [microphoneId, setMicrophoneId] = useState('')
  const [cameraId, setCameraId] = useState('')
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([])
  const [phase, setPhase] = useState<Phase>('idle')
  const [error, setError] = useState<unknown>(null)
  const [elapsedMs, setElapsedMs] = useState(0)
  const [recordedBytes, setRecordedBytes] = useState(0)
  const [meter, setMeter] = useState(0)
  const [recoveringId, setRecoveringId] = useState<string | null>(null)

  const previewRef = useRef<HTMLVideoElement>(null)
  const recorderRef = useRef<MediaRecorder | null>(null)
  const streamsRef = useRef<MediaStream[]>([])
  const outputRef = useRef<MediaStream | null>(null)
  const audioContextRef = useRef<AudioContext | null>(null)
  const analyserRef = useRef<AnalyserNode | null>(null)
  const captureRef = useRef<CaptureSessionOut | null>(null)
  const writeChainRef = useRef<Promise<void>>(Promise.resolve())
  const eventChainRef = useRef<Promise<void>>(Promise.resolve())
  const sequenceRef = useRef(0)
  const statsRef = useRef<CaptureStats>({
    chunkCount: 0,
    recordedBytes: 0,
    durationMs: 0,
  })
  const startAtRef = useRef(0)
  const pausedAtRef = useRef(0)
  const pausedTotalRef = useRef(0)
  const stopRequestedRef = useRef(false)

  const sessions = useQuery({
    queryKey: ['capture-sessions', projectId],
    queryFn: () => api.get<CaptureSessionOut[]>(
      `/projects/${projectId}/capture-sessions?limit=100`,
    ),
    enabled: !!projectId,
    refetchInterval: phase === 'idle' ? 15_000 : false,
  })

  const refreshDevices = async () => {
    if (!navigator.mediaDevices?.enumerateDevices) return
    setDevices(await navigator.mediaDevices.enumerateDevices())
  }

  useEffect(() => {
    void refreshDevices()
  }, [])

  const currentDuration = () => {
    if (!startAtRef.current) return 0
    const endpoint = pausedAtRef.current || performance.now()
    return Math.max(0, endpoint - startAtRef.current - pausedTotalRef.current)
  }

  const cleanupMedia = () => {
    streamsRef.current.forEach((stream) => stream.getTracks().forEach((track) => track.stop()))
    streamsRef.current = []
    outputRef.current?.getTracks().forEach((track) => track.stop())
    outputRef.current = null
    analyserRef.current = null
    void audioContextRef.current?.close()
    audioContextRef.current = null
    if (previewRef.current) previewRef.current.srcObject = null
  }

  useEffect(() => {
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (!['recording', 'paused', 'stopping'].includes(phase)) return
      event.preventDefault()
    }
    window.addEventListener('beforeunload', beforeUnload)
    return () => window.removeEventListener('beforeunload', beforeUnload)
  }, [phase])

  useEffect(() => {
    if (phase !== 'recording' && phase !== 'paused') return
    const timer = window.setInterval(() => {
      const duration = currentDuration()
      statsRef.current.durationMs = Math.round(duration)
      setElapsedMs(duration)
    }, 200)
    return () => window.clearInterval(timer)
  }, [phase])

  useEffect(() => {
    if (phase !== 'recording' || !analyserRef.current) {
      setMeter(0)
      return
    }
    let frame = 0
    const samples = new Uint8Array(analyserRef.current.fftSize)
    const update = () => {
      const analyser = analyserRef.current
      if (!analyser) return
      analyser.getByteTimeDomainData(samples)
      let energy = 0
      for (const sample of samples) {
        const centered = (sample - 128) / 128
        energy += centered * centered
      }
      setMeter(Math.min(1, Math.sqrt(energy / samples.length) * 4))
      frame = requestAnimationFrame(update)
    }
    frame = requestAnimationFrame(update)
    return () => cancelAnimationFrame(frame)
  }, [phase])

  useEffect(() => () => cleanupMedia(), [])

  const queueEvent = (
    event: 'pause' | 'resume' | 'heartbeat' | 'stop' | 'fail',
    values: Partial<{
      chunk_count: number
      recorded_bytes: number
      duration_ms: number
      mime_type: string
      reason: string
    }> = {},
  ): Promise<void> => {
    const run = eventChainRef.current.then(async () => {
      const capture = captureRef.current
      if (!capture) throw new Error('No active capture session.')
      const updated = await api.post<CaptureSessionOut>(
        `/capture-sessions/${capture.id}/events`,
        {
          event,
          expected_version: capture.version,
          ...values,
        },
      )
      captureRef.current = updated
    })
    eventChainRef.current = run.catch(() => undefined)
    return run
  }

  const acquireMedia = async (): Promise<MediaStream> => {
    if (!navigator.mediaDevices || typeof MediaRecorder === 'undefined') {
      throw new Error('This browser does not support secure media capture.')
    }
    const acquired: MediaStream[] = []
    try {
      let display: MediaStream | null = null
      if (sources.display) {
        display = await navigator.mediaDevices.getDisplayMedia({
          video: {
            frameRate: { ideal: 30, max: 60 },
            width: { ideal: videoQuality === '1080p' ? 1920 : 1280 },
            height: { ideal: videoQuality === '1080p' ? 1080 : 720 },
          },
          audio: sources.system_audio,
        })
        acquired.push(display)
      }
      let local: MediaStream | null = null
      if (sources.microphone || sources.camera) {
        local = await navigator.mediaDevices.getUserMedia({
          audio: sources.microphone ? {
            deviceId: microphoneId ? { exact: microphoneId } : undefined,
            channelCount: { ideal: audioQuality === 'speech' ? 1 : 2 },
            sampleRate: { ideal: 48_000 },
            echoCancellation,
            noiseSuppression,
            autoGainControl,
          } : false,
          video: sources.camera ? {
            deviceId: cameraId ? { exact: cameraId } : undefined,
            width: { ideal: videoQuality === '1080p' ? 1920 : 1280 },
            height: { ideal: videoQuality === '1080p' ? 1080 : 720 },
            frameRate: { ideal: 30, max: 60 },
          } : false,
        })
        acquired.push(local)
      }
      const videoTracks = sources.display
        ? (display?.getVideoTracks() ?? [])
        : (local?.getVideoTracks() ?? [])
      const audioTracks = [
        ...(sources.microphone ? (local?.getAudioTracks() ?? []) : []),
        ...(sources.system_audio ? (display?.getAudioTracks() ?? []) : []),
      ]
      const outputTracks: MediaStreamTrack[] = [...videoTracks]
      if (audioTracks.length > 0) {
        const context = new AudioContext({ sampleRate: 48_000 })
        audioContextRef.current = context
        const mixer = context.createGain()
        const analyser = context.createAnalyser()
        analyser.fftSize = 1024
        const destination = context.createMediaStreamDestination()
        for (const track of audioTracks) {
          context.createMediaStreamSource(new MediaStream([track])).connect(mixer)
        }
        mixer.connect(analyser)
        analyser.connect(destination)
        analyserRef.current = analyser
        await context.resume()
        outputTracks.push(...destination.stream.getAudioTracks())
      }
      if (outputTracks.length === 0) throw new Error('No capturable tracks were provided.')
      streamsRef.current = acquired
      const output = new MediaStream(outputTracks)
      outputRef.current = output
      if (previewRef.current) {
        previewRef.current.srcObject = output
        await previewRef.current.play().catch(() => undefined)
      }
      await refreshDevices()
      return output
    } catch (caught) {
      acquired.forEach((stream) => stream.getTracks().forEach((track) => track.stop()))
      throw caught
    }
  }

  const finalizeRecording = async () => {
    try {
      await writeChainRef.current
      const recorder = recorderRef.current
      const mimeType = recorder?.mimeType || String(captureRef.current?.stats.mime_type ?? '')
      const stats = {
        chunk_count: statsRef.current.chunkCount,
        recorded_bytes: statsRef.current.recordedBytes,
        duration_ms: Math.round(currentDuration()),
        mime_type: mimeType,
      }
      if (captureRef.current?.status === 'recording' || captureRef.current?.status === 'paused') {
        await queueEvent('stop', stats)
      }
      const capture = captureRef.current
      if (!capture) throw new Error('Capture session was lost before finalization.')
      const blob = await loadCaptureBlob(capture.id, mimeType)
      if (!blob || blob.size === 0) {
        throw new Error('The browser did not produce any recording data.')
      }
      const hasVideo = sources.camera || sources.display
      const extension = captureExtension(mimeType, hasVideo)
      const filename = `${safeFilename(capture.title)}-${new Date().toISOString().replaceAll(/[:.]/g, '-')}.${extension}`
      uploads.enqueueCapture(
        projectId,
        new File([blob], filename, { type: mimeType }),
        capture.id,
      )
      showToast('ok', 'Recording saved locally and queued for ingest.')
      setPhase('idle')
      setElapsedMs(0)
      setRecordedBytes(0)
      captureRef.current = null
      void queryClient.invalidateQueries({ queryKey: ['capture-sessions', projectId] })
    } catch (caught) {
      const capture = captureRef.current
      if (capture?.status === 'recording' || capture?.status === 'paused') {
        void queueEvent('fail', {
          chunk_count: statsRef.current.chunkCount,
          recorded_bytes: statsRef.current.recordedBytes,
          duration_ms: Math.round(currentDuration()),
          reason: caught instanceof Error ? caught.message : String(caught),
        }).catch(() => undefined)
      }
      setError(caught)
      setPhase('error')
    } finally {
      recorderRef.current = null
      cleanupMedia()
      stopRequestedRef.current = false
    }
  }

  const startRecording = async () => {
    const blockers = captureStartBlockers({
      sources,
    })
    if (!title.trim()) blockers.unshift('Enter a recording title.')
    if (blockers.length > 0) {
      setError(blockers.join(' '))
      return
    }
    setPhase('preparing')
    setError(null)
    let created: CaptureSessionOut | null = null
    try {
      const output = await acquireMedia()
      const hasVideo = output.getVideoTracks().length > 0
      const mimeType = selectCaptureMime(
        hasVideo,
        (candidate) => MediaRecorder.isTypeSupported(candidate),
      )
      created = await api.post<CaptureSessionOut>(
        `/projects/${projectId}/capture-sessions`,
        {
          title: title.trim(),
          kind,
          participants,
          sources,
          capture_settings: {
            audio_quality: audioQuality,
            video_quality: videoQuality,
            echo_cancellation: echoCancellation,
            noise_suppression: noiseSuppression,
            auto_gain_control: autoGainControl,
          },
          client_info: {
            media_recorder: true,
            persisted_chunks: 'indexeddb',
            requested_mime_type: mimeType || 'browser-default',
          },
        },
      )
      created = await api.post<CaptureSessionOut>(
        `/capture-sessions/${created.id}/events`,
        { event: 'start', expected_version: created.version, mime_type: mimeType || undefined },
      )
      captureRef.current = created
      sequenceRef.current = 0
      statsRef.current = { chunkCount: 0, recordedBytes: 0, durationMs: 0 }
      writeChainRef.current = Promise.resolve()
      eventChainRef.current = Promise.resolve()
      startAtRef.current = performance.now()
      pausedAtRef.current = 0
      pausedTotalRef.current = 0
      stopRequestedRef.current = false

      const recorder = new MediaRecorder(output, {
        ...(mimeType ? { mimeType } : {}),
        audioBitsPerSecond: audioQuality === 'high' ? 192_000 : audioQuality === 'standard' ? 128_000 : 64_000,
        ...(hasVideo ? { videoBitsPerSecond: videoQuality === '1080p' ? 6_000_000 : 3_000_000 } : {}),
      })
      recorderRef.current = recorder
      recorder.ondataavailable = (event) => {
        if (event.data.size === 0 || !captureRef.current) return
        const captureId = captureRef.current.id
        const sequence = sequenceRef.current
        sequenceRef.current += 1
        statsRef.current.chunkCount += 1
        statsRef.current.recordedBytes += event.data.size
        statsRef.current.durationMs = Math.round(currentDuration())
        setRecordedBytes(statsRef.current.recordedBytes)
        writeChainRef.current = writeChainRef.current.then(
          () => saveCaptureChunk(captureId, sequence, event.data),
        )
        if (statsRef.current.chunkCount % 3 === 0) {
          void writeChainRef.current.then(() => queueEvent('heartbeat', {
            chunk_count: statsRef.current.chunkCount,
            recorded_bytes: statsRef.current.recordedBytes,
            duration_ms: statsRef.current.durationMs,
            mime_type: recorder.mimeType,
          })).catch(setError)
        }
      }
      recorder.onerror = () => {
        setError(new Error('The browser recorder reported a capture failure.'))
        if (recorder.state !== 'inactive') recorder.stop()
      }
      recorder.onstop = () => void finalizeRecording()
      output.getVideoTracks().forEach((track) => {
        track.addEventListener('ended', () => {
          if (recorder.state !== 'inactive' && !stopRequestedRef.current) {
            stopRequestedRef.current = true
            setPhase('stopping')
            recorder.stop()
          }
        })
      })
      recorder.start(5_000)
      setPhase('recording')
    } catch (caught) {
      if (created) {
        const event = created.status === 'draft'
          ? 'abandon'
          : (created.status === 'recording' || created.status === 'paused' ? 'fail' : null)
        if (event) {
          void api.post(`/capture-sessions/${created.id}/events`, {
            event,
            expected_version: created.version,
            reason: caught instanceof Error ? caught.message : String(caught),
          }).catch(() => undefined)
        }
      }
      setError(caught)
      setPhase('error')
      cleanupMedia()
    }
  }

  const pauseRecording = async () => {
    const recorder = recorderRef.current
    if (!recorder || recorder.state !== 'recording') return
    try {
      await queueEvent('pause', {
        chunk_count: statsRef.current.chunkCount,
        recorded_bytes: statsRef.current.recordedBytes,
        duration_ms: Math.round(currentDuration()),
      })
      recorder.pause()
      pausedAtRef.current = performance.now()
      setPhase('paused')
    } catch (caught) {
      setError(caught)
    }
  }

  const resumeRecording = async () => {
    const recorder = recorderRef.current
    if (!recorder || recorder.state !== 'paused') return
    try {
      await queueEvent('resume')
      pausedTotalRef.current += performance.now() - pausedAtRef.current
      pausedAtRef.current = 0
      recorder.resume()
      setPhase('recording')
    } catch (caught) {
      setError(caught)
    }
  }

  const stopRecording = () => {
    const recorder = recorderRef.current
    if (!recorder || recorder.state === 'inactive' || stopRequestedRef.current) return
    stopRequestedRef.current = true
    setPhase('stopping')
    recorder.stop()
  }

  const recoverSession = async (capture: CaptureSessionOut) => {
    setRecoveringId(capture.id)
    setError(null)
    try {
      let current = capture
      if (current.status === 'uploading') {
        const uploadId = typeof current.stats.upload_id === 'string'
          ? current.stats.upload_id
          : null
        if (uploadId) {
          try {
            await api.del(`/media/uploads/${uploadId}`)
          } catch {
            current = await api.post<CaptureSessionOut>(
              `/capture-sessions/${current.id}/events`,
              { event: 'upload_canceled', expected_version: current.version },
            )
          }
          current = await api.get<CaptureSessionOut>(`/capture-sessions/${current.id}`)
        } else {
          current = await api.post<CaptureSessionOut>(
            `/capture-sessions/${current.id}/events`,
            { event: 'upload_canceled', expected_version: current.version },
          )
        }
      }
      const mimeType = typeof current.stats.mime_type === 'string'
        ? current.stats.mime_type
        : (current.sources.camera || current.sources.display ? 'video/webm' : 'audio/webm')
      const blob = await loadCaptureBlob(current.id, mimeType)
      if (!blob || blob.size === 0) throw new Error('No local chunks exist in this browser.')
      if (current.status === 'recording' || current.status === 'paused') {
        current = await api.post<CaptureSessionOut>(
          `/capture-sessions/${current.id}/events`,
          {
            event: 'stop',
            expected_version: current.version,
            chunk_count: numberStat(current, 'chunk_count'),
            recorded_bytes: blob.size,
            duration_ms: numberStat(current, 'duration_ms'),
            mime_type: mimeType,
          },
        )
      }
      if (current.status !== 'stopped' && current.status !== 'failed') {
        throw new Error(`Capture cannot be recovered while it is ${current.status}.`)
      }
      const hasVideo = current.sources.camera || current.sources.display
      const extension = captureExtension(mimeType, hasVideo)
      uploads.enqueueCapture(
        projectId,
        new File(
          [blob],
          `${safeFilename(current.title)}-recovered.${extension}`,
          { type: mimeType },
        ),
        current.id,
      )
      showToast('ok', 'Recovered local recording queued for upload.')
      void queryClient.invalidateQueries({ queryKey: ['capture-sessions', projectId] })
    } catch (caught) {
      setError(caught)
    } finally {
      setRecoveringId(null)
    }
  }

  if (!projectId) {
    return <Empty>Open a project to create a recording.</Empty>
  }

  const locked = phase !== 'idle' && phase !== 'error'
  const microphones = devices.filter((device) => device.kind === 'audioinput')
  const cameras = devices.filter((device) => device.kind === 'videoinput')

  const presetSources = capturePreset(kind)
  const optionChips: string[] = []
  if ((['microphone', 'camera', 'display', 'system_audio'] as const)
    .some((key) => sources[key] !== presetSources[key])) optionChips.push('Custom sources')
  if (sources.microphone && microphoneId) optionChips.push('Specific microphone')
  if (sources.camera && cameraId) optionChips.push('Specific camera')
  if (audioQuality !== 'high') optionChips.push(`Audio: ${audioQuality}`)
  if ((sources.camera || sources.display) && videoQuality !== '1080p') optionChips.push('Video: 720p')
  if (sources.microphone && !echoCancellation) optionChips.push('Echo cancellation off')
  if (sources.microphone && !noiseSuppression) optionChips.push('Noise suppression off')
  if (sources.microphone && autoGainControl) optionChips.push('Auto gain on')

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="Live capture"
        sub={`Record meetings, podcasts, interviews, camera, screen, or voice notes directly into ${project?.name ?? 'this project'}.`}
        actions={<Link className="btn" to={`/projects/${projectId}`}>Open library</Link>}
      />

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1.4fr)_minmax(320px,0.8fr)]">
        <section className="card overflow-hidden">
          <div className="border-b border-edge px-5 py-4">
            <SectionTitle>Capture setup</SectionTitle>
            <div className="grid gap-2 sm:grid-cols-3">
              {KINDS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  disabled={locked}
                  className={`rounded-lg border px-3 py-2 text-left ${kind === item.id ? 'border-violet-400/60 bg-violet-400/10' : 'border-edge bg-ink/40 hover:border-edge2'}`}
                  onClick={() => {
                    setKind(item.id)
                    setSources(capturePreset(item.id))
                    setTitle(`New ${item.label.toLowerCase()} recording`)
                  }}
                >
                  <div className="text-sm font-medium text-zinc-200">{item.label}</div>
                  <div className="mt-0.5 text-[11px] text-zinc-500">{item.detail}</div>
                </button>
              ))}
            </div>
          </div>

          <div className="space-y-5 p-5">
            <label className="block">
              <span className="text-xs text-zinc-500">Recording title</span>
              <input
                className="input mt-1 w-full"
                value={title}
                disabled={locked}
                maxLength={300}
                onChange={(event) => setTitle(event.target.value)}
              />
            </label>

            <AdvancedSection
              id="capture.options"
              label="Input & quality options"
              summary={optionChips.length > 0 ? optionChips.map((chip) => (
                <AdvancedSummaryChip key={chip}>{chip}</AdvancedSummaryChip>
              )) : undefined}
            >
              <div className="space-y-5">
                <div>
                  <SectionTitle>Sources</SectionTitle>
                  <div className="grid gap-2 sm:grid-cols-2">
                    {([
                      ['microphone', 'Microphone'],
                      ['camera', 'Camera'],
                      ['display', 'Screen, window, or tab'],
                      ['system_audio', 'System or shared-tab audio'],
                    ] as const).map(([key, label]) => (
                      <label key={key} className="flex items-center gap-2 rounded-lg border border-edge bg-ink/40 px-3 py-2 text-sm text-zinc-300">
                        <input
                          type="checkbox"
                          checked={sources[key]}
                          disabled={locked || (key === 'system_audio' && !sources.display)}
                          onChange={(event) => {
                            const checked = event.target.checked
                            setSources((current) => {
                              if (key === 'camera' && checked) {
                                return { ...current, camera: true, display: false, system_audio: false }
                              }
                              if (key === 'display' && checked) {
                                return { ...current, display: true, camera: false }
                              }
                              if (key === 'display' && !checked) {
                                return { ...current, display: false, system_audio: false }
                              }
                              return { ...current, [key]: checked }
                            })
                          }}
                        />
                        {label}
                      </label>
                    ))}
                  </div>
                  {sources.system_audio ? (
                    <p className="mt-2 text-[11px] text-amber-300">
                      Browser and operating-system support varies. Choose “share tab audio”
                      or the equivalent in the browser picker; Studio records only tracks
                      the browser actually grants.
                    </p>
                  ) : null}
                </div>

                <div className="grid gap-3 sm:grid-cols-2">
                  {sources.microphone ? (
                    <label>
                      <span className="text-xs text-zinc-500">Microphone</span>
                      <select className="input mt-1 w-full" disabled={locked} value={microphoneId} onChange={(event) => setMicrophoneId(event.target.value)}>
                        <option value="">Browser default</option>
                        {microphones.map((device, index) => (
                          <option key={device.deviceId} value={device.deviceId}>
                            {device.label || `Microphone ${index + 1}`}
                          </option>
                        ))}
                      </select>
                    </label>
                  ) : null}
                  {sources.camera ? (
                    <label>
                      <span className="text-xs text-zinc-500">Camera</span>
                      <select className="input mt-1 w-full" disabled={locked} value={cameraId} onChange={(event) => setCameraId(event.target.value)}>
                        <option value="">Browser default</option>
                        {cameras.map((device, index) => (
                          <option key={device.deviceId} value={device.deviceId}>
                            {device.label || `Camera ${index + 1}`}
                          </option>
                        ))}
                      </select>
                    </label>
                  ) : null}
                  <label>
                    <span className="text-xs text-zinc-500">Audio quality</span>
                    <select className="input mt-1 w-full" disabled={locked} value={audioQuality} onChange={(event) => setAudioQuality(event.target.value as typeof audioQuality)}>
                      <option value="high">High · 48 kHz / 192 kb/s target</option>
                      <option value="standard">Standard · 128 kb/s target</option>
                      <option value="speech">Speech · mono / 64 kb/s target</option>
                    </select>
                  </label>
                  {(sources.camera || sources.display) ? (
                    <label>
                      <span className="text-xs text-zinc-500">Video quality</span>
                      <select className="input mt-1 w-full" disabled={locked} value={videoQuality} onChange={(event) => setVideoQuality(event.target.value as typeof videoQuality)}>
                        <option value="1080p">1080p target</option>
                        <option value="720p">720p target</option>
                      </select>
                    </label>
                  ) : null}
                </div>

                {sources.microphone ? (
                  <div className="flex flex-wrap gap-4 text-xs text-zinc-400">
                    <label className="flex items-center gap-2"><input type="checkbox" disabled={locked} checked={echoCancellation} onChange={(event) => setEchoCancellation(event.target.checked)} />Echo cancellation</label>
                    <label className="flex items-center gap-2"><input type="checkbox" disabled={locked} checked={noiseSuppression} onChange={(event) => setNoiseSuppression(event.target.checked)} />Noise suppression</label>
                    <label className="flex items-center gap-2"><input type="checkbox" disabled={locked} checked={autoGainControl} onChange={(event) => setAutoGainControl(event.target.checked)} />Automatic gain</label>
                  </div>
                ) : null}
              </div>
            </AdvancedSection>

            <AdvancedSection
              id="capture.participants"
              label="Participants"
              summary={participants.length > 0 ? (
                <AdvancedSummaryChip>
                  {participants.length} participant{participants.length === 1 ? '' : 's'}
                </AdvancedSummaryChip>
              ) : undefined}
            >
              <div className="mb-3 flex justify-end">
                <button
                  type="button"
                  className="btn"
                  disabled={locked || participants.length >= 100}
                  onClick={() => setParticipants((current) => [
                    ...current,
                    { display_name: '', role: 'participant' },
                  ])}
                >
                  Add participant
                </button>
              </div>
              {participants.length === 0 ? (
                <p className="text-xs text-zinc-500">
                  No roster added.
                </p>
              ) : (
                <div className="space-y-2">
                  {participants.map((participant, index) => (
                    <div key={`${index}-${participant.display_name}`} className="grid gap-2 rounded-lg border border-edge bg-ink/40 p-2 sm:grid-cols-[1fr_0.8fr_auto]">
                      <input className="input" disabled={locked} placeholder="Display name" value={participant.display_name} onChange={(event) => setParticipants((current) => current.map((row, rowIndex) => rowIndex === index ? { ...row, display_name: event.target.value } : row))} />
                      <input className="input" disabled={locked} placeholder="Role" value={participant.role} onChange={(event) => setParticipants((current) => current.map((row, rowIndex) => rowIndex === index ? { ...row, role: event.target.value } : row))} />
                      <button type="button" className="btn btn-danger" disabled={locked} onClick={() => setParticipants((current) => current.filter((_, rowIndex) => rowIndex !== index))}>Remove</button>
                    </div>
                  ))}
                </div>
              )}
            </AdvancedSection>

            {(sources.camera || sources.display || locked) ? (
              <div className="overflow-hidden rounded-xl border border-edge bg-black">
                <video ref={previewRef} muted playsInline className="aspect-video w-full object-contain" />
              </div>
            ) : null}

            <div className="rounded-lg border border-edge bg-ink/50 p-4">
              <div className="flex flex-wrap items-center gap-3">
                <span className={`h-3 w-3 rounded-full ${phase === 'recording' ? 'animate-pulse bg-red-400' : phase === 'paused' ? 'bg-amber-300' : 'bg-zinc-600'}`} />
                <span className="font-mono text-lg text-zinc-100">{msToClock(elapsedMs, true)}</span>
                <span className="text-xs capitalize text-zinc-500">{phase}</span>
                <span className="ml-auto text-xs text-zinc-500">{bytesToMB(recordedBytes)}</span>
              </div>
              <div
                className="mt-3 h-2 overflow-hidden rounded-full bg-edge"
                role="meter"
                aria-label="Live input level"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.round(meter * 100)}
              >
                <div aria-hidden="true" className="h-full bg-emerald-400 transition-[width] duration-75" style={{ width: `${Math.round(meter * 100)}%` }} />
              </div>
              <div className="mt-4 flex flex-wrap gap-2">
                {phase === 'idle' || phase === 'error' ? (
                  <button type="button" className="btn btn-accent" onClick={() => void startRecording()}>
                    Start recording
                  </button>
                ) : null}
                {phase === 'recording' ? (
                  <button type="button" className="btn" onClick={() => void pauseRecording()}>Pause</button>
                ) : null}
                {phase === 'paused' ? (
                  <button type="button" className="btn btn-accent" onClick={() => void resumeRecording()}>Resume</button>
                ) : null}
                {phase === 'recording' || phase === 'paused' ? (
                  <button type="button" className="btn btn-danger" onClick={stopRecording}>Stop and upload</button>
                ) : null}
                {phase === 'preparing' || phase === 'stopping' ? (
                  <span className="text-xs text-zinc-500">
                    {phase === 'preparing' ? 'Waiting for browser permission…' : 'Persisting final chunks…'}
                  </span>
                ) : null}
              </div>
            </div>
            {error ? <ErrorNote error={error} /> : null}
          </div>
        </section>

        <aside>
          <SectionTitle>Recent capture sessions</SectionTitle>
          {sessions.isLoading ? <Loading /> : sessions.error ? <ErrorNote error={sessions.error} /> : null}
          {!sessions.isLoading && !(sessions.data?.length ?? 0) ? (
            <Empty>No recording sessions yet.</Empty>
          ) : (
            <div className="space-y-2">
              {(sessions.data ?? []).map((capture) => {
                const canRecover = ['recording', 'paused', 'stopped', 'uploading', 'failed'].includes(capture.status)
                return (
                  <div key={capture.id} className="card p-3">
                    <div className="flex items-start gap-2">
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-sm font-medium text-zinc-200">{capture.title}</div>
                        <div className="mt-1 flex flex-wrap gap-1.5 text-[10px]">
                          <span className="rounded-full bg-violet-400/10 px-2 py-0.5 text-violet-300">{capture.kind}</span>
                          <span className="rounded-full bg-zinc-700/50 px-2 py-0.5 text-zinc-400">{capture.status}</span>
                        </div>
                      </div>
                      <span className="font-mono text-[10px] text-zinc-600">v{capture.version}</span>
                    </div>
                    <div className="mt-2 grid grid-cols-2 gap-1 text-[11px] text-zinc-500">
                      <span>{msToClock(numberStat(capture, 'duration_ms'), true)}</span>
                      <span className="text-right">{bytesToMB(numberStat(capture, 'recorded_bytes'))}</span>
                      <span>{capture.participants.length} participant{capture.participants.length === 1 ? '' : 's'}</span>
                      <span className="text-right">{formatDate(capture.created_at)}</span>
                    </div>
                    <div className="mt-3 flex justify-end gap-2">
                      {capture.media_file_id ? (
                        <Link className="btn" to={`/media/${capture.media_file_id}`}>Open media</Link>
                      ) : null}
                      {canRecover ? (
                        <button type="button" className="btn" disabled={recoveringId === capture.id || locked} onClick={() => void recoverSession(capture)}>
                          {recoveringId === capture.id ? 'Recovering…' : 'Recover local recording'}
                        </button>
                      ) : null}
                    </div>
                  </div>
                )
              })}
            </div>
          )}

          <div className="mt-4 rounded-lg border border-edge bg-ink/40 p-3 text-[11px] leading-relaxed text-zinc-500">
            Your recording is saved to this browser as it happens — if the tab crashes,
            you can recover it here. Recovery works only in this browser profile.
          </div>
        </aside>
      </div>
    </div>
  )
}
