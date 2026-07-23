// Speaker Hub (PLAN.md §6.2), hub-of-identity edition: each global speaker is a
// dossier — audible evidence, appearances grouped by project, linked voice
// profiles, embedding-suggested duplicates — so curation is review-and-confirm
// rather than blind bookkeeping.

import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { API_BASE, api } from '../lib/api'
import type {
  AssetOut,
  ConsentType,
  GlobalSpeakerAppearance,
  GlobalSpeakerOut,
  JobOut,
  RenderWithContextOut,
  SimilarSpeakerOut,
  VoiceProfileOut,
  WorkspaceOverviewOut,
} from '../lib/api'
import { msToClock } from '../lib/format'
import { AuditionButton } from '../components/AuditionButton'
import { StatusChip } from '../components/StatusChip'
import { Empty, ErrorNote, Loading, PageHeader } from '../components/bits'
import { ConfirmDialog } from '../components/Dialog'
import { showToast } from '../lib/toast'

type SortMode = 'name' | 'speech' | 'files'

const AUTO_NAME = /^speaker_\d+$/i

function ColorDot({ color }: { color: string | null }) {
  return (
    <span
      className="h-2.5 w-2.5 shrink-0 rounded-full border border-black/20"
      style={{ backgroundColor: color ?? '#71717a' }}
    />
  )
}

function similarity(distance: number): string {
  return `${Math.round((1 - Math.min(Math.max(distance, 0), 1)) * 100)}%`
}

export function SpeakersPage() {
  const qc = useQueryClient()
  const [params, setParams] = useSearchParams()
  const [search, setSearch] = useState('')
  const [sort, setSort] = useState<SortMode>('speech')
  const [selectedId, setSelectedId] = useState<string | null>(params.get('speaker'))

  const speakers = useQuery({
    queryKey: ['global-speakers'],
    queryFn: () => api.get<GlobalSpeakerOut[]>('/global-speakers'),
  })

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    const all = speakers.data ?? []
    const hits = q
      ? all.filter((s) => s.name.toLowerCase().includes(q) || (s.notes ?? '').toLowerCase().includes(q))
      : [...all]
    if (sort === 'speech') hits.sort((a, b) => b.speech_ms - a.speech_ms)
    else if (sort === 'files') hits.sort((a, b) => b.file_count - a.file_count)
    else hits.sort((a, b) => a.name.localeCompare(b.name))
    return hits
  }, [speakers.data, search, sort])

  const allSpeakers = speakers.data ?? []
  const selected = allSpeakers.find((s) => s.id === selectedId) ?? filtered[0] ?? null
  const selectionOutsideFilter = !!selected && !filtered.some((speaker) => speaker.id === selected.id)

  useEffect(() => {
    if (!selected || selected.id === selectedId) return
    setSelectedId(selected.id)
    setParams({ speaker: selected.id }, { replace: true })
  }, [selected, selectedId, setParams])

  if (speakers.isLoading) return <Loading />
  if (speakers.error) return <ErrorNote error={speakers.error} />

  return (
    <div>
      <PageHeader
        title="Speaker registry"
        sub="Every identity across the workspace: evidence, appearances, duplicates and voice profiles in one place."
      />
      {(speakers.data ?? []).length === 0 ? (
        <RegistryEmptyState />
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[20rem_1fr]">
          <div>
            <div className="mb-2 flex gap-1.5">
              <input
                className="input min-w-0 flex-1"
                placeholder="Search speakers…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              <select
                className="input w-24 shrink-0"
                aria-label="Sort speakers"
                value={sort}
                onChange={(e) => setSort(e.target.value as SortMode)}
              >
                <option value="speech">speech</option>
                <option value="files">files</option>
                <option value="name">name</option>
              </select>
            </div>
            {selectionOutsideFilter ? (
              <div className="mb-2 rounded-md border border-amber-400/20 bg-amber-400/8 px-3 py-2 text-xs text-amber-300">
                The selected speaker is not in this filter. Their details remain open.
              </div>
            ) : null}
            <div className="space-y-1">
              {filtered.map((s) => (
                <button
                  key={s.id}
                  onClick={() => {
                    setSelectedId(s.id)
                    setParams({ speaker: s.id }, { replace: true })
                  }}
                  className={`block w-full rounded-md border px-3 py-2 text-left text-sm ${
                    selected?.id === s.id
                      ? 'border-violet-400/50 bg-violet-400/10 text-zinc-100'
                      : 'border-edge bg-panel text-zinc-300 hover:border-zinc-600'
                  }`}
                >
                  <div className="flex items-center gap-2">
                    <ColorDot color={s.color} />
                    <span className="min-w-0 flex-1 truncate font-medium">{s.name}</span>
                    {s.voice_profiles.length > 0 ? (
                      <span
                        className="rounded-sm border border-violet-400/30 bg-violet-400/10 px-1 text-[9px] font-semibold uppercase text-violet-300"
                        title={`Voice profile: ${s.voice_profiles.map((p) => p.name).join(', ')}`}
                      >
                        voice
                      </span>
                    ) : null}
                    {AUTO_NAME.test(s.name) ? (
                      <span
                        className="rounded-sm border border-amber-400/30 bg-amber-400/10 px-1 text-[9px] font-semibold uppercase text-amber-300"
                        title="Auto-generated name — listen and identify this person"
                      >
                        name?
                      </span>
                    ) : null}
                  </div>
                  <div className="mt-0.5 pl-[18px] text-[11px] text-zinc-500">
                    {msToClock(s.speech_ms)} · {s.file_count} file{s.file_count === 1 ? '' : 's'} ·{' '}
                    {s.project_count} project{s.project_count === 1 ? '' : 's'}
                  </div>
                </button>
              ))}
              {filtered.length === 0 ? <Empty>No speaker matches the search.</Empty> : null}
            </div>
          </div>
          {selected ? (
            <SpeakerDetail
              key={selected.id}
              speaker={selected}
              others={allSpeakers.filter((s) => s.id !== selected.id)}
              onChanged={() => qc.invalidateQueries({ queryKey: ['global-speakers'] })}
            />
          ) : (
            <Empty>No speaker matches the search.</Empty>
          )}
        </div>
      )}
    </div>
  )
}

