// Project speakers: per-speaker evidence, audition, and a working path to a
// global identity before (or without) the batch matcher — candidates with
// similarity scores, manual linking, and create-new-identity.

import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, speakerAudioExportUrl } from '../lib/api'
import type {
  GlobalSpeakerOut,
  JobOut,
  SpeakerCandidateOut,
  SpeakerOut,
  SpeakerSegmentOut,
  SpeakerStatsOut,
} from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { msToClock } from '../lib/format'
import { AuditionButton } from '../components/AuditionButton'
import { Empty, ErrorNote, Loading, PageHeader } from '../components/bits'
import { showToast } from '../lib/toast'

function similarity(distance: number): string {
  return `${Math.round((1 - Math.min(Math.max(distance, 0), 1)) * 100)}%`
}

export function ProjectSpeakersPage() {
  const { projectId, project, isLoading: projectLoading } = useProjectScope()
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  const [selectedId, setSelectedId] = useState<string | null>(null)

  const speakers = useQuery({
    queryKey: ['speakers', projectId],
    queryFn: () => api.get<SpeakerOut[]>(`/projects/${projectId}/speakers`),
    enabled: !!projectId,
  })
  const stats = useQuery({
    queryKey: ['speaker-stats', projectId],
    queryFn: () => api.get<SpeakerStatsOut[]>(`/projects/${projectId}/speakers/stats`),
    enabled: !!projectId,
  })
  const globalSpeakers = useQuery({
    queryKey: ['global-speakers'],
    queryFn: () => api.get<GlobalSpeakerOut[]>('/global-speakers'),
  })
  const jobs = useQuery({
    queryKey: ['project-jobs', projectId],
    queryFn: () => api.get<JobOut[]>(`/jobs?project_id=${projectId}&limit=50`),
    enabled: !!projectId,
  })
  const match = useMutation({
    mutationFn: () => api.post<JobOut>(`/projects/${projectId}/process`, { preset: 'match_speakers', params: {} }),
    onSuccess: () => {
      showToast('info', 'Speaker matching queued')
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['project-jobs', projectId] })
    },
  })

  const lastMatchJob = useMemo(
    () => (jobs.data ?? []).find((j) => j.type === 'match_speakers') ?? null,
    [jobs.data],
  )

  const statsById = useMemo(
    () => new Map((stats.data ?? []).map((s) => [s.speaker_id, s])),
    [stats.data],
  )

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    const all = speakers.data ?? []
    return q ? all.filter((speaker) => speaker.label.toLowerCase().includes(q) || (speaker.notes ?? '').toLowerCase().includes(q)) : all
  }, [search, speakers.data])
  const selected = filtered.find((speaker) => speaker.id === selectedId) ?? filtered[0] ?? null
  const globalById = new Map((globalSpeakers.data ?? []).map((speaker) => [speaker.id, speaker]))

  if (projectLoading || speakers.isLoading) return <Loading />
  if (speakers.isError) return <ErrorNote error={speakers.error} />
  if (!projectId || !project) return <ErrorNote error="Project not found." />

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="Project speakers"
        sub={<><Link to={`/projects/${projectId}`} className="hover:text-violet-300">{project.name}</Link> / identities found in this project's media</>}
        actions={
          <span className="flex items-center gap-2">
            {lastMatchJob && ['queued', 'running'].includes(lastMatchJob.status) ? (
              <span className="rounded-full border border-violet-400/25 bg-violet-400/10 px-2.5 py-1 text-xs text-violet-300">
                matching… {Math.round((lastMatchJob.progress ?? 0) * 100)}%
              </span>
            ) : lastMatchJob?.status === 'failed' ? (
              <span className="rounded-full border border-red-400/25 bg-red-400/10 px-2.5 py-1 text-xs text-red-300" title={lastMatchJob.error ?? undefined}>
                last match failed
              </span>
            ) : null}
            <button
              type="button"
              className="btn btn-accent"
              disabled={match.isPending || (!!lastMatchJob && ['queued', 'running'].includes(lastMatchJob.status))}
              onClick={() => match.mutate()}
            >
              {match.isPending ? 'Queuing…' : 'Match global identities'}
            </button>
          </span>
        }
      />
      {match.isError ? <div className="mb-4"><ErrorNote error={match.error} /></div> : null}

      {(speakers.data ?? []).length === 0 ? (
        <Empty>
          No speakers in this project yet. Diarize media in the <Link className="text-violet-300 hover:underline" to={`/projects/${projectId}`}>library</Link> first.
        </Empty>
      ) : (
        <div className="grid gap-5 lg:grid-cols-[19rem_1fr]">
          <aside>
            <input className="input mb-3" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Filter project speakers…" />
            <div className="space-y-1.5">
              {filtered.map((speaker) => {
                const global = speaker.global_speaker_id ? globalById.get(speaker.global_speaker_id) : null
                const stat = statsById.get(speaker.id)
                return (
                  <div
                    key={speaker.id}
                    role="button"
                    tabIndex={0}
                    className={`flex w-full cursor-pointer items-center gap-3 rounded-xl border px-3 py-2.5 text-left transition-all ${selected?.id === speaker.id ? 'border-violet-400/45 bg-violet-400/10 shadow-sm' : 'border-edge bg-panel hover:border-edge2 hover:bg-panel2'}`}
                    onClick={() => setSelectedId(speaker.id)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter' || event.key === ' ') {
                        event.preventDefault()
                        setSelectedId(speaker.id)
                      }
                    }}
                  >
                    <span className="h-3 w-3 shrink-0 rounded-full border border-black/20" style={{ backgroundColor: speaker.color ?? '#71717a' }} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-medium text-zinc-200">{speaker.label}</span>
                      <span className="block truncate text-[11px] text-zinc-500">
                        {speaker.media_name ? `${speaker.media_name} · ` : ''}
                        {global ? `Matched to ${global.name}` : 'Local identity'}
                        {stat ? ` · ${msToClock(stat.speech_ms)} · ${stat.file_count} file${stat.file_count === 1 ? '' : 's'}` : ''}
                      </span>
                    </span>
                    <AuditionButton samplePath={`/speakers/${speaker.id}/sample`} title={`Play a sample of ${speaker.label}`} />
                  </div>
                )
              })}
            </div>
          </aside>
          {selected ? (
            <ProjectSpeakerDetail
              key={selected.id}
              speaker={selected}
              stat={statsById.get(selected.id) ?? null}
              globalSpeaker={selected.global_speaker_id ? globalById.get(selected.global_speaker_id) ?? null : null}
              globalSpeakers={globalSpeakers.data ?? []}
            />
          ) : <Empty>No speaker matches that filter.</Empty>}
        </div>
      )}
    </div>
  )
}

