import { useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, transcriptExportUrl } from '../lib/api'
import type { JobOut, MediaOut, MediaPreset, ProjectOut } from '../lib/api'
import { bytesToMB, formatDate, msToClock } from '../lib/format'
import { StatusChip } from '../components/StatusChip'
import { ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { ConfirmDialog, DialogFrame } from '../components/Dialog'
import { DropdownMenu, MenuDivider, MenuItem } from '../components/Menu'
import { showToast } from '../lib/toast'
import { useUploads } from '../lib/uploads'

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
  label: 'Run diarization pipeline',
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

const PIPELINE_JOB_TYPES = new Set(['separate', 'diarize', 'diarize_transcribe', 'transcribe'])

const VIDEO_EXTENSIONS = new Set(['avi', 'm4v', 'mkv', 'mov', 'mp4', 'webm'])

function isVideoFile(file: File): boolean {
  if (file.type.toLowerCase().startsWith('video/')) return true
  const extension = file.name.split('.').pop()?.toLowerCase() ?? ''
  return VIDEO_EXTENSIONS.has(extension)
}

function UploadMediaDialog({
  files,
  keepVideo,
  onKeepVideoChange,
  onConfirm,
  onCancel,
}: {
  files: File[] | null
  keepVideo: boolean
  onKeepVideoChange(value: boolean): void
  onConfirm(): void
  onCancel(): void
}) {
  const cancelRef = useRef<HTMLButtonElement>(null)
  const selected = files ?? []
  const videos = selected.filter(isVideoFile)
  const totalSize = selected.reduce((sum, file) => sum + file.size, 0)

  return (
    <DialogFrame
      open={selected.length > 0}
      title={`Upload ${selected.length} file${selected.length === 1 ? '' : 's'}?`}
      description={videos.length > 0
        ? 'Audio is extracted from videos in your browser by default, so the much larger video never needs to be uploaded.'
        : 'Review the selected audio before uploading it to this project.'}
      onCancel={onCancel}
      initialFocusRef={cancelRef}
    >
      <div className="space-y-4 px-5 py-4">
        <div className="max-h-40 overflow-y-auto rounded border border-edge bg-ink/40">
          {selected.map((file) => (
            <div key={`${file.name}-${file.size}-${file.lastModified}`} className="flex items-center justify-between gap-3 border-b border-edge/60 px-3 py-2 last:border-b-0">
              <div className="min-w-0">
                <div className="truncate text-sm text-zinc-300" title={file.name}>{file.name}</div>
                <div className="text-[11px] text-zinc-600">{isVideoFile(file) ? 'Video' : 'Audio'}</div>
              </div>
              <span className="shrink-0 text-xs tabular-nums text-zinc-500">{bytesToMB(file.size)}</span>
            </div>
          ))}
        </div>
        <div className="flex justify-between text-xs text-zinc-500">
          <span>{videos.length > 0 ? `${videos.length} video file${videos.length === 1 ? '' : 's'}` : 'Audio only'}</span>
          <span>{bytesToMB(totalSize)} total</span>
        </div>
        {videos.length > 0 ? (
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
                This sends the full video to the server and uses much more bandwidth and storage. Leave it off for client-side audio extraction.
              </span>
            </span>
          </label>
        ) : null}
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
  const exportPending = pendingActionId === EXPORT_SPEAKERS.id
  const exportQueued = queuedActionId === EXPORT_SPEAKERS.id

  return (
    <div className="min-w-max">
      <div className="flex items-center justify-end gap-1.5 whitespace-nowrap">
        <Link to={`/media/${media.id}`} className="btn btn-accent">Open</Link>
        <button
          type="button"
          className="btn"
          disabled={media.status !== 'ready' || !!pendingActionId || pipelineRunning}
          title={media.status !== 'ready' ? 'Media must be ready before processing' : pipelineRunning ? 'The pipeline is already running' : undefined}
          onClick={onRequestPipeline}
        >
          {pipelinePending ? 'Queuing…' : pipelineRunning ? 'Running…' : pipelineComplete ? 'Re-run pipeline' : 'Run pipeline'}
        </button>
        <DropdownMenu label="More" ariaLabel={`More actions for ${media.display_name}`}>
          {(close) => (
            <>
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
          disabled={deleting || pipelineRunning}
          title={pipelineRunning ? 'Abort the active pipeline before deleting this media' : undefined}
          onClick={onDelete}
        >
          {deleting ? 'Deleting…' : 'Delete'}
        </button>
      </div>
      {pipelineQueued && !pendingActionId ? <div className="mt-1 text-right text-[11px] text-emerald-300">Pipeline queued ✓</div> : null}
      {exportQueued && !pendingActionId ? <div className="mt-1 text-right text-[11px] text-emerald-300">Export queued ✓</div> : null}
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
  const [dragOver, setDragOver] = useState(false)
  const [pipelineRunTarget, setPipelineRunTarget] = useState<MediaOut | null>(null)
  const [transcriptionTarget, setTranscriptionTarget] = useState<MediaOut | null>(null)
  const [confirmRunAll, setConfirmRunAll] = useState(false)
  const [progressMediaId, setProgressMediaId] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<MediaOut | null>(null)
  const [queued, setQueued] = useState<{ mediaId: string; actionId: string } | null>(null)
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
      showToast('info', `Diarization queued for ${count} file${count === 1 ? '' : 's'}`)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['project-jobs', projectId] })
    },
    onError: (error) => {
      showToast('err', `Diarization failed to queue: ${error instanceof Error ? error.message : String(error)}`)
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
    setPendingFiles(files)
  }

  function handleFiles(files: File[], retainVideo: boolean) {
    setPendingFiles(null)
    uploads.enqueue(projectId, files, !retainVideo)
  }

  if (project.isLoading) return <Loading />
  if (project.isError) return <ErrorNote error={project.error} />
  const pipelineCandidateCount = (media.data ?? []).filter(
    (item) => item.status === 'ready' && !item.has_diarization && !activePipelineMediaIds.has(item.id),
  ).length
  const progressMedia = (media.data ?? []).find((item) => item.id === progressMediaId) ?? null
  const progressJobs = (projectJobs.data ?? []).filter(
    (job) => job.media_file_id === progressMediaId && PIPELINE_JOB_TYPES.has(job.type),
  )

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
          <div className="text-sm font-medium text-violet-200">Drop audio/video to upload</div>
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
              accept="audio/*,video/*,.wav,.mp3,.flac,.m4a,.ogg,.mp4,.mkv"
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
                  ? 'Every ready file has completed diarization, or no media is ready yet'
                  : `Run diarization on ${pipelineCandidateCount} ready file${pipelineCandidateCount === 1 ? '' : 's'}`
              }
              onClick={() => setConfirmRunAll(true)}
            >
              {runPipelineAll.isPending ? 'Queuing…' : 'Run diarization pipeline'}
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

      {stats.data ? (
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
                        <div className="mono truncate" title={m.sha256}>
                          {m.sha256.slice(0, 12)}
                        </div>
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
                            onClick={() => setTranscriptionTarget(m)}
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
        onCancel={() => setPendingFiles(null)}
        onConfirm={() => {
          if (pendingFiles) handleFiles(pendingFiles, keepVideo)
        }}
      />
      <ConfirmDialog
        open={!!pipelineRunTarget}
        title={pipelineRunTarget?.has_diarization ? 'Re-run pipeline?' : 'Run pipeline?'}
        description={pipelineRunTarget ? (
          <>
            Run the project pipeline for <span className="font-medium text-zinc-300">{pipelineRunTarget.display_name}</span> using this project&apos;s current pipeline settings.
            {pipelineRunTarget.has_diarization ? ' This creates a new diarization revision; the prior revision remains in history.' : ''}
          </>
        ) : undefined}
        confirmLabel={pipelineRunTarget?.has_diarization ? 'Re-run pipeline' : 'Run pipeline'}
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
          </>
        ) : undefined}
        confirmLabel={transcriptionTarget?.transcription.text_segment_count ? 'Re-transcribe' : 'Transcribe'}
        busy={runPreset.isPending && runPreset.variables?.action.id === TRANSCRIBE_AUDIO.id}
        onCancel={() => setTranscriptionTarget(null)}
        onConfirm={() => {
          if (!transcriptionTarget) return
          runPreset.mutate(
            { mediaId: transcriptionTarget.id, action: TRANSCRIBE_AUDIO },
            { onSuccess: () => setTranscriptionTarget(null) },
          )
        }}
      />
      <ConfirmDialog
        open={confirmRunAll}
        title="Run pipeline for ready media?"
        description={
          <>
            Queue the project pipeline for {pipelineCandidateCount} ready file{pipelineCandidateCount === 1 ? '' : 's'} that have not completed diarization. The current project pipeline settings will be used.
          </>
        }
        confirmLabel={`Run ${pipelineCandidateCount} pipeline${pipelineCandidateCount === 1 ? '' : 's'}`}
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