/** Actionable empty state: run matching right here instead of a dead-end hint. */
function RegistryEmptyState() {
  const qc = useQueryClient()
  const overview = useQuery({
    queryKey: ['workspace-overview'],
    queryFn: () => api.get<WorkspaceOverviewOut>('/workspace/overview'),
  })
  const match = useMutation({
    mutationFn: (projectId: string) =>
      api.post<JobOut>(`/projects/${projectId}/process`, { preset: 'match_speakers', params: {} }),
    onSuccess: () => {
      showToast('info', 'Speaker matching queued — identities appear here when it finishes')
      void qc.invalidateQueries({ queryKey: ['jobs'] })
    },
  })

  const candidates = (overview.data?.projects ?? []).filter((p) => p.speaker_count > 0)
  return (
    <div className="card px-5 py-6">
      <div className="text-sm font-medium text-zinc-200">No global speakers yet</div>
      <p className="mt-1 max-w-xl text-sm text-zinc-500">
        Diarize media, then run speaker matching to cluster the same person across files and
        projects. Identities appear here for naming, merging and voice enrollment.
      </p>
      {overview.isLoading ? <div className="mt-4"><Loading /></div> : null}
      {match.isError ? <div className="mt-3"><ErrorNote error={match.error} /></div> : null}
      {candidates.length > 0 ? (
        <div className="mt-4 space-y-1.5">
          {candidates.map((p) => (
            <div key={p.id} className="flex flex-wrap items-center gap-2 rounded border border-edge bg-panel2 px-3 py-2 text-sm">
              <Link to={`/projects/${p.id}`} className="font-medium text-zinc-200 hover:text-violet-300">
                {p.name}
              </Link>
              <span className="text-xs text-zinc-500">
                {p.speaker_count} speaker{p.speaker_count === 1 ? '' : 's'}, {p.unmatched_speakers} unmatched
              </span>
              <button
                type="button"
                className="btn btn-accent ml-auto"
                disabled={match.isPending}
                onClick={() => match.mutate(p.id)}
              >
                {match.isPending ? 'Queuing…' : 'Run matching'}
              </button>
            </div>
          ))}
        </div>
      ) : !overview.isLoading ? (
        <p className="mt-3 text-xs text-zinc-600">
          No diarized speakers found in any project yet — start in a project{' '}
          <Link to="/" className="text-violet-300 hover:underline">library</Link>.
        </p>
      ) : null}
    </div>
  )
}

