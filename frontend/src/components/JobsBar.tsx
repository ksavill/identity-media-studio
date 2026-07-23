import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { JobOut } from '../lib/api'
import type { StudioEvent } from '../lib/useEvents'
import { formatDate, shortId } from '../lib/format'
import { DialogFrame } from './Dialog'
import { ErrorNote } from './bits'
import { StatusChip } from './StatusChip'

function Progress({ value }: { value: number }) {
  const pct = Math.round(Math.min(1, Math.max(0, value)) * 100)
  return (
    <div
      className="h-1.5 w-full overflow-hidden rounded-full bg-edge2"
      role="progressbar"
      aria-label="Job progress"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct}
    >
      <div
        className="h-full rounded-full bg-violet-400 transition-[width] duration-300"
        style={{ width: `${pct}%` }}
      />
    </div>
  )
}

const ACTIVE = new Set(['queued', 'running'])

const JOB_LABELS: Record<string, string> = {
  ingest: 'Ingest media',
  separate: 'Separate audio',
  diarize: 'Diarize speakers',
  transcribe: 'Transcribe audio',
  diarize_transcribe: 'Diarize and transcribe',
  match_speakers: 'Match speakers',
  export_speakers: 'Export speaker audio',
  replace_voice: 'Replace voice',
  train_voice: 'Train voice',
  voice_lab: 'Voice Lab render',
}

function jobLabel(type: string): string {
  return JOB_LABELS[type] ?? type.replaceAll('_', ' ')
}

function statusWeight(s: string): number {
  if (s === 'running') return 0
  if (s === 'queued') return 1
  return 2
}

function JobDetails({
  job,
  retrying,
  dismissing,
  retryError,
  dismissError,
  onClose,
  onRetry,
  onDismiss,
}: {
  job: JobOut | null
  retrying: boolean
  dismissing: boolean
  retryError: unknown
  dismissError: unknown
  onClose(): void
  onRetry(jobId: string): void
  onDismiss(jobId: string): void
}) {
  if (!job) return null
  const progress = Math.round(job.progress * 100)
  return (
    <DialogFrame
      open
      title={jobLabel(job.type)}
      description={<>Job <span className="font-mono text-zinc-400">{shortId(job.id)}</span></>}
      onCancel={onClose}
    >
      <div className="max-h-[65vh] space-y-4 overflow-y-auto px-5 py-4 text-sm">
        <div className="flex items-center justify-between gap-3">
          <StatusChip status={job.status} />
          <span className="text-xs text-zinc-500">
            Attempt{job.max_attempts === 1 ? '' : 's'} {job.attempts} of {job.max_attempts}
          </span>
        </div>

        {job.status === 'failed' ? (
          <section className="rounded-lg border border-red-400/25 bg-red-400/10 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-[11px] font-semibold tracking-wider text-red-300 uppercase">Failure reason</h3>
              {job.error_code ? (
                <span className="rounded-full border border-red-400/25 px-2 py-0.5 font-mono text-[10px] text-red-300">
                  {job.error_code}
                </span>
              ) : null}
            </div>
            <div className="mt-2 whitespace-pre-wrap break-words font-mono text-xs leading-relaxed text-red-200">
              {job.error || 'The worker did not provide an error message.'}
            </div>
          </section>
        ) : null}

        {job.error_remediation ? (
          <section className="rounded-lg border border-violet-400/20 bg-violet-400/8 p-3">
            <h3 className="text-[11px] font-semibold tracking-wider text-violet-300 uppercase">What to do</h3>
            <p className="mt-1.5 text-xs leading-relaxed text-zinc-300">{job.error_remediation}</p>
          </section>
        ) : null}

        {job.resolved_at ? (
          <div className="rounded-md border border-emerald-400/25 bg-emerald-400/10 px-3 py-2 text-xs text-emerald-200">
            Resolved as {job.resolution?.replaceAll('_', ' ') ?? 'historical'} on {formatDate(job.resolved_at)}.
          </div>
        ) : null}

        <dl className="grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-xs">
          <dt className="text-zinc-600">Last step</dt>
          <dd className="break-words text-zinc-300">{job.progress_message || `${progress}% complete`}</dd>
          <dt className="text-zinc-600">Lane</dt>
          <dd className="text-zinc-300">{job.lane}</dd>
          {job.media_file_id ? (
            <>
              <dt className="text-zinc-600">Media</dt>
              <dd><Link to={`/media/${job.media_file_id}`} onClick={onClose} className="font-mono text-violet-300 hover:underline">{job.media_file_id}</Link></dd>
            </>
          ) : null}
          {job.project_id ? (
            <>
              <dt className="text-zinc-600">Project</dt>
              <dd><Link to={`/projects/${job.project_id}`} onClick={onClose} className="font-mono text-violet-300 hover:underline">{job.project_id}</Link></dd>
            </>
          ) : null}
          <dt className="text-zinc-600">Queued</dt>
          <dd className="text-zinc-300">{formatDate(job.queued_at)}</dd>
          <dt className="text-zinc-600">Started</dt>
          <dd className="text-zinc-300">{formatDate(job.started_at)}</dd>
          <dt className="text-zinc-600">Finished</dt>
          <dd className="text-zinc-300">{formatDate(job.finished_at)}</dd>
          <dt className="text-zinc-600">Job ID</dt>
          <dd className="break-all font-mono text-zinc-400">{job.id}</dd>
        </dl>

        {job.status === 'failed' && !job.can_retry ? (
          <div className="rounded-md border border-amber-400/25 bg-amber-400/10 px-3 py-2 text-xs leading-relaxed text-amber-200">
            {job.retry_unavailable_reason || 'This job cannot be retried.'}
          </div>
        ) : null}
        {retryError ? <ErrorNote error={retryError} /> : null}
        {dismissError ? <ErrorNote error={dismissError} /> : null}
      </div>
      <div className="flex justify-end gap-2 border-t border-edge px-5 py-4">
        <button type="button" className="btn" disabled={retrying || dismissing} onClick={onClose}>Close</button>
        {job.status === 'failed' && !job.resolved_at ? (
          <button
            type="button"
            className="btn"
            disabled={retrying || dismissing}
            onClick={() => onDismiss(job.id)}
          >
            {dismissing ? 'Dismissing…' : 'Dismiss'}
          </button>
        ) : null}
        {job.can_retry ? (
          <button
            type="button"
            className="btn btn-accent"
            disabled={retrying || dismissing}
            onClick={() => onRetry(job.id)}
          >
            {retrying ? 'Retrying…' : 'Retry job'}
          </button>
        ) : null}
      </div>
    </DialogFrame>
  )
}