function ProjectSpeakerDetail({
  speaker, stat, globalSpeaker, globalSpeakers,
}: {
  speaker: SpeakerOut
  stat: SpeakerStatsOut | null
  globalSpeaker: GlobalSpeakerOut | null
  globalSpeakers: GlobalSpeakerOut[]
}) {
  const queryClient = useQueryClient()
  const [label, setLabel] = useState(speaker.label)
  const [notes, setNotes] = useState(speaker.notes ?? '')
  const [manualTarget, setManualTarget] = useState('')

  useEffect(() => {
    setLabel(speaker.label)
    setNotes(speaker.notes ?? '')
    setManualTarget('')
  }, [speaker])

  const candidates = useQuery({
    queryKey: ['speaker-candidates', speaker.id],
    queryFn: () => api.get<SpeakerCandidateOut[]>(`/speakers/${speaker.id}/candidates`),
    enabled: !speaker.global_speaker_id,
  })
  const segments = useQuery({
    queryKey: ['speaker-segments', speaker.id],
    queryFn: () => api.get<SpeakerSegmentOut[]>(`/speakers/${speaker.id}/segments`),
  })

  const segmentsByMedia = useMemo(() => {
    const groups = new Map<string, { name: string; rows: SpeakerSegmentOut[] }>()
    for (const segment of segments.data ?? []) {
      const group = groups.get(segment.media_file_id) ?? { name: segment.media_name, rows: [] }
      group.rows.push(segment)
      groups.set(segment.media_file_id, group)
    }
    return [...groups.entries()]
  }, [segments.data])

  const invalidateIdentity = () => {
    void queryClient.invalidateQueries({ queryKey: ['speakers', speaker.project_id] })
    void queryClient.invalidateQueries({ queryKey: ['global-speakers'] })
    void queryClient.invalidateQueries({ queryKey: ['speaker-candidates', speaker.id] })
  }

  const save = useMutation({
    mutationFn: () => api.patch<SpeakerOut>(`/speakers/${speaker.id}`, { label: label.trim(), notes }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['speakers', speaker.project_id] }),
  })
  const link = useMutation({
    mutationFn: (globalId: string | null) =>
      api.post<SpeakerOut>(`/speakers/${speaker.id}/link`, { global_speaker_id: globalId }),
    onSuccess: (_, globalId) => {
      showToast('ok', globalId ? 'Speaker linked to global identity' : 'Speaker unlinked')
      invalidateIdentity()
    },
  })
  const promote = useMutation({
    mutationFn: () => api.post<GlobalSpeakerOut>(`/speakers/${speaker.id}/promote-global`, { name: label.trim() || speaker.label }),
    onSuccess: (fresh) => {
      showToast('ok', `Created global identity "${fresh.name}"`)
      invalidateIdentity()
    },
  })

  const dirty = label.trim() !== speaker.label || notes !== (speaker.notes ?? '')
  const identityError = link.error ?? promote.error

  return (
    <div className="space-y-4">
      <div className="card p-5">
        <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="text-[10px] font-semibold tracking-wider text-zinc-500 uppercase">File-local identity</div>
            <h2 className="mt-1 flex items-center gap-2 text-xl font-semibold text-zinc-100">
              {speaker.label}
              <AuditionButton samplePath={`/speakers/${speaker.id}/sample`} title={`Play a sample of ${speaker.label}`} />
            </h2>
            {stat ? (
              <div className="mt-1 text-xs text-zinc-500">
                {speaker.media_name ? `${speaker.media_name} · ` : ''}{msToClock(stat.speech_ms)} of speech · {stat.segment_count} segments · {stat.file_count} file{stat.file_count === 1 ? '' : 's'}
              </div>
            ) : null}
          </div>
          {globalSpeaker ? (
            <Link to={`/speakers?speaker=${globalSpeaker.id}`} className="btn">
              Open {globalSpeaker.name} in registry
            </Link>
          ) : <span className="rounded-full border border-amber-400/25 bg-amber-400/10 px-2.5 py-1 text-xs text-amber-300">Not globally matched</span>}
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <label><span className="label">Display label</span><input className="input" value={label} maxLength={200} onChange={(event) => setLabel(event.target.value)} /></label>
          <div>
            <span className="label">Global identity</span>
            {globalSpeaker ? (
              <div className="flex min-h-10 items-center gap-2 rounded-lg border border-edge bg-ink px-3 text-sm text-zinc-300">
                <span className="min-w-0 flex-1 truncate">{globalSpeaker.name}</span>
                <button
                  type="button"
                  className="btn text-xs"
                  disabled={link.isPending}
                  title="Detach this speaker from the global identity"
                  onClick={() => link.mutate(null)}
                >
                  Unlink
                </button>
              </div>
            ) : (
              <div className="flex min-h-10 items-center rounded-lg border border-edge bg-ink px-3 text-sm text-zinc-500">
                Link a global identity below, or run matching
              </div>
            )}
          </div>
        </div>
        <label className="mt-4 block"><span className="label">Project notes</span><textarea className="input min-h-28 resize-y" value={notes} onChange={(event) => setNotes(event.target.value)} placeholder="Notes specific to this speaker in this project" /></label>
        <div className="mt-4 flex items-center gap-3">
          <button type="button" className="btn btn-accent" disabled={!dirty || !label.trim() || save.isPending} onClick={() => save.mutate()}>{save.isPending ? 'Saving…' : 'Save speaker'}</button>
          {save.isSuccess && !dirty ? <span className="text-xs text-emerald-300">Saved</span> : null}
        </div>
        {save.isError ? <div className="mt-3"><ErrorNote error={save.error} /></div> : null}
      </div>

      {!globalSpeaker ? (
        <div className="card p-5">
          <div className="text-xs font-semibold tracking-wider text-zinc-400 uppercase">Who is this?</div>
          {candidates.isLoading ? <div className="mt-3"><Loading /></div> : null}
          {(candidates.data ?? []).length > 0 ? (
            <div className="mt-3 space-y-1.5">
              <div className="text-[11px] text-zinc-500">Likely matches by voice similarity — listen, then confirm:</div>
              {(candidates.data ?? []).map((c) => (
                <div key={c.global_speaker_id} className="flex flex-wrap items-center gap-2 rounded border border-edge bg-panel2 px-3 py-1.5 text-sm">
                  <AuditionButton samplePath={`/global-speakers/${c.global_speaker_id}/sample`} title={`Play a sample of ${c.name}`} />
                  <Link to={`/speakers?speaker=${c.global_speaker_id}`} className="font-medium text-zinc-200 hover:text-violet-300">{c.name}</Link>
                  <span className="text-[11px] text-zinc-500">{similarity(c.distance)} similar · {c.sample_seconds.toFixed(0)}s evidence</span>
                  <button
                    type="button"
                    className="btn ml-auto text-xs"
                    disabled={link.isPending}
                    onClick={() => link.mutate(c.global_speaker_id)}
                  >
                    {link.isPending ? 'Linking…' : 'This is them'}
                  </button>
                </div>
              ))}
            </div>
          ) : !candidates.isLoading ? (
            <p className="mt-2 text-xs text-zinc-600">
              No similarity candidates yet — embeddings appear after the first matching run. You can
              still link manually below.
            </p>
          ) : null}
          <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-edge/60 pt-3 text-sm">
            <select className="input w-60" value={manualTarget} onChange={(e) => setManualTarget(e.target.value)} aria-label="Link to global speaker">
              <option value="">Link to existing identity…</option>
              {globalSpeakers.map((g) => (
                <option key={g.id} value={g.id}>{g.name} ({g.sample_seconds.toFixed(0)}s)</option>
              ))}
            </select>
            <button
              type="button"
              className="btn"
              disabled={!manualTarget || link.isPending}
              onClick={() => link.mutate(manualTarget)}
            >
              Link
            </button>
            <span className="text-zinc-600">or</span>
            <button
              type="button"
              className="btn"
              disabled={promote.isPending}
              title="Create a brand-new global identity from this speaker"
              onClick={() => promote.mutate()}
            >
              {promote.isPending ? 'Creating…' : `Create global identity "${label.trim() || speaker.label}"`}
            </button>
          </div>
          {identityError != null ? <div className="mt-3"><ErrorNote error={identityError} /></div> : null}
        </div>
      ) : null}

      <div className="card p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="text-xs font-semibold tracking-wider text-zinc-400 uppercase">
              Segment evidence
            </div>
            <p className="mt-1 text-xs text-zinc-500">
              Listen to or export any current-revision segment independently.
            </p>
          </div>
          {(segments.data ?? []).length > 0 ? (
            <a
              className="btn btn-accent"
              href={speakerAudioExportUrl(speaker.id)}
              download
              title="Concatenate every current segment for this project speaker into one WAV"
            >
              Export all WAV
            </a>
          ) : null}
        </div>
        {segments.isLoading ? <div className="mt-4"><Loading /></div> : null}
        {segments.isError ? <div className="mt-4"><ErrorNote error={segments.error} /></div> : null}
        {!segments.isLoading && !segments.isError && (segments.data ?? []).length === 0 ? (
          <div className="mt-4"><Empty>No current-revision segments reference this speaker.</Empty></div>
        ) : null}
        {segmentsByMedia.length > 0 ? (
          <div className="mt-4 max-h-[38rem] space-y-4 overflow-y-auto pr-1">
            {segmentsByMedia.map(([mediaId, group]) => (
              <section key={mediaId}>
                <div className="mb-1.5 flex items-center gap-2 text-xs">
                  <Link to={`/media/${mediaId}`} className="truncate font-medium text-zinc-300 hover:text-violet-300">
                    {group.name}
                  </Link>
                  <span className="shrink-0 text-zinc-600">
                    {group.rows.length} segment{group.rows.length === 1 ? '' : 's'}, {' '}
                    {msToClock(group.rows.reduce((total, row) => total + row.end_ms - row.start_ms, 0))}
                  </span>
                </div>
                <div className="space-y-1.5">
                  {group.rows.map((segment, index) => (
                    <div
                      key={segment.id}
                      className="flex items-start gap-2 rounded-lg border border-edge bg-panel2 px-3 py-2 text-sm"
                    >
                      <AuditionButton
                        sample={{
                          media_file_id: segment.media_file_id,
                          start_ms: segment.start_ms,
                          end_ms: segment.end_ms,
                          speaker_label: speaker.label,
                          media_name: segment.media_name,
                        }}
                        title={`Play segment ${index + 1} from ${segment.media_name}`}
                        className="mt-0.5"
                      />
                      <span className="w-28 shrink-0 font-mono text-[11px] leading-6 text-zinc-400">
                        {msToClock(segment.start_ms, true)} - {msToClock(segment.end_ms, true)}
                      </span>
                      <span className="min-w-0 flex-1 py-0.5 text-xs leading-5 text-zinc-400">
                        {segment.text?.trim() || <span className="italic text-zinc-600">No transcript text</span>}
                      </span>
                      <span className="flex shrink-0 items-center gap-1.5">
                        <span className="text-[10px] text-zinc-600">
                          {((segment.end_ms - segment.start_ms) / 1000).toFixed(1)}s
                        </span>
                        <a
                          className="btn text-xs"
                          href={speakerAudioExportUrl(speaker.id, segment.id)}
                          download
                          title={`Export this ${speaker.label} segment as WAV`}
                        >
                          Export WAV
                        </a>
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            ))}
          </div>
        ) : null}
        {segmentsByMedia.length > 1 ? (
          <p className="mt-3 text-[11px] text-zinc-600">
            Aggregate export follows the file order shown above, then chronological segment order within each file.
          </p>
        ) : null}
      </div>

      <div className="card p-5">
        <div className="text-xs font-semibold tracking-wider text-zinc-400 uppercase">How scope works</div>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-zinc-500">
          This label and note belong only to this project. The global identity links it to the same
          person in other projects, where merging, splitting, exports and voice enrollment are
          managed centrally.
        </p>
      </div>
    </div>
  )
}