function SpeakerDetail({
  speaker, others, onChanged,
}: {
  speaker: GlobalSpeakerOut
  others: GlobalSpeakerOut[]
  onChanged(): void
}) {
  const qc = useQueryClient()
  const [name, setName] = useState(speaker.name)
  const [notes, setNotes] = useState(speaker.notes ?? '')
  const [mergeTarget, setMergeTarget] = useState('')
  const [showPromote, setShowPromote] = useState(false)
  const [mergeCandidate, setMergeCandidate] = useState<{ id: string; name: string } | null>(null)
  const [splitCandidate, setSplitCandidate] = useState<GlobalSpeakerAppearance | null>(null)

  const appearances = useQuery({
    queryKey: ['global-speaker-appearances', speaker.id],
    queryFn: () => api.get<GlobalSpeakerAppearance[]>(`/global-speakers/${speaker.id}/appearances`),
  })
  const similar = useQuery({
    queryKey: ['global-speaker-similar', speaker.id],
    queryFn: () => api.get<SimilarSpeakerOut[]>(`/global-speakers/${speaker.id}/similar`),
  })

  const patch = useMutation({
    mutationFn: (body: { name?: string; notes?: string }) =>
      api.patch<GlobalSpeakerOut>(`/global-speakers/${speaker.id}`, body),
    onSuccess: onChanged,
  })
  const merge = useMutation({
    mutationFn: (absorbId: string) =>
      api.post<GlobalSpeakerOut>(`/global-speakers/${speaker.id}/merge`, { absorb_id: absorbId }),
    onSuccess: () => {
      setMergeTarget('')
      onChanged()
      qc.invalidateQueries({ queryKey: ['global-speaker-appearances'] })
      qc.invalidateQueries({ queryKey: ['global-speaker-similar'] })
    },
  })
  const split = useMutation({
    mutationFn: (speakerId: string) =>
      api.post<GlobalSpeakerOut>(`/global-speakers/${speaker.id}/split`, { speaker_id: speakerId }),
    onSuccess: () => {
      onChanged()
      qc.invalidateQueries({ queryKey: ['global-speaker-appearances', speaker.id] })
      qc.invalidateQueries({ queryKey: ['global-speaker-similar'] })
    },
  })

  const exports = useQuery({
    queryKey: ['global-speaker-exports', speaker.id],
    queryFn: () => api.get<AssetOut[]>(`/global-speakers/${speaker.id}/exports`),
  })
  const exportAudio = useMutation({
    mutationFn: () => api.post<JobOut>(`/global-speakers/${speaker.id}/export`),
    onSuccess: () => {
      showToast('info', `Audio export queued for ${speaker.name}`)
      qc.invalidateQueries({ queryKey: ['jobs'] })
    },
  })

  const byProject = useMemo(() => {
    const groups = new Map<string, { name: string; rows: GlobalSpeakerAppearance[] }>()
    for (const a of appearances.data ?? []) {
      const g = groups.get(a.project_id) ?? { name: a.project_name, rows: [] }
      g.rows.push(a)
      groups.set(a.project_id, g)
    }
    return [...groups.entries()]
  }, [appearances.data])

  const totalMs = (appearances.data ?? []).reduce((acc, a) => acc + a.speech_ms, 0)
  const error = patch.error ?? merge.error ?? split.error
  const detailDirty = name !== speaker.name || notes !== (speaker.notes ?? '')

  return (
    <div className="space-y-4">
      {/* identity header */}
      <div className="rounded-md border border-edge bg-panel p-4">
        <div className="flex flex-wrap items-center gap-2">
          <ColorDot color={speaker.color} />
          <input
            className="input w-64 text-base font-semibold"
            value={name}
            onChange={(e) => setName(e.target.value)}
            onBlur={() => name.trim() && name !== speaker.name && patch.mutate({ name })}
          />
          <AuditionButton
            samplePath={`/global-speakers/${speaker.id}/sample`}
            title="Play this speaker's longest sample"
          />
          <span className="text-xs text-zinc-500">
            {msToClock(totalMs)} · {speaker.file_count} file{speaker.file_count === 1 ? '' : 's'} ·{' '}
            {speaker.project_count} project{speaker.project_count === 1 ? '' : 's'} ·{' '}
            {speaker.segment_count} segments
          </span>
          {patch.isPending ? <span className="text-xs text-zinc-500">Saving…</span> : null}
          {patch.isSuccess && !detailDirty ? <span className="text-xs text-emerald-300">Saved ✓</span> : null}
          <span className="ml-auto flex gap-2">
            <button
              className="btn"
              disabled={exportAudio.isPending}
              title="Concatenate this speaker's audio across every file"
              onClick={() => exportAudio.mutate()}
            >
              {exportAudio.isPending ? 'Queuing…' : 'Export audio'}
            </button>
          </span>
        </div>
        {(exports.data ?? []).length > 0 && (
          <div className="mt-2 flex flex-wrap gap-2 text-xs">
            {(exports.data ?? []).map((a) => (
              <a
                key={a.id}
                className="rounded border border-edge bg-panel2 px-2 py-1 text-violet-300 hover:border-zinc-600"
                href={`${API_BASE}/assets/${a.id}/download`}
                download
              >
                ⬇ export · {String((a.meta as { seconds?: number }).seconds ?? '?')}s
              </a>
            ))}
          </div>
        )}
        <textarea
          className="input mt-2 w-full resize-none text-sm"
          rows={2}
          placeholder="Notes (who is this?)"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          onBlur={() => notes !== (speaker.notes ?? '') && patch.mutate({ notes })}
        />
        {error != null && <ErrorNote error={error} />}
      </div>

      {/* voice pipeline */}
      <VoiceCard speaker={speaker} showPromote={showPromote} setShowPromote={setShowPromote} />

      {/* duplicates queue */}
      <div className="rounded-md border border-edge bg-panel p-4">
        <div className="mb-2 text-xs font-semibold tracking-wide text-zinc-400 uppercase">
          Possible duplicates
        </div>
        {similar.isLoading ? <Loading /> : null}
        {(similar.data ?? []).length === 0 && !similar.isLoading ? (
          <p className="text-xs text-zinc-600">
            No similar identities by voice embedding. If you still see a duplicate, merge it manually below.
          </p>
        ) : (
          <div className="space-y-1.5">
            {(similar.data ?? []).map((s) => (
              <div
                key={s.id}
                className="flex flex-wrap items-center gap-2 rounded border border-edge bg-panel2 px-3 py-1.5 text-sm"
              >
                <AuditionButton
                  samplePath={`/global-speakers/${s.id}/sample`}
                  title={`Play a sample of ${s.name}`}
                />
                <Link to={`/speakers?speaker=${s.id}`} className="font-medium text-zinc-200 hover:text-violet-300">
                  {s.name}
                </Link>
                <span className="text-[11px] text-zinc-500">
                  {similarity(s.distance)} similar · {s.sample_seconds.toFixed(0)}s evidence
                </span>
                <button
                  className="btn ml-auto text-xs"
                  disabled={merge.isPending}
                  onClick={() => setMergeCandidate({ id: s.id, name: s.name })}
                >
                  Same person — merge
                </button>
              </div>
            ))}
          </div>
        )}
        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-edge/60 pt-3 text-sm">
          <span className="text-zinc-500">Merge manually:</span>
          <select className="input w-56" value={mergeTarget} onChange={(e) => setMergeTarget(e.target.value)}>
            <option value="">choose a duplicate…</option>
            {others.map((o) => (
              <option key={o.id} value={o.id}>
                {o.name} ({o.sample_seconds.toFixed(0)}s)
              </option>
            ))}
          </select>
          <span className="text-zinc-500">into “{speaker.name}”</span>
          <button
            className="btn"
            disabled={!mergeTarget || merge.isPending}
            onClick={() => {
              const other = others.find((o) => o.id === mergeTarget)
              if (other) setMergeCandidate({ id: other.id, name: other.name })
            }}
          >
            {merge.isPending ? 'Merging…' : 'Merge'}
          </button>
        </div>
      </div>

      {/* appearances grouped by project */}
      <div className="rounded-md border border-edge bg-panel p-4">
        <div className="mb-2 text-xs font-semibold tracking-wide text-zinc-400 uppercase">Appearances</div>
        {appearances.isLoading && <Loading />}
        {(appearances.data ?? []).length === 0 && !appearances.isLoading && (
          <Empty>No current-revision segments reference this speaker.</Empty>
        )}
        <div className="space-y-3">
          {byProject.map(([projectId, group]) => (
            <div key={projectId}>
              <div className="mb-1 flex items-center gap-2 text-xs">
                <Link to={`/projects/${projectId}`} className="font-medium text-zinc-300 hover:text-violet-300">
                  {group.name}
                </Link>
                <span className="text-zinc-600">
                  {msToClock(group.rows.reduce((acc, r) => acc + r.speech_ms, 0))} ·{' '}
                  {group.rows.length} file{group.rows.length === 1 ? '' : 's'}
                </span>
              </div>
              <div className="space-y-1.5">
                {group.rows.map((a) => (
                  <div
                    key={`${a.media_file_id}-${a.speaker_id}`}
                    className="flex flex-wrap items-center gap-2 rounded border border-edge bg-panel2 px-3 py-1.5 text-sm"
                  >
                    <AuditionButton
                      samplePath={`/speakers/${a.speaker_id}/sample?media_file_id=${a.media_file_id}`}
                      title={`Play ${speaker.name} in ${a.media_name}`}
                    />
                    <span className="truncate font-medium text-zinc-200">{a.media_name}</span>
                    <span className="text-[11px] text-zinc-500">
                      as <span className="text-zinc-300">{a.speaker_label}</span> · {a.segments} segments ·{' '}
                      {msToClock(a.speech_ms)}
                    </span>
                    <span className="ml-auto flex items-center gap-1.5">
                      <Link to={`/media/${a.media_file_id}`} className="btn text-xs" title="Open in the editor">
                        Edit
                      </Link>
                      <button
                        className="btn text-xs"
                        title="Not the same person? Detach this file's speaker into a new global speaker."
                        disabled={split.isPending}
                        onClick={() => setSplitCandidate(a)}
                      >
                        Split out
                      </button>
                    </span>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>

      <ConfirmDialog
        open={!!mergeCandidate}
        title="Merge duplicate speakers?"
        description={mergeCandidate ? <><span className="font-medium text-zinc-300">{mergeCandidate.name}</span> will be absorbed into <span className="font-medium text-zinc-300">{speaker.name}</span>. All linked files and embeddings will be reassigned. This cannot be undone.</> : undefined}
        confirmLabel="Merge speakers"
        tone="danger"
        busy={merge.isPending}
        onCancel={() => setMergeCandidate(null)}
        onConfirm={() => {
          if (!mergeCandidate) return
          merge.mutate(mergeCandidate.id, { onSuccess: () => setMergeCandidate(null) })
        }}
      />
      <ConfirmDialog
        open={!!splitCandidate}
        title="Split this appearance out?"
        description={splitCandidate ? <>The speaker <span className="font-medium text-zinc-300">{splitCandidate.speaker_label}</span> in <span className="font-medium text-zinc-300">{splitCandidate.media_name}</span> becomes a new, separate global identity.</> : undefined}
        confirmLabel="Split out"
        tone="danger"
        busy={split.isPending}
        onCancel={() => setSplitCandidate(null)}
        onConfirm={() => {
          if (!splitCandidate) return
          split.mutate(splitCandidate.speaker_id, { onSuccess: () => setSplitCandidate(null) })
        }}
      />
    </div>
  )
}

/** The person → profile → renders chain, right on the identity page. */
function VoiceCard({
  speaker,
  showPromote,
  setShowPromote,
}: {
  speaker: GlobalSpeakerOut
  showPromote: boolean
  setShowPromote(v: boolean): void
}) {
  const qc = useQueryClient()
  const profile = speaker.voice_profiles[0] ?? null

  const renders = useQuery({
    queryKey: ['profile-renders', profile?.id],
    queryFn: () => api.get<RenderWithContextOut[]>(`/voice-profiles/${profile!.id}/renders`),
    enabled: !!profile,
  })

  const train = useMutation({
    mutationFn: () => api.post<JobOut>(`/voice-profiles/${profile!.id}/train`, { params: {} }),
    onSuccess: () => {
      showToast('info', `RVC training queued for ${profile?.name} (~30–60 min)`)
      void qc.invalidateQueries({ queryKey: ['jobs'] })
      void qc.invalidateQueries({ queryKey: ['global-speakers'] })
    },
  })

  return (
    <div className="rounded-md border border-edge bg-panel p-4">
      <div className="mb-2 text-xs font-semibold tracking-wide text-zinc-400 uppercase">Voice profile</div>
      {profile ? (
        <>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="font-medium text-zinc-200">{profile.name}</span>
            <StatusChip status={profile.status} />
            {['rvc-native', 'rvc-applio'].includes(profile.engine_id ?? '') ? (
              <span className="rounded-sm border border-violet-400/30 bg-violet-400/10 px-1.5 py-0.5 text-[10px] font-semibold text-violet-300 uppercase">
                RVC
              </span>
            ) : (
              <span className="rounded-sm border border-edge bg-ink px-1.5 py-0.5 text-[10px] font-semibold text-zinc-500 uppercase">
                Reference
              </span>
            )}
            <span className="ml-auto flex gap-1.5">
              {!['rvc-native', 'rvc-applio'].includes(profile.engine_id ?? '') && profile.status === 'ready' ? (
                <button
                  className="btn text-xs"
                  disabled={train.isPending}
                  title="Train a quality RVC model from this speaker's curated audio (GPU job)"
                  onClick={() => train.mutate()}
                >
                  {train.isPending ? 'Queuing…' : 'Train RVC model'}
                </button>
              ) : null}
              {['rvc-native', 'rvc-applio'].includes(profile.engine_id ?? '') && profile.status === 'ready' ? (
                <Link to={`/voice-lab?profile=${profile.id}`} className="btn text-xs">
                  Use in Voice Lab
                </Link>
              ) : null}
              <Link to="/voices" className="btn text-xs">
                Voice library
              </Link>
            </span>
          </div>
          {train.isError ? <div className="mt-2"><ErrorNote error={train.error} /></div> : null}
          {(renders.data ?? []).length > 0 ? (
            <div className="mt-3 border-t border-edge/60 pt-2">
              <div className="mb-1 text-[11px] text-zinc-500">Renders using this voice</div>
              <div className="space-y-1">
                {(renders.data ?? []).slice(0, 5).map((r) => (
                  <div key={r.id} className="flex items-center gap-2 text-xs">
                    <StatusChip status={r.status} />
                    <Link
                      to={`/media/${r.media_file_id}?tab=voice`}
                      className="truncate text-zinc-300 hover:text-violet-300"
                    >
                      {r.media_name ?? r.media_file_id}
                    </Link>
                    <span className="text-zinc-600">{r.project_name}</span>
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </>
      ) : (
        <div className="flex flex-wrap items-center gap-3">
          <p className="text-xs text-zinc-500">
            No voice profile yet. Enrollment turns this speaker's best segments into a reusable,
            consent-gated voice.
          </p>
          <button className="btn btn-accent ml-auto" onClick={() => setShowPromote(!showPromote)}>
            Promote to voice profile
          </button>
        </div>
      )}
      {showPromote && !profile ? (
        <div className="mt-3">
          <PromoteForm speaker={speaker} onDone={() => setShowPromote(false)} />
        </div>
      ) : null}
    </div>
  )
}

function PromoteForm({ speaker, onDone }: { speaker: GlobalSpeakerOut; onDone(): void }) {
  const qc = useQueryClient()
  const [name, setName] = useState(`${speaker.name} voice`)
  const [consentType, setConsentType] = useState<ConsentType>('written_consent')
  const [reference, setReference] = useState('')
  const [attestedBy, setAttestedBy] = useState('')
  const [trainRvc, setTrainRvc] = useState(false)

  const promote = useMutation({
    mutationFn: async () => {
      const profile = await api.post<VoiceProfileOut>('/voice-profiles/from-speaker', {
        global_speaker_id: speaker.id,
        name,
        description: `Enrolled from global speaker "${speaker.name}"`,
        consent: { type: consentType, reference, attested_by: attestedBy },
      })
      if (trainRvc) {
        await api.post(`/voice-profiles/${profile.id}/train`, {
          global_speaker_id: speaker.id,
          params: {},
        })
      }
      return profile
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['voice-profiles'] })
      qc.invalidateQueries({ queryKey: ['global-speakers'] })
      qc.invalidateQueries({ queryKey: ['jobs'] })
      showToast('ok', trainRvc
        ? 'Voice profile created — RVC training queued (~30–60 min)'
        : 'Voice profile created')
      onDone()
    },
  })

  return (
    <div className="rounded-md border border-violet-400/30 bg-violet-400/5 p-4">
      <div className="mb-1 text-sm font-semibold text-zinc-200">Promote to voice profile</div>
      <p className="mb-3 text-xs text-zinc-500">
        The speaker's best segments become the enrollment reference. A consent record is
        required — profiles without one cannot render.
      </p>
      <div className="flex flex-wrap items-end gap-2 text-sm">
        <label className="block">
          <span className="text-xs text-zinc-500">Profile name</span>
          <input className="input mt-0.5 w-52" value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="block">
          <span className="text-xs text-zinc-500">Consent type</span>
          <select
            className="input mt-0.5 w-44"
            value={consentType}
            onChange={(e) => setConsentType(e.target.value as ConsentType)}
          >
            <option value="self">self (my own voice)</option>
            <option value="written_consent">written consent</option>
            <option value="owned_content">owned content</option>
          </select>
        </label>
        <label className="block flex-1">
          <span className="text-xs text-zinc-500">Consent reference (doc / agreement)</span>
          <input
            className="input mt-0.5 w-full"
            placeholder="e.g. release form 2026-07-14"
            value={reference}
            onChange={(e) => setReference(e.target.value)}
          />
        </label>
        <label className="block">
          <span className="text-xs text-zinc-500">Attested by</span>
          <input className="input mt-0.5 w-36" value={attestedBy} onChange={(e) => setAttestedBy(e.target.value)} />
        </label>
      </div>
      <label className="mt-3 flex items-start gap-2 rounded-md border border-edge bg-ink/40 px-3 py-2.5 text-xs text-zinc-400">
        <input type="checkbox" className="mt-0.5" checked={trainRvc} onChange={(e) => setTrainRvc(e.target.checked)} />
        <span>
          <span className="block text-zinc-300">Also train an RVC quality model</span>
          <span className="block text-[11px] text-zinc-600">
            GPU job, ~30–60 min at default epochs; renders, Voice Lab and Realtime for this profile
            then use RVC automatically. You can also train later from the Voice library.
          </span>
        </span>
      </label>
      <div className="mt-3 flex gap-2">
        <button
          className="btn btn-accent"
          disabled={!name.trim() || !reference.trim() || !attestedBy.trim() || promote.isPending}
          onClick={() => promote.mutate()}
        >
          {promote.isPending ? 'Enrolling…' : trainRvc ? 'Create profile + train RVC' : 'Create profile'}
        </button>
        <button className="btn" onClick={onDone}>
          Cancel
        </button>
      </div>
      {promote.error != null && <ErrorNote error={promote.error} />}
    </div>
  )
}
