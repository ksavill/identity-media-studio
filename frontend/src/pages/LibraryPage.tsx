import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { API_BASE, api, transcriptExportUrl } from '../lib/api'
import type { JobOut, MediaCollectionOut, MediaContactSheetOut, MediaOut, MediaPreset, ProjectOut } from '../lib/api'
import { bytesToMB, formatBytes, formatDate, msToClock } from '../lib/format'
import { StatusChip } from '../components/StatusChip'
import { AdvancedSection, AdvancedSummaryChip } from '../components/AdvancedSection'
import { ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { ConfirmDialog, DialogFrame, TextPromptDialog } from '../components/Dialog'
import { DropdownMenu, MenuDivider, MenuHeading, MenuItem } from '../components/Menu'
import { showToast } from '../lib/toast'
import { useUploads } from '../lib/uploads'
import { uploadStorageEstimate } from '../lib/uploadStorageEstimate.mjs'

interface MediaProcessAction {
  id: string
  preset: MediaPreset
  label: string
  params: Record<string, unknown>
  hint?: string
}

const DIARIZATION_PIPELINE: MediaProcessAction = {
  id: 'diarization_pipeline',
  preset: 'run_pipeline',
  label: 'Processing',
  params: {},
}

const TRANSCRIBE_AUDIO: MediaProcessAction = {
  id: 'transcribe',
  preset: 'transcribe',
  label: 'Transcribe audio',
  params: {},
}

const EXPORT_SPEAKERS: MediaProcessAction = {
  id: 'export_speakers',
  preset: 'export_speakers',
  label: 'Export speakers',
  params: {},
}

const ISOLATE_VOCALS: MediaProcessAction = {
  id: 'isolate_vocals',
  preset: 'isolate',
  label: 'Isolate vocals (create stems)',
  params: {},
  hint: 'Creates separate isolated-vocals and background tracks as new derived files. The original audio is never modified.',
}

const RESTORATION_ACTIONS: MediaProcessAction[] = [
  {
    id: 'cleanup_dialogue',
    preset: 'cleanup_dialogue',
    label: 'Clean up dialogue',
    params: {},
    hint: 'Balanced denoise, dereverberation, clipping repair, and 60 Hz hum removal.',
  },
  {
    id: 'denoise_audio',
    preset: 'denoise_audio',
    label: 'Denoise',
    params: {},
  },
  {
    id: 'dereverb_audio',
    preset: 'dereverb_audio',
    label: 'Reduce reverberation',
    params: {},
  },
  {
    id: 'declip_audio',
    preset: 'declip_audio',
    label: 'Repair clipping',
    params: {},
  },
  {
    id: 'remove_audio_hum_60',
    preset: 'remove_audio_hum',
    label: 'Remove 60 Hz hum',
    params: { hum_frequency: 60 },
  },
  {
    id: 'remove_audio_hum_50',
    preset: 'remove_audio_hum',
    label: 'Remove 50 Hz hum',
    params: { hum_frequency: 50 },
  },
  {
    id: 'restore_audio',
    preset: 'restore_audio',
    label: 'Full restoration',
    params: {},
    hint: 'Stronger combined repair; audition the derived output for artifacts.',
  },
]

const ANALYZE_AUDIO_EVENTS: MediaProcessAction = {
  id: 'analyze_audio_events',
  preset: 'analyze_audio_events',
  label: 'Detect music, applause & silence',
  params: {},
  hint: 'Create time-bounded, player-linked audio event evidence.',
}

const ANALYZE_TRANSCRIPT_SAFETY: MediaProcessAction = {
  id: 'analyze_transcript_safety',
  preset: 'analyze_transcript_safety',
  label: 'Screen transcript risks',
  params: {},
  hint: 'Find structured PII, profanity, and sensitive-topic review flags without storing matched PII text.',
}

const LOUDNESS_ACTIONS: MediaProcessAction[] = [
  {
    id: 'normalize_podcast',
    preset: 'normalize_podcast',
    label: 'Podcast (-19 mono / -16 stereo LUFS)',
    params: {},
  },
  {
    id: 'normalize_streaming',
    preset: 'normalize_streaming',
    label: 'Streaming (-14 LUFS)',
    params: {},
  },
  {
    id: 'normalize_broadcast',
    preset: 'normalize_broadcast',
    label: 'Broadcast (-23 LUFS)',
    params: {},
  },
  {
    id: 'normalize_dialogue',
    preset: 'normalize_dialogue',
    label: 'Dialogue (-18 LUFS)',
    params: {},
  },
]

const PIPELINE_JOB_TYPES = new Set(['separate', 'diarize', 'diarize_transcribe', 'transcribe'])

const VIDEO_EXTENSIONS = new Set(['avi', 'm4v', 'mkv', 'mov', 'mp4', 'webm'])
const IMAGE_EXTENSIONS = new Set(['avif', 'bmp', 'gif', 'heic', 'heif', 'jpeg', 'jpg', 'png', 'tif', 'tiff', 'webp'])

function isVideoFile(file: File): boolean {
  if (file.type.toLowerCase().startsWith('video/')) return true
  const extension = file.name.split('.').pop()?.toLowerCase() ?? ''
  return VIDEO_EXTENSIONS.has(extension)
}

function isImageFile(file: File): boolean {
  if (file.type.toLowerCase().startsWith('image/')) return true
  const extension = file.name.split('.').pop()?.toLowerCase() ?? ''
  return IMAGE_EXTENSIONS.has(extension)
}

function uploadFileKey(file: File, index: number): string {
  return `${index}:${file.name}:${file.size}:${file.lastModified}`
}

function videoDuration(file: File): Promise<number | null> {
  return new Promise((resolve) => {
    const element = document.createElement('video')
    const objectUrl = URL.createObjectURL(file)
    let settled = false
    const finish = (duration: number | null) => {
      if (settled) return
      settled = true
      window.clearTimeout(timeout)
      element.removeAttribute('src')
      element.load()
      URL.revokeObjectURL(objectUrl)
      resolve(duration)
    }
    const timeout = window.setTimeout(() => finish(null), 10_000)
    element.preload = 'metadata'
    element.onloadedmetadata = () => {
      const duration = element.duration
      finish(Number.isFinite(duration) && duration > 0 ? duration : null)
    }
    element.onerror = () => finish(null)
    element.src = objectUrl
  })
}

function UploadMediaDialog({
  files,
  keepVideo,
  onKeepVideoChange,
  processAfterUpload,
  onProcessAfterUploadChange,
  onConfirm,
  onCancel,
}: {
  files: File[] | null
  keepVideo: boolean
  onKeepVideoChange(value: boolean): void
  processAfterUpload: boolean
  onProcessAfterUploadChange(value: boolean): void
  onConfirm(): void
  onCancel(): void
}) {
  const cancelRef = useRef<HTMLButtonElement>(null)
  const selected = files ?? []
  const videos = selected.filter(isVideoFile)
  const totalSize = selected.reduce((sum, file) => sum + file.size, 0)
  const [videoDurations, setVideoDurations] = useState<Record<string, number | null>>({})

  useEffect(() => {
    let canceled = false
    setVideoDurations({})
    const current = files ?? []
    void Promise.all(current.map(async (file, index) => {
      if (!isVideoFile(file)) return null
      return [uploadFileKey(file, index), await videoDuration(file)] as const
    })).then((entries) => {
      if (canceled) return
      setVideoDurations(Object.fromEntries(entries.filter((entry) => entry !== null)))
    })
    return () => {
      canceled = true
    }
  }, [files])

  const estimate = uploadStorageEstimate(selected.map((file, index) => ({
    size: file.size,
    isVideo: isVideoFile(file),
    durationSeconds: isVideoFile(file)
      ? videoDurations[uploadFileKey(file, index)]
      : null,
  })))
  const selectedEstimate = keepVideo ? estimate.originalBytes : estimate.audioOnlyBytes
  const hasPipelineEligibleFiles = selected.some((file) => !isImageFile(file))

  return (
    <DialogFrame
      open={selected.length > 0}
      title={`Upload ${selected.length} file${selected.length === 1 ? '' : 's'}?`}
      description={videos.length > 0
        ? 'Audio is extracted from videos in your browser by default, so the much larger video never needs to be uploaded.'
        : 'Review the selected audio or photos before uploading them to this project.'}
      onCancel={onCancel}
      initialFocusRef={cancelRef}
    >
      <div className="space-y-4 px-5 py-4">
        <div className="max-h-40 overflow-y-auto rounded border border-edge bg-ink/40">
          {selected.map((file) => (
            <div key={`${file.name}-${file.size}-${file.lastModified}`} className="flex items-center justify-between gap-3 border-b border-edge/60 px-3 py-2 last:border-b-0">
              <div className="min-w-0">
                <div className="truncate text-sm text-zinc-300" title={file.name}>{file.name}</div>
                <div className="text-[11px] text-zinc-600">{isVideoFile(file) ? 'Video' : isImageFile(file) ? 'Photo' : 'Audio'}</div>
              </div>
              <span className="shrink-0 text-xs tabular-nums text-zinc-500">{bytesToMB(file.size)}</span>
            </div>
          ))}
        </div>
        <div className="flex justify-between text-xs text-zinc-500">
          <span>{videos.length > 0 ? `${videos.length} video file${videos.length === 1 ? '' : 's'}` : selected.some(isImageFile) ? 'Audio and photos' : 'Audio only'}</span>
          <span>{bytesToMB(totalSize)} total</span>
        </div>
        {videos.length > 0 ? (
          <>
            <div className="rounded border border-edge bg-ink/40 p-3" aria-live="polite">
              <div className="mb-2 text-[11px] font-medium tracking-wider text-zinc-500 uppercase">
                Initial project storage
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <div className={`rounded border p-2.5 ${!keepVideo ? 'border-violet-400/40 bg-violet-400/10' : 'border-edge bg-panel2/40'}`}>
                  <div className="text-xs text-zinc-500">Extract video audio</div>
                  <div className="mt-1 text-lg font-semibold tabular-nums text-zinc-200">
                    {estimate.audioOnlyBytes === null ? 'Calculating…' : `~${formatBytes(estimate.audioOnlyBytes)}`}
                  </div>
                  <div className="text-[11px] text-zinc-600">96 kbps Opus estimate</div>
                </div>
                <div className={`rounded border p-2.5 ${keepVideo ? 'border-violet-400/40 bg-violet-400/10' : 'border-edge bg-panel2/40'}`}>
                  <div className="text-xs text-zinc-500">Keep original videos</div>
                  <div className="mt-1 text-lg font-semibold tabular-nums text-zinc-200">
                    {formatBytes(estimate.originalBytes)}
                  </div>
                  <div className="text-[11px] text-zinc-600">Exact selected-file size</div>
                </div>
              </div>
              <div className="mt-2 text-xs text-zinc-500">
                {selectedEstimate === null
                  ? estimate.unavailableVideoCount > 0
                    ? `Could not read ${estimate.unavailableVideoCount} video duration${estimate.unavailableVideoCount === 1 ? '' : 's'}; the audio-only total is unavailable.`
                    : `Reading ${estimate.pendingVideoCount} video duration${estimate.pendingVideoCount === 1 ? '' : 's'}…`
                  : keepVideo
                    ? `${formatBytes(selectedEstimate)} will be added initially.`
                    : `About ${formatBytes(selectedEstimate)} will be added initially${estimate.savingsBytes === null ? '.' : `, saving roughly ${formatBytes(estimate.savingsBytes)}.`}`}
              </div>
              <div className="mt-1 text-[11px] leading-relaxed text-zinc-600">
                This covers the retained upload only. Processing outputs such as stems, proxies, transcripts, and renders use additional storage.
              </div>
            </div>
            <label className="flex cursor-pointer items-start gap-3 rounded border border-edge bg-panel2/50 p-3">
            <input
              type="checkbox"
              className="mt-0.5 size-4 accent-violet-500"
              checked={keepVideo}
              onChange={(event) => onKeepVideoChange(event.target.checked)}
            />
            <span>
              <span className="block text-sm font-medium text-zinc-300">Upload and keep the original video instead</span>
              <span className="mt-1 block text-xs leading-relaxed text-zinc-500">
                This sends the full video to the server. Leave it off for browser-side audio extraction; if extraction fails, Studio will offer to upload the original.
              </span>
            </span>
            </label>
          </>
        ) : null}
        <label className={`flex items-start gap-3 rounded border border-edge bg-panel2/50 p-3 ${hasPipelineEligibleFiles ? 'cursor-pointer' : 'cursor-not-allowed opacity-60'}`}>
          <input
            type="checkbox"
            className="mt-0.5 size-4 accent-violet-500"
            checked={processAfterUpload && hasPipelineEligibleFiles}
            disabled={!hasPipelineEligibleFiles}
            onChange={(event) => onProcessAfterUploadChange(event.target.checked)}
          />
          <span>
            <span className="block text-sm font-medium text-zinc-300">Process files when uploads finish</span>
            <span className="mt-1 block text-xs leading-relaxed text-zinc-500">
              After ingest prepares each audio-bearing file, queue this project&apos;s current diarization and transcription pipeline. Photos and silent videos remain ready without audio processing.
            </span>
          </span>
        </label>
      </div>
      <div className="flex justify-end gap-2 border-t border-edge px-5 py-4">
        <button ref={cancelRef} type="button" className="btn" onClick={onCancel}>Cancel</button>
        <button type="button" className="btn btn-accent" onClick={onConfirm}>Start uploads</button>
      </div>
    </DialogFrame>
  )
}

function MediaActions({
  media,
  pipelineActive,
  restorationActive,
  normalizationActive,
  audioEventsActive,
  transcriptSafetyActive,
  pendingActionId,
  queuedActionId,
  presetError,
  deleting,
  onRun,
  onRequestPipeline,
  onDelete,
}: {
  media: MediaOut
  pipelineActive: boolean
  restorationActive: boolean
  normalizationActive: boolean
  audioEventsActive: boolean
  transcriptSafetyActive: boolean
  pendingActionId?: string
  queuedActionId?: string
  presetError?: unknown
  deleting: boolean
  onRun(action: MediaProcessAction): void
  onRequestPipeline(): void
  onDelete(): void
}) {
  const navigate = useNavigate()
  const pipelinePending = pendingActionId === DIARIZATION_PIPELINE.id
  const pipelineQueued = queuedActionId === DIARIZATION_PIPELINE.id
  const pipelineRunning = pipelineActive || pipelinePending || pipelineQueued
  const pipelineComplete = media.has_diarization && !pipelineRunning
  const canProcessAudio = (
    media.kind === 'audio'
    || media.kind === 'video'
    || media.kind === 'compound'
  )
  const exportPending = pendingActionId === EXPORT_SPEAKERS.id
  const exportQueued = queuedActionId === EXPORT_SPEAKERS.id
  const isolatePending = pendingActionId === ISOLATE_VOCALS.id
  const isolateQueued = queuedActionId === ISOLATE_VOCALS.id
  const restorationPending = RESTORATION_ACTIONS.some(
    (action) => action.id === pendingActionId,
  )
  const restorationQueued = RESTORATION_ACTIONS.some(
    (action) => action.id === queuedActionId,
  )
  const audioEventsPending = pendingActionId === ANALYZE_AUDIO_EVENTS.id
  const audioEventsQueued = queuedActionId === ANALYZE_AUDIO_EVENTS.id
  const transcriptSafetyPending = pendingActionId === ANALYZE_TRANSCRIPT_SAFETY.id
  const transcriptSafetyQueued = queuedActionId === ANALYZE_TRANSCRIPT_SAFETY.id
  const normalizationPending = LOUDNESS_ACTIONS.some(
    (action) => action.id === pendingActionId,
  )
  const normalizationQueued = LOUDNESS_ACTIONS.some(
    (action) => action.id === queuedActionId,
  )

  return (
    <div className="min-w-max">
      <div className="flex items-center justify-end gap-1.5 whitespace-nowrap">
        <Link to={`/media/${media.id}`} className="btn btn-accent">Open</Link>
        <button
          type="button"
          className="btn"
          disabled={!canProcessAudio || media.status !== 'ready' || !!pendingActionId || pipelineRunning}
          title={!canProcessAudio ? 'Processing applies to audio-bearing media' : media.status !== 'ready' ? 'Media must be ready before processing' : pipelineRunning ? 'This file is already being processed' : undefined}
          onClick={onRequestPipeline}
        >
          {pipelinePending ? 'Queuing…' : pipelineRunning ? 'Running…' : pipelineComplete ? 'Process again' : 'Process'}
        </button>
        <DropdownMenu label="More" ariaLabel={`More actions for ${media.display_name}`}>
          {(close) => (
            <>
              <MenuHeading>Stems</MenuHeading>
              <MenuItem
                disabled={
                  !canProcessAudio
                  || media.status !== 'ready'
                  || !!pendingActionId
                  || pipelineRunning
                }
                title={ISOLATE_VOCALS.hint}
                onClick={() => {
                  close()
                  onRun(ISOLATE_VOCALS)
                }}
              >
                <span>{ISOLATE_VOCALS.label}</span>
                {isolatePending ? (
                  <span className="text-zinc-500">queuing…</span>
                ) : isolateQueued ? (
                  <span className="text-emerald-300">queued ✓</span>
                ) : null}
              </MenuItem>
              <MenuDivider />
              <MenuHeading>Audio restoration</MenuHeading>
              {RESTORATION_ACTIONS.map((action) => (
                <MenuItem
                  key={action.id}
                  disabled={
                    !canProcessAudio
                    || media.status !== 'ready'
                    || !!pendingActionId
                    || restorationActive
                  }
                  title={action.hint}
                  onClick={() => {
                    close()
                    onRun(action)
                  }}
                >
                  <span>{action.label}</span>
                  {pendingActionId === action.id ? (
                    <span className="text-zinc-500">queuing…</span>
                  ) : queuedActionId === action.id ? (
                    <span className="text-emerald-300">queued ✓</span>
                  ) : restorationActive ? (
                    <span className="text-amber-300">running</span>
                  ) : null}
                </MenuItem>
              ))}
              <MenuDivider />
              <MenuHeading>Loudness delivery</MenuHeading>
              {LOUDNESS_ACTIONS.map((action) => (
                <MenuItem
                  key={action.id}
                  disabled={
                    !canProcessAudio
                    || media.status !== 'ready'
                    || !!pendingActionId
                    || normalizationActive
                  }
                  onClick={() => {
                    close()
                    onRun(action)
                  }}
                >
                  <span>{action.label}</span>
                  {pendingActionId === action.id ? (
                    <span className="text-zinc-500">queuing…</span>
                  ) : queuedActionId === action.id ? (
                    <span className="text-emerald-300">queued ✓</span>
                  ) : normalizationActive ? (
                    <span className="text-amber-300">running</span>
                  ) : null}
                </MenuItem>
              ))}
              <MenuDivider />
              <MenuItem
                disabled={
                  !canProcessAudio
                  || media.status !== 'ready'
                  || !!pendingActionId
                  || audioEventsActive
                }
                title={ANALYZE_AUDIO_EVENTS.hint}
                onClick={() => {
                  close()
                  onRun(ANALYZE_AUDIO_EVENTS)
                }}
              >
                <span>{ANALYZE_AUDIO_EVENTS.label}</span>
                {audioEventsPending ? (
                  <span className="text-zinc-500">queuing…</span>
                ) : audioEventsQueued ? (
                  <span className="text-emerald-300">queued ✓</span>
                ) : audioEventsActive ? (
                  <span className="text-amber-300">running</span>
                ) : null}
              </MenuItem>
              <MenuItem
                disabled={
                  media.transcription.text_segment_count === 0
                  || media.status !== 'ready'
                  || !!pendingActionId
                  || transcriptSafetyActive
                }
                title={media.transcription.text_segment_count === 0
                  ? 'Transcribe the media before screening transcript risks'
                  : ANALYZE_TRANSCRIPT_SAFETY.hint}
                onClick={() => {
                  close()
                  onRun(ANALYZE_TRANSCRIPT_SAFETY)
                }}
              >
                <span>{ANALYZE_TRANSCRIPT_SAFETY.label}</span>
                {transcriptSafetyPending ? (
                  <span className="text-zinc-500">queuing…</span>
                ) : transcriptSafetyQueued ? (
                  <span className="text-emerald-300">queued ✓</span>
                ) : transcriptSafetyActive ? (
                  <span className="text-amber-300">running</span>
                ) : null}
              </MenuItem>
              <MenuDivider />
              {pipelineComplete ? (
                <>
                  <MenuItem
                    disabled={!!pendingActionId}
                    onClick={() => {
                      close()
                      onRun(EXPORT_SPEAKERS)
                    }}
                  >
                    <span>{EXPORT_SPEAKERS.label}</span>
                    {exportPending ? <span className="text-zinc-500">queuing…</span> : exportQueued ? <span className="text-emerald-300">queued ✓</span> : null}
                  </MenuItem>
                </>
              ) : (
                <div className="px-2 py-1 text-[11px] leading-relaxed text-zinc-500">
                  Speaker exports appear after the entire pipeline completes.
                </div>
              )}
              <MenuDivider />
              <MenuItem onClick={() => { close(); navigate(`/media/${media.id}?tab=overview`) }}>
                Open overview
              </MenuItem>
            </>
          )}
        </DropdownMenu>
        <button
          type="button"
          className="btn btn-danger"
          disabled={
            deleting || pipelineRunning || restorationActive || normalizationActive || audioEventsActive || transcriptSafetyActive
          }
          title={
            pipelineRunning || restorationActive || normalizationActive || audioEventsActive || transcriptSafetyActive
              ? 'Wait for active media processing before deleting this media'
              : undefined
          }
          onClick={onDelete}
        >
          {deleting ? 'Deleting…' : 'Delete'}
        </button>
      </div>
      {pipelineQueued && !pendingActionId ? <div className="mt-1 text-right text-[11px] text-emerald-300">Pipeline queued ✓</div> : null}
      {exportQueued && !pendingActionId ? <div className="mt-1 text-right text-[11px] text-emerald-300">Export queued ✓</div> : null}
      {(isolatePending || isolateQueued) ? (
        <div className="mt-1 text-right text-[11px] text-sky-300">
          {isolatePending ? 'Vocal isolation queuing…' : 'Vocal isolation queued ✓'}
        </div>
      ) : null}
      {(restorationPending || restorationQueued || restorationActive) ? (
        <div className="mt-1 text-right text-[11px] text-sky-300">
          {restorationPending
            ? 'Restoration queuing…'
            : restorationActive
              ? 'Restoration running'
              : 'Restoration queued ✓'}
        </div>
      ) : null}
      {(audioEventsPending || audioEventsQueued || audioEventsActive) ? (
        <div className="mt-1 text-right text-[11px] text-sky-300">
          {audioEventsPending
            ? 'Event detection queuing…'
            : audioEventsActive
              ? 'Event detection running'
              : 'Event detection queued ✓'}
        </div>
      ) : null}
      {(normalizationPending || normalizationQueued || normalizationActive) ? (
        <div className="mt-1 text-right text-[11px] text-sky-300">
          {normalizationPending
            ? 'Loudness render queuing…'
            : normalizationActive
              ? 'Loudness render running'
              : 'Loudness render queued ✓'}
        </div>
      ) : null}
      {(transcriptSafetyPending || transcriptSafetyQueued || transcriptSafetyActive) ? (
        <div className="mt-1 text-right text-[11px] text-sky-300">
          {transcriptSafetyPending
            ? 'Transcript screening queuing…'
            : transcriptSafetyActive
              ? 'Transcript screening running'
              : 'Transcript screening queued ✓'}
        </div>
      ) : null}
      {presetError ? <div className="mt-1 max-w-56 text-right text-[11px] leading-snug text-red-300">{presetError instanceof Error ? presetError.message : String(presetError)}</div> : null}
    </div>
  )
}

const ACTIVE_JOB_STATUSES = new Set(['queued', 'running'])

function pipelineStageLabel(type: string): string {
  switch (type) {
    case 'separate': return 'Isolate vocals'
    case 'diarize': return 'Diarize speakers'
    case 'diarize_transcribe': return 'Diarize and transcribe'
    case 'transcribe': return 'Transcribe'
    default: return type.replaceAll('_', ' ')
  }
}

function PipelineProgressDialog({
  media,
  jobs,
  aborting,
  abortError,
  onAbort,
  onClose,
}: {
  media: MediaOut | null
  jobs: JobOut[]
  aborting: boolean
  abortError?: unknown
  onAbort(jobIds: string[]): void
  onClose(): void
}) {
  const closeRef = useRef<HTMLButtonElement>(null)
  const ordered = [...jobs].sort((a, b) => b.queued_at.localeCompare(a.queued_at))
  const active = ordered.filter((job) => ACTIVE_JOB_STATUSES.has(job.status))
  const current = active.find((job) => job.status === 'running') ?? active[0]
  const progress = current ? Math.round(current.progress * 100) : 0

  return (
    <DialogFrame
      open={!!media}
      title="Pipeline progress"
      description={media ? <>Live progress for <span className="font-medium text-zinc-300">{media.display_name}</span>.</> : undefined}
      onCancel={onClose}
      initialFocusRef={closeRef}
    >
      <div className="space-y-4 px-5 py-4">
        {current ? (
          <div className="rounded border border-edge bg-ink/40 p-3">
            <div className="flex items-center justify-between gap-3">
              <div>
                <div className="text-sm font-medium text-zinc-200">{pipelineStageLabel(current.type)}</div>
                <div className="mt-0.5 text-xs text-zinc-500">{current.progress_message || (current.status === 'queued' ? 'Waiting for a worker' : 'Working')}</div>
              </div>
              <div className="flex items-center gap-2">
                <StatusChip status={current.status} />
                <span className="text-xs tabular-nums text-zinc-400">{progress}%</span>
              </div>
            </div>
            <div className="mt-3 h-2 overflow-hidden rounded-full bg-zinc-800" role="progressbar" aria-label={`${pipelineStageLabel(current.type)} progress`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress}>
              <div className="h-full rounded-full bg-violet-500 transition-[width] duration-300" style={{ width: `${progress}%` }} />
            </div>
          </div>
        ) : (
          <div className="rounded border border-edge bg-ink/40 px-3 py-4 text-sm text-zinc-400">
            No pipeline stage is currently running for this file.
          </div>
        )}

        {ordered.length > 0 ? (
          <div>
            <div className="mb-2 text-[10px] font-medium tracking-wider text-zinc-500 uppercase">Recent stages</div>
            <div className="max-h-52 space-y-1.5 overflow-y-auto">
              {ordered.slice(0, 8).map((job) => (
                <div key={job.id} className="flex items-center justify-between gap-3 rounded border border-edge/70 bg-panel2/40 px-3 py-2">
                  <div className="min-w-0">
                    <div className="truncate text-xs text-zinc-300">{pipelineStageLabel(job.type)}</div>
                    <div className="truncate text-[11px] text-zinc-600">{job.progress_message || formatDate(job.queued_at)}</div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    {job.status === 'running' ? <span className="text-[11px] tabular-nums text-zinc-500">{Math.round(job.progress * 100)}%</span> : null}
                    <StatusChip status={job.status} title={job.error ?? undefined} />
                  </div>
                </div>
              ))}
            </div>
          </div>
        ) : null}

        {active.length > 0 ? (
          <div className="text-xs leading-relaxed text-zinc-500">
            Aborting stops every active stage for this file. An engine already processing audio may take a moment to reach its cancellation checkpoint.
          </div>
        ) : null}
        {abortError ? <ErrorNote error={abortError} /> : null}
      </div>
      <div className="flex justify-end gap-2 border-t border-edge px-5 py-4">
        {active.length > 0 ? (
          <button type="button" className="btn btn-danger" disabled={aborting} onClick={() => onAbort(active.map((job) => job.id))}>
            {aborting ? 'Aborting…' : 'Abort pipeline'}
          </button>
        ) : null}
        <button ref={closeRef} type="button" className="btn" onClick={onClose}>Close</button>
      </div>
    </DialogFrame>
  )
}

export function LibraryPage() {
  const params = useParams<{ id: string }>()
  const projectId = params.id ?? ''
  const queryClient = useQueryClient()
  const uploads = useUploads()
  const fileRef = useRef<HTMLInputElement>(null)
  const [pendingFiles, setPendingFiles] = useState<File[] | null>(null)
  const [keepVideo, setKeepVideo] = useState(false)
  const [processAfterUpload, setProcessAfterUpload] = useState(false)
  const [dragOver, setDragOver] = useState(false)
  const [pipelineRunTarget, setPipelineRunTarget] = useState<MediaOut | null>(null)
  const [transcriptionTarget, setTranscriptionTarget] = useState<MediaOut | null>(null)
  const [forceTranscriptionAlignment, setForceTranscriptionAlignment] = useState(false)
  const [confirmRunAll, setConfirmRunAll] = useState(false)
  const [progressMediaId, setProgressMediaId] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<MediaOut | null>(null)
  const [queued, setQueued] = useState<{ mediaId: string; actionId: string } | null>(null)
  const [selectedCollectionId, setSelectedCollectionId] = useState('')
  const [createCollectionOpen, setCreateCollectionOpen] = useState(false)
  const dragDepth = useRef(0)

  const project = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => api.get<ProjectOut>(`/projects/${projectId}`),
    enabled: !!projectId,
  })

  const media = useQuery({
    queryKey: ['project-media', projectId],
    queryFn: () => api.get<MediaOut[]>(`/projects/${projectId}/media`),
    enabled: !!projectId,
  })
  const collections = useQuery({
    queryKey: ['media-collections', projectId],
    queryFn: () => api.get<MediaCollectionOut[]>(`/media-collections?project_id=${projectId}`),
    enabled: !!projectId,
  })
  const selectedCollection = (collections.data ?? []).find((row) => row.id === selectedCollectionId) ?? null
  const contactSheet = useQuery({
    queryKey: ['media-contact-sheet', selectedCollectionId],
    queryFn: () => api.get<MediaContactSheetOut>(`/media-collections/${selectedCollectionId}/contact-sheet`),
    enabled: !!selectedCollectionId,
  })

  const stats = useQuery({
    queryKey: ['project-stats', projectId],
    queryFn: () =>
      api.get<{
        media_count: number
        ready_count: number
        total_duration_ms: number
        segment_count: number
        speaker_count: number
        render_count: number
        failed_jobs: number
      }>(`/projects/${projectId}/stats`),
    enabled: !!projectId,
  })

  const projectJobs = useQuery({
    queryKey: ['project-jobs', projectId],
    queryFn: () => api.get<JobOut[]>(`/jobs?project_id=${projectId}&limit=500`),
    enabled: !!projectId,
  })
  const activePipelineMediaIds = new Set(
    (projectJobs.data ?? [])
      .filter((job) => (
        !!job.media_file_id
        && (job.status === 'queued' || job.status === 'running')
        && PIPELINE_JOB_TYPES.has(job.type)
      ))
      .map((job) => job.media_file_id as string),
  )
  const activeRestorationMediaIds = new Set(
    (projectJobs.data ?? [])
      .filter((job) => (
        !!job.media_file_id
        && (job.status === 'queued' || job.status === 'running')
        && job.type === 'restore_audio'
      ))
      .map((job) => job.media_file_id as string),
  )
  const activeAudioEventMediaIds = new Set(
    (projectJobs.data ?? [])
      .filter((job) => (
        !!job.media_file_id
        && (job.status === 'queued' || job.status === 'running')
        && job.type === 'analyze_audio_events'
      ))
      .map((job) => job.media_file_id as string),
  )
  const activeNormalizationMediaIds = new Set(
    (projectJobs.data ?? [])
      .filter((job) => (
        !!job.media_file_id
        && (job.status === 'queued' || job.status === 'running')
        && job.type === 'normalize_audio'
      ))
      .map((job) => job.media_file_id as string),
  )
  const activeTranscriptSafetyMediaIds = new Set(
    (projectJobs.data ?? [])
      .filter((job) => (
        !!job.media_file_id
        && (job.status === 'queued' || job.status === 'running')
        && job.type === 'analyze_transcript_safety'
      ))
      .map((job) => job.media_file_id as string),
  )

  const runPreset = useMutation({
    mutationFn: (vars: { mediaId: string; action: MediaProcessAction }) =>
      api.post<JobOut>(`/media/${vars.mediaId}/process`, {
        preset: vars.action.preset,
        params: vars.action.params,
      }),
    onSuccess: (_job, variables) => {
      setQueued({ mediaId: variables.mediaId, actionId: variables.action.id })
      const label = variables.action.label
      const mediaName = media.data?.find((item) => item.id === variables.mediaId)?.display_name ?? 'media'
      showToast('info', `${label} queued for ${mediaName}`)
      window.setTimeout(() => setQueued((current) => current?.mediaId === variables.mediaId && current.actionId === variables.action.id ? null : current), 2500)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['project-jobs', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['project-media', projectId] })
    },
    onError: (error, variables) => {
      const mediaName = media.data?.find((item) => item.id === variables.mediaId)?.display_name ?? 'media'
      showToast('err', `Could not queue ${variables.action.label.toLowerCase()} for ${mediaName}: ${error instanceof Error ? error.message : String(error)}`)
    },
  })

  const runPipelineAll = useMutation({
    mutationFn: async () => {
      const candidates = (media.data ?? []).filter(
        (item) => item.status === 'ready' && !item.has_diarization && !activePipelineMediaIds.has(item.id),
      )
      for (const item of candidates) {
        await api.post<JobOut>(`/media/${item.id}/process`, {
          preset: DIARIZATION_PIPELINE.preset,
          params: DIARIZATION_PIPELINE.params,
        })
      }
      return candidates.length
    },
    onSuccess: (count) => {
      showToast('info', `Processing queued for ${count} file${count === 1 ? '' : 's'}`)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['project-jobs', projectId] })
    },
    onError: (error) => {
      showToast('err', `Processing failed to queue: ${error instanceof Error ? error.message : String(error)}`)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['project-jobs', projectId] })
    },
  })

  const removeMedia = useMutation({
    mutationFn: (mediaId: string) => api.del<void>(`/media/${mediaId}`),
    onSuccess: () => {
      showToast('info', 'Media deleted')
      void queryClient.invalidateQueries({ queryKey: ['project-stats', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['project-jobs', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['project-media', projectId] })
    },
    onError: (error) => showToast('err', `Could not delete media: ${error instanceof Error ? error.message : String(error)}`),
  })
  const createCollection = useMutation({
    mutationFn: (name: string) => api.post<MediaCollectionOut>('/media-collections', {
      project_id: projectId,
      name,
      description: 'Curated project contact sheet',
      kind: 'manual',
      query: {},
    }),
    onSuccess: (collection) => {
      setCreateCollectionOpen(false)
      setSelectedCollectionId(collection.id)
      showToast('ok', 'Collection created')
      void queryClient.invalidateQueries({ queryKey: ['media-collections', projectId] })
    },
  })
  const addCollectionItem = useMutation({
    mutationFn: (mediaId: string) => api.post<MediaCollectionOut>(
      `/media-collections/${selectedCollectionId}/items`,
      { media_file_id: mediaId },
    ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['media-collections', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['media-contact-sheet', selectedCollectionId] })
    },
  })
  const removeCollectionItem = useMutation({
    mutationFn: (mediaId: string) => api.del<void>(
      `/media-collections/${selectedCollectionId}/items/${mediaId}`,
    ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['media-collections', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['media-contact-sheet', selectedCollectionId] })
    },
  })

  const abortPipeline = useMutation({
    mutationFn: (jobIds: string[]) => Promise.all(jobIds.map((jobId) => api.post<JobOut>(`/jobs/${jobId}/cancel`))),
    onSuccess: (jobs) => {
      const canceledById = new Map(jobs.map((job) => [job.id, job]))
      queryClient.setQueryData<JobOut[]>(['project-jobs', projectId], (current) =>
        current?.map((job) => canceledById.get(job.id) ?? job),
      )
      showToast('info', `${jobs.length === 1 ? 'Pipeline stage' : `${jobs.length} pipeline stages`} aborted`)
    },
    onError: (error) => {
      showToast('err', `Could not abort pipeline: ${error instanceof Error ? error.message : String(error)}`)
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['project-jobs', projectId] })
    },
  })

  function reviewFiles(files: File[]) {
    if (files.length === 0) return
    setKeepVideo(false)
    setProcessAfterUpload(false)
    setPendingFiles(files)
  }

  function handleFiles(files: File[], retainVideo: boolean, processOnComplete: boolean) {
    setPendingFiles(null)
    uploads.enqueue(projectId, files, !retainVideo, processOnComplete)
  }

  if (project.isLoading) return <Loading />
  if (project.isError) return <ErrorNote error={project.error} />
  const pipelineCandidateCount = (media.data ?? []).filter(
    (item) => (item.kind === 'audio' || item.kind === 'video' || item.kind === 'compound') && item.status === 'ready' && !item.has_diarization && !activePipelineMediaIds.has(item.id),
  ).length
  const progressMedia = (media.data ?? []).find((item) => item.id === progressMediaId) ?? null
  const progressJobs = (projectJobs.data ?? []).filter(
    (job) => job.media_file_id === progressMediaId && PIPELINE_JOB_TYPES.has(job.type),
  )
  const contactItemIds = new Set((contactSheet.data?.items ?? []).map((item) => item.media.id))

  return (
    <div
      className="relative mx-auto max-w-7xl"
      onDragEnter={(e) => {
        if (e.dataTransfer.types.includes('Files')) {
          dragDepth.current += 1
          setDragOver(true)
        }
      }}
      onDragLeave={() => {
        dragDepth.current = Math.max(0, dragDepth.current - 1)
        if (dragDepth.current === 0) setDragOver(false)
      }}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault()
        dragDepth.current = 0
        setDragOver(false)
        const files = Array.from(e.dataTransfer.files ?? [])
        if (files.length > 0) reviewFiles(files)
      }}
    >
      {dragOver ? (
        <div className="pointer-events-none absolute inset-0 z-40 flex items-center justify-center rounded-lg border-2 border-dashed border-violet-400/60 bg-ink/80">
          <div className="text-sm font-medium text-violet-200">Drop audio, photos, or video to upload</div>
        </div>
      ) : null}
      <PageHeader
        title={project.data?.name ?? 'Project'}
        sub={
          <>
            <Link to="/" className="hover:text-violet-300">
              Projects
            </Link>
            {' / library'}
            {project.data?.description ? ` — ${project.data.description}` : ''}
          </>
        }
        actions={
          <>
            <input
              ref={fileRef}
              type="file"
              multiple
              accept="audio/*,image/*,video/*,.wav,.mp3,.flac,.m4a,.ogg,.avif,.heic,.jpeg,.jpg,.png,.tif,.tiff,.webp,.mp4,.mkv"
              className="hidden"
              onChange={(e) => {
                const files = Array.from(e.target.files ?? [])
                if (files.length > 0) reviewFiles(files)
                e.target.value = ''
              }}
            />
            <button
              type="button"
              className="btn"
              disabled={pipelineCandidateCount === 0 || runPipelineAll.isPending}
              title={
                pipelineCandidateCount === 0
                  ? 'Every ready file has already been processed, or no media is ready yet'
                  : `Process ${pipelineCandidateCount} ready file${pipelineCandidateCount === 1 ? '' : 's'}`
              }
              onClick={() => setConfirmRunAll(true)}
            >
              {runPipelineAll.isPending ? 'Queuing…' : 'Process all new files'}
            </button>
            <button
              type="button"
              className="btn btn-accent"
              onClick={() => fileRef.current?.click()}
            >
              Upload media
            </button>
          </>
        }
      />

      {stats.data && stats.data.media_count > 0 ? (
        <div className="mb-5 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          {(
            [
              ['media', `${stats.data.ready_count}/${stats.data.media_count}`, 'ready'],
              ['audio', msToClock(stats.data.total_duration_ms), 'total'],
              ['segments', String(stats.data.segment_count), 'current revisions'],
              ['speakers', String(stats.data.speaker_count), 'in project'],
              ['renders', String(stats.data.render_count), 'voice replaced'],
              ['failed jobs', String(stats.data.failed_jobs), stats.data.failed_jobs > 0 ? 'check jobs bar' : 'all good'],
            ] as const
          ).map(([label, value, hint]) => (
            <div key={label} className="card px-3 py-2">
              <div className="text-[10px] tracking-wider text-zinc-500 uppercase">{label}</div>
              <div
                className={`text-lg font-semibold tabular-nums ${
                  label === 'failed jobs' && stats.data.failed_jobs > 0 ? 'text-red-300' : 'text-zinc-100'
                }`}
              >
                {value}
              </div>
              <div className="text-[10px] text-zinc-600">{hint}</div>
            </div>
          ))}
        </div>
      ) : null}

      <div className="mb-5">
        <AdvancedSection
          id="library.collections"
          label="Collections & contact sheets"
          defaultOpen={!!selectedCollection}
          summary={selectedCollection ? <AdvancedSummaryChip>{selectedCollection.name}</AdvancedSummaryChip> : undefined}
        >
          <div className="mb-3 flex flex-wrap justify-end gap-2">
            {selectedCollection ? <button className="btn" type="button" onClick={() => window.print()}>Print contact sheet</button> : null}
            <button className="btn" type="button" onClick={() => setCreateCollectionOpen(true)}>New manual collection</button>
          </div>
          <div className="flex flex-wrap gap-2">
            <button className={`btn ${!selectedCollectionId ? 'btn-accent' : ''}`} type="button" onClick={() => setSelectedCollectionId('')}>All media</button>
            {(collections.data ?? []).map((collection) => (
              <button
                className={`btn ${selectedCollectionId === collection.id ? 'btn-accent' : ''}`}
                key={collection.id}
                type="button"
                onClick={() => setSelectedCollectionId(collection.id)}
              >
                {collection.name} · {collection.item_count} · {collection.kind}
              </button>
            ))}
          </div>
          {selectedCollection ? (
            <div className="card mt-3 p-4">
              <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="font-semibold text-zinc-200">{selectedCollection.name}</h3>
                  <p className="mt-1 text-xs text-zinc-500">{selectedCollection.description || 'No description.'}</p>
                </div>
                <span className="text-[10px] uppercase text-violet-300">{selectedCollection.kind} collection</span>
              </div>
              {contactSheet.isLoading ? <Loading /> : null}
              {contactSheet.error ? <ErrorNote error={contactSheet.error} /> : null}
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                {(contactSheet.data?.items ?? []).map((item, index) => (
                  <article className="overflow-hidden rounded border border-edge bg-panel2" key={item.media.id}>
                    {item.preview_asset_id ? (
                      <img className="aspect-[4/3] w-full bg-black object-contain" src={`${API_BASE}/assets/${item.preview_asset_id}/download?inline=true`} alt="" />
                    ) : (
                      <div className="flex aspect-[4/3] items-center justify-center bg-ink text-xs uppercase text-zinc-600">{item.media.kind}</div>
                    )}
                    <div className="p-3">
                      <div className="text-[10px] text-zinc-600">#{index + 1}</div>
                      <Link className="mt-0.5 block truncate text-sm font-medium text-zinc-200 hover:text-violet-300" to={`/media/${item.media.id}`}>{item.media.display_name}</Link>
                      <div className="mt-1 text-[11px] text-zinc-500">{formatDate(item.media.captured_at ?? item.media.created_at)}</div>
                      {selectedCollection.kind === 'manual' ? (
                        <button className="btn mt-2" disabled={removeCollectionItem.isPending} type="button" onClick={() => removeCollectionItem.mutate(item.media.id)}>Remove</button>
                      ) : null}
                    </div>
                  </article>
                ))}
              </div>
              {!contactSheet.isLoading && !(contactSheet.data?.items.length ?? 0) ? (
                <div className="py-6 text-center text-sm text-zinc-500">
                  {selectedCollection.kind === 'manual' ? 'Use Add below to curate this contact sheet.' : 'No media currently matches this live collection.'}
                </div>
              ) : null}
            </div>
          ) : null}
        </AdvancedSection>
      </div>

      <div className="min-w-0">
          <SectionTitle>Media</SectionTitle>
          {media.isLoading ? (
            <Loading />
          ) : media.isError ? (
            <ErrorNote error={media.error} />
          ) : (media.data ?? []).length === 0 ? (
            <div className="card flex flex-col items-center border-dashed px-4 py-10 text-center">
              <div className="text-sm font-medium text-zinc-300">Drop audio or video here</div>
              <div className="mt-1 text-xs text-zinc-500">or choose one or more files from your computer</div>
              <button type="button" className="btn btn-accent mt-4" onClick={() => fileRef.current?.click()}>
                Choose files
              </button>
            </div>
          ) : (
            <div className="card overflow-x-auto">
              <table className="w-full border-collapse text-sm">
                <thead>
                  <tr>
                    <th scope="col" className="th">Name</th>
                    <th scope="col" className="th">Duration</th>
                    <th scope="col" className="th">Size</th>
                    <th scope="col" className="th">Status</th>
                    <th scope="col" className="th">Diarization</th>
                    <th scope="col" className="th">Transcription</th>
                    <th scope="col" className="th">Created</th>
                    <th scope="col" className="th text-right">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {(media.data ?? []).map((m) => (
                    <tr key={m.id} className="align-top hover:bg-panel2/60">
                      <td className="td">
                        <Link
                          to={`/media/${m.id}`}
                          className="font-medium text-zinc-200 hover:text-violet-300"
                        >
                          {m.display_name}
                        </Link>
                        {selectedCollection?.kind === 'manual' && !contactItemIds.has(m.id) ? (
                          <button className="mt-1 text-[11px] text-violet-300 hover:underline" disabled={addCollectionItem.isPending} type="button" onClick={() => addCollectionItem.mutate(m.id)}>
                            Add to {selectedCollection.name}
                          </button>
                        ) : null}
                      </td>
                      <td className="td whitespace-nowrap tabular-nums">{msToClock(m.duration_ms)}</td>
                      <td className="td whitespace-nowrap tabular-nums">{bytesToMB(m.size_bytes)}</td>
                      <td className="td">
                        <StatusChip status={m.status} title={m.error ?? undefined} />
                      </td>
                      <td className="td whitespace-nowrap">
                        {activePipelineMediaIds.has(m.id) ? (
                          <button
                            type="button"
                            className="inline-flex rounded-full border border-amber-400/25 bg-amber-400/10 px-2 py-0.5 text-[10px] font-medium text-amber-300 transition hover:border-amber-300/60 hover:bg-amber-400/20 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-400"
                            title="View pipeline progress"
                            onClick={() => {
                              abortPipeline.reset()
                              setProgressMediaId(m.id)
                            }}
                          >
                            running
                          </button>
                        ) : (
                          <span
                            className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                              m.has_diarization
                                ? 'border-emerald-400/25 bg-emerald-400/10 text-emerald-300'
                                : 'border-edge bg-panel2 text-zinc-500'
                            }`}
                          >
                            {m.has_diarization ? 'complete' : m.status === 'ready' ? 'not run' : 'waiting'}
                          </span>
                        )}
                      </td>
                      <td className="td min-w-44">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <StatusChip
                            status={m.transcription.status}
                            title={m.transcription.error ?? undefined}
                          />
                          {m.transcription.mode ? (
                            <span className="text-[10px] text-zinc-600">
                              {m.transcription.mode === 'speaker_aligned' ? 'speaker aligned' : 'single speaker'}
                            </span>
                          ) : null}
                        </div>
                        <div className="mt-1.5 flex items-center gap-1.5 whitespace-nowrap">
                          <button
                            type="button"
                            className="btn text-xs"
                            disabled={
                              m.status !== 'ready'
                              || activePipelineMediaIds.has(m.id)
                              || ['queued', 'running'].includes(m.transcription.status)
                              || (runPreset.isPending && runPreset.variables?.mediaId === m.id)
                            }
                            onClick={() => {
                              setForceTranscriptionAlignment(false)
                              setTranscriptionTarget(m)
                            }}
                          >
                            {m.transcription.status === 'failed'
                              ? 'Retry'
                              : m.transcription.text_segment_count > 0
                                ? 'Re-transcribe'
                                : 'Transcribe'}
                          </button>
                          {m.transcription.text_segment_count > 0 ? (
                            <a
                              className="text-[11px] text-violet-300 hover:underline"
                              href={transcriptExportUrl(m.id)}
                              download
                            >
                              Download JSON
                            </a>
                          ) : null}
                        </div>
                      </td>
                      <td className="td whitespace-nowrap text-zinc-500">{formatDate(m.created_at)}</td>
                      <td className="td align-top">
                        <MediaActions
                          media={m}
                          pipelineActive={activePipelineMediaIds.has(m.id)}
                          restorationActive={activeRestorationMediaIds.has(m.id)}
                          normalizationActive={activeNormalizationMediaIds.has(m.id)}
                          audioEventsActive={activeAudioEventMediaIds.has(m.id)}
                          transcriptSafetyActive={activeTranscriptSafetyMediaIds.has(m.id)}
                          pendingActionId={runPreset.isPending && runPreset.variables?.mediaId === m.id ? runPreset.variables.action.id : undefined}
                          queuedActionId={queued?.mediaId === m.id ? queued.actionId : undefined}
                          presetError={runPreset.isError && runPreset.variables?.mediaId === m.id ? runPreset.error : undefined}
                          deleting={removeMedia.isPending && removeMedia.variables === m.id}
                          onRun={(action) => runPreset.mutate({ mediaId: m.id, action })}
                          onRequestPipeline={() => setPipelineRunTarget(m)}
                          onDelete={() => setDeleteTarget(m)}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

      <UploadMediaDialog
        files={pendingFiles}
        keepVideo={keepVideo}
        onKeepVideoChange={setKeepVideo}
        processAfterUpload={processAfterUpload}
        onProcessAfterUploadChange={setProcessAfterUpload}
        onCancel={() => setPendingFiles(null)}
        onConfirm={() => {
          if (pendingFiles) handleFiles(pendingFiles, keepVideo, processAfterUpload)
        }}
      />
      <TextPromptDialog
        open={createCollectionOpen}
        title="Create manual collection"
        description="Curate project media into a persistent visual contact sheet."
        label="Collection name"
        initialValue=""
        confirmLabel={createCollection.isPending ? 'Creating…' : 'Create collection'}
        onCancel={() => setCreateCollectionOpen(false)}
        onConfirm={(name) => createCollection.mutate(name)}
      />
      <ConfirmDialog
        open={!!pipelineRunTarget}
        title={pipelineRunTarget?.has_diarization ? 'Process this file again?' : 'Process this file?'}
        description={pipelineRunTarget ? (
          <>
            Process <span className="font-medium text-zinc-300">{pipelineRunTarget.display_name}</span> using this project&apos;s current processing defaults.
            {pipelineRunTarget.has_diarization ? ' This creates a new diarization revision; the prior revision remains in history.' : ''}
          </>
        ) : undefined}
        confirmLabel={pipelineRunTarget?.has_diarization ? 'Process again' : 'Process'}
        busy={runPreset.isPending && runPreset.variables?.action.id === DIARIZATION_PIPELINE.id}
        onCancel={() => setPipelineRunTarget(null)}
        onConfirm={() => {
          if (!pipelineRunTarget) return
          runPreset.mutate(
            { mediaId: pipelineRunTarget.id, action: DIARIZATION_PIPELINE },
            { onSuccess: () => setPipelineRunTarget(null) },
          )
        }}
      />
      <ConfirmDialog
        open={!!transcriptionTarget}
        title={transcriptionTarget?.transcription.text_segment_count ? 'Re-transcribe audio?' : 'Transcribe audio?'}
        description={transcriptionTarget ? (
          <>
            Transcribe <span className="font-medium text-zinc-300">{transcriptionTarget.display_name}</span>.{' '}
            {transcriptionTarget.has_diarization
              ? 'Text will be aligned to the current diarized speaker segments and will keep resolving their latest labels.'
              : 'No diarization is available, so the result will be saved as one full-length SPEAKER_00 transcript block.'}
            {transcriptionTarget.transcription.text_segment_count
              ? ' This creates a new revision; the current transcript remains in revision history.'
              : ''}
            <label className="mt-4 flex cursor-pointer items-start gap-3 rounded-lg border border-edge bg-ink/50 p-3">
              <input
                type="checkbox"
                className="mt-0.5 size-4 accent-violet-500"
                checked={forceTranscriptionAlignment}
                onChange={(event) => setForceTranscriptionAlignment(event.target.checked)}
              />
              <span>
                <span className="block text-sm font-medium text-zinc-300">Refine word timing acoustically</span>
                <span className="mt-1 block text-xs leading-relaxed text-zinc-500">
                  Run the selected forced-alignment provider after transcription for precise word seeking and captions. The bundled local provider currently supports English.
                </span>
              </span>
            </label>
          </>
        ) : undefined}
        confirmLabel={transcriptionTarget?.transcription.text_segment_count ? 'Re-transcribe' : 'Transcribe'}
        busy={runPreset.isPending && runPreset.variables?.action.id === TRANSCRIBE_AUDIO.id}
        onCancel={() => {
          setTranscriptionTarget(null)
          setForceTranscriptionAlignment(false)
        }}
        onConfirm={() => {
          if (!transcriptionTarget) return
          const action = {
            ...TRANSCRIBE_AUDIO,
            params: { force_alignment: forceTranscriptionAlignment },
          }
          runPreset.mutate(
            { mediaId: transcriptionTarget.id, action },
            {
              onSuccess: () => {
                setTranscriptionTarget(null)
                setForceTranscriptionAlignment(false)
              },
            },
          )
        }}
      />
      <ConfirmDialog
        open={confirmRunAll}
        title="Process all new files?"
        description={
          <>
            Queue processing for {pipelineCandidateCount} ready file{pipelineCandidateCount === 1 ? '' : 's'} that {pipelineCandidateCount === 1 ? 'has' : 'have'} not been processed yet. The project&apos;s current processing defaults will be used.
          </>
        }
        confirmLabel={`Process ${pipelineCandidateCount} file${pipelineCandidateCount === 1 ? '' : 's'}`}
        busy={runPipelineAll.isPending}
        onCancel={() => setConfirmRunAll(false)}
        onConfirm={() => runPipelineAll.mutate(undefined, { onSuccess: () => setConfirmRunAll(false) })}
      />
      <PipelineProgressDialog
        media={progressMedia}
        jobs={progressJobs}
        aborting={abortPipeline.isPending}
        abortError={abortPipeline.isError ? abortPipeline.error : undefined}
        onAbort={(jobIds) => abortPipeline.mutate(jobIds)}
        onClose={() => {
          abortPipeline.reset()
          setProgressMediaId(null)
        }}
      />
      <ConfirmDialog
        open={!!deleteTarget}
        title="Delete media?"
        description={deleteTarget ? <><span className="font-medium text-zinc-300">{deleteTarget.display_name}</span> and its assets, segments, revisions, and jobs will be permanently removed.</> : undefined}
        confirmLabel="Delete media"
        tone="danger"
        busy={removeMedia.isPending}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => {
          if (!deleteTarget) return
          removeMedia.mutate(deleteTarget.id, { onSuccess: () => setDeleteTarget(null) })
        }}
      />
    </div>
  )
}