export function JobsBar({ events, connected }: { events: StudioEvent[]; connected: boolean }) {
  const [open, setOpen] = useState(false)
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null)
  const [searchParams, setSearchParams] = useSearchParams()
  const queryClient = useQueryClient()
  const filter = searchParams.get('jobs') === 'failed' ? 'failed' : 'all'

  useEffect(() => {
    if (filter === 'failed') setOpen(true)
  }, [filter])

  const jobsQuery = useQuery({
    queryKey: ['jobs', 'recent'],
    queryFn: () => api.get<JobOut[]>('/jobs?limit=50'),
    refetchInterval: 15_000,
  })

  const failedJobsQuery = useQuery({
    queryKey: ['jobs', 'failed'],
    queryFn: () => api.get<JobOut[]>('/jobs?status=failed&limit=500'),
    enabled: filter === 'failed',
    refetchInterval: filter === 'failed' ? 15_000 : false,
  })

  const cancel = useMutation({
    mutationFn: (jobId: string) => api.post<JobOut>(`/jobs/${jobId}/cancel`),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['jobs'] }),
  })

  const retry = useMutation({
    mutationFn: (jobId: string) => api.post<JobOut>(`/jobs/${jobId}/retry`),
    onSuccess: (_job, jobId) => {
      if (selectedJobId === jobId) setSelectedJobId(null)
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['project-jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['workspace-overview'] })
    },
  })

  const dismiss = useMutation({
    mutationFn: (jobId: string) => api.post<JobOut>(`/jobs/${jobId}/dismiss`),
    onSuccess: (_job, jobId) => {
      if (selectedJobId === jobId) setSelectedJobId(null)
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['project-jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['workspace-overview'] })
    },
  })

  const recentJobs = [...(jobsQuery.data ?? [])].sort((a, b) => {
    const w = statusWeight(a.status) - statusWeight(b.status)
    if (w !== 0) return w
    return b.queued_at.localeCompare(a.queued_at)
  })
  const visibleQuery = filter === 'failed' ? failedJobsQuery : jobsQuery
  const jobs = [...(visibleQuery.data ?? [])].sort((a, b) => {
    const w = statusWeight(a.status) - statusWeight(b.status)
    if (w !== 0) return w
    return b.queued_at.localeCompare(a.queued_at)
  })

  const running = recentJobs.filter((j) => j.status === 'running')
  const queued = recentJobs.filter((j) => j.status === 'queued')
  const headline = running[0] ?? queued[0]
  const selectedJob = jobs.find((job) => job.id === selectedJobId)
    ?? recentJobs.find((job) => job.id === selectedJobId)
    ?? null

  const changeFilter = (next: 'all' | 'failed') => {
    const nextParams = new URLSearchParams(searchParams)
    if (next === 'failed') nextParams.set('jobs', 'failed')
    else nextParams.delete('jobs')
    setSearchParams(nextParams, { replace: true })
  }

  const togglePanel = () => {
    if (open) {
      setOpen(false)
      if (filter === 'failed') changeFilter('all')
    } else {
      setOpen(true)
    }
  }

  return (
    <div className="shrink-0 border-t border-edge bg-panel">
      <button
        type="button"
        onClick={togglePanel}
        aria-expanded={open}
        aria-controls="jobs-panel"
        className="flex w-full cursor-pointer items-center gap-4 px-4 py-2 text-left hover:bg-panel2"
      >
        <span className="flex items-center gap-2 text-xs font-semibold tracking-wider text-zinc-300 uppercase">
          <span className={`transition-transform ${open ? 'rotate-180' : ''}`}>▾</span>
          Jobs
        </span>
        <span className="text-xs text-zinc-500">
          {running.length > 0 || queued.length > 0 ? (
            <>
              <span className="text-amber-300">{running.length} running</span>
              <span className="mx-1.5 text-zinc-700">·</span>
              <span>{queued.length} queued</span>
            </>
          ) : (
            'idle'
          )}
        </span>
        {headline ? (
          <span className="flex min-w-0 flex-1 items-center gap-3">
            <span className="truncate text-xs text-zinc-400">
              {jobLabel(headline.type)}
              {headline.progress_message ? (
                <span className="text-zinc-600"> — {headline.progress_message}</span>
              ) : null}
            </span>
            <span className="w-40 max-w-40 shrink-0">
              <Progress value={headline.progress} />
            </span>
          </span>
        ) : (
          <span className="flex-1" />
        )}
        <span
          className="flex items-center gap-1.5 text-[11px] text-zinc-500"
          title={connected ? 'Event stream connected' : 'Event stream disconnected — retrying'}
        >
          <span
            className={`h-1.5 w-1.5 rounded-full ${connected ? 'bg-emerald-400' : 'animate-pulse bg-red-400'}`}
          />
          {connected ? 'live' : 'offline'}
        </span>
      </button>

      {open ? (
        <div id="jobs-panel" className="flex h-80 border-t border-edge">
          <div className="flex min-w-0 flex-1 flex-col">
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-edge px-3 py-2">
              <div className="flex items-center gap-1" aria-label="Filter jobs">
                <button
                  type="button"
                  className={`rounded-md px-2.5 py-1 text-xs ${filter === 'all' ? 'bg-violet-400/15 text-violet-300' : 'text-zinc-500 hover:bg-panel2 hover:text-zinc-300'}`}
                  aria-pressed={filter === 'all'}
                  onClick={() => changeFilter('all')}
                >
                  Recent
                </button>
                <button
                  type="button"
                  className={`rounded-md px-2.5 py-1 text-xs ${filter === 'failed' ? 'bg-red-400/15 text-red-300' : 'text-zinc-500 hover:bg-panel2 hover:text-zinc-300'}`}
                  aria-pressed={filter === 'failed'}
                  onClick={() => changeFilter('failed')}
                >
                  Failed
                </button>
              </div>
              <span className="text-[11px] text-zinc-600">
                {filter === 'failed' ? `${jobs.length} failed job${jobs.length === 1 ? '' : 's'}` : 'Latest 50 jobs'}
              </span>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto">
              {visibleQuery.isLoading ? (
                <div className="px-4 py-6 text-center text-sm text-zinc-600">Loading jobs…</div>
              ) : visibleQuery.isError ? (
                <div className="p-3"><ErrorNote error={visibleQuery.error} /></div>
              ) : jobs.length === 0 ? (
                <div className="px-4 py-6 text-center text-sm text-zinc-600">
                  {filter === 'failed' ? 'No failed jobs.' : 'No jobs yet.'}
                </div>
              ) : (
                <table className="w-full border-collapse text-xs">
                  <thead className="sticky top-0 bg-panel">
                    <tr>
                      <th scope="col" className="th">Job</th>
                      <th scope="col" className="th">Status</th>
                      <th scope="col" className="th w-56">Progress</th>
                      <th scope="col" className="th">Target</th>
                      <th scope="col" className="th">Queued</th>
                      <th scope="col" className="th"><span className="sr-only">Actions</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    {jobs.map((j) => (
                      <tr key={j.id} className="hover:bg-panel2/60">
                        <td className="td">
                          <div className="font-medium text-zinc-300">{jobLabel(j.type)}</div>
                          <div className="mono">{shortId(j.id)} · {j.type} · lane {j.lane}</div>
                        </td>
                        <td className="td"><StatusChip status={j.status} title={j.error ?? undefined} /></td>
                        <td className="td">
                          <Progress value={j.status === 'succeeded' ? 1 : j.progress} />
                          <div className={`mt-1 truncate text-[11px] ${j.status === 'failed' ? 'text-red-300' : 'text-zinc-500'}`}>
                            {j.status === 'failed' && j.error ? j.error : (j.progress_message ?? `${Math.round(j.progress * 100)}%`)}
                          </div>
                        </td>
                        <td className="td">
                          <span className="mono">
                            {j.media_file_id ? `media ${shortId(j.media_file_id)}` : j.project_id ? `project ${shortId(j.project_id)}` : '–'}
                          </span>
                        </td>
                        <td className="td whitespace-nowrap text-zinc-500">{formatDate(j.queued_at)}</td>
                        <td className="td">
                          <div className="flex justify-end gap-1.5">
                            <button
                              type="button"
                              className="btn"
                              onClick={() => {
                                retry.reset()
                                dismiss.reset()
                                setSelectedJobId(j.id)
                              }}
                            >
                              Details
                            </button>
                            {j.can_retry ? (
                              <button
                                type="button"
                                className="btn btn-accent"
                                disabled={retry.isPending && retry.variables === j.id}
                                onClick={() => retry.mutate(j.id)}
                              >
                                {retry.isPending && retry.variables === j.id ? 'Retrying…' : 'Retry'}
                              </button>
                            ) : ACTIVE.has(j.status) ? (
                              <button
                                type="button"
                                className="btn btn-danger"
                                disabled={cancel.isPending && cancel.variables === j.id}
                                onClick={() => cancel.mutate(j.id)}
                              >
                                Cancel
                              </button>
                            ) : null}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {retry.isError && !selectedJobId ? <div className="p-3"><ErrorNote error={retry.error} /></div> : null}
              {cancel.isError ? <div className="p-3"><ErrorNote error={cancel.error} /></div> : null}
            </div>
          </div>

          <aside className="hidden w-80 shrink-0 flex-col border-l border-edge md:flex">
            <div className="border-b border-edge px-3 py-1.5 text-[11px] font-semibold tracking-wider text-zinc-500 uppercase">
              Event feed
            </div>
            <div className="flex-1 overflow-y-auto px-3 py-2 font-mono text-[11px] leading-5 text-zinc-500">
              {events.length === 0 ? (
                <div className="text-zinc-700">Waiting for events…</div>
              ) : (
                events.map((e, i) => (
                  <div key={`${e.receivedAt}-${i}`} className="truncate">
                    <span className="text-zinc-700">{new Date(e.receivedAt).toLocaleTimeString(undefined, { hour12: false })}</span>{' '}
                    <span className="text-violet-300">{e.kind}</span>
                    {e.status ? <span> {e.status}</span> : null}
                    {typeof e.progress === 'number' ? <span className="text-zinc-600"> {Math.round(e.progress * 100)}%</span> : null}
                    {e.message ? <span className="text-zinc-400"> — {e.message}</span> : null}
                  </div>
                ))
              )}
            </div>
          </aside>
        </div>
      ) : null}

      <JobDetails
        job={selectedJob}
        retrying={retry.isPending && retry.variables === selectedJob?.id}
        dismissing={dismiss.isPending && dismiss.variables === selectedJob?.id}
        retryError={retry.isError && retry.variables === selectedJob?.id ? retry.error : null}
        dismissError={dismiss.isError && dismiss.variables === selectedJob?.id ? dismiss.error : null}
        onClose={() => setSelectedJobId(null)}
        onRetry={(jobId) => retry.mutate(jobId)}
        onDismiss={(jobId) => dismiss.mutate(jobId)}
      />
    </div>
  )
}
