import { useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { API_BASE, api } from '../lib/api'
import type {
  MediaOut,
  RenderBatchOut,
  RenderBatchPreflightOut,
  SpeakerOut,
  VoiceProfileOut,
} from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { formatDate } from '../lib/format'
import { ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { AdvancedSection, AdvancedSummaryChip } from '../components/AdvancedSection'
import { HelpTip } from '../components/HelpTip'
import { ConfirmDialog } from '../components/Dialog'
import { StatusChip } from '../components/StatusChip'
import { showToast } from '../lib/toast'

export function BatchRendersPage() {
  const { projectId, project, isLoading: projectLoading } = useProjectScope()
  const queryClient = useQueryClient()
  const [name, setName] = useState('Voice conversion batch')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [profileBySpeaker, setProfileBySpeaker] = useState<Record<string, string>>({})
  const [pitch, setPitch] = useState(0)
  const [indexRate, setIndexRate] = useState(0.5)
  const [protect, setProtect] = useState(0.5)
  const [overlapPolicy, setOverlapPolicy] = useState<'skip' | 'convert_anyway'>('skip')
  const [preflightSignature, setPreflightSignature] = useState('')
  const [cancelTarget, setCancelTarget] = useState<RenderBatchOut | null>(null)

  const media = useQuery({
    queryKey: ['project-media', projectId],
    queryFn: () => api.get<MediaOut[]>(`/projects/${projectId}/media`),
    enabled: Boolean(projectId),
  })
  const speakers = useQuery({
    queryKey: ['speakers', projectId],
    queryFn: () => api.get<SpeakerOut[]>(`/projects/${projectId}/speakers`),
    enabled: Boolean(projectId),
  })
  const profiles = useQuery({
    queryKey: ['voice-profiles'],
    queryFn: () => api.get<VoiceProfileOut[]>('/voice-profiles'),
  })
  const batches = useQuery({
    queryKey: ['render-batches', projectId],
    queryFn: () => api.get<RenderBatchOut[]>(
      `/render-batches?project_id=${encodeURIComponent(projectId ?? '')}`,
    ),
    enabled: Boolean(projectId),
    refetchInterval: (query) => (
      query.state.data?.some((batch) => ['pending', 'running'].includes(batch.aggregate.status))
        ? 2_000
        : 15_000
    ),
  })

  const mediaById = useMemo(
    () => new Map((media.data ?? []).map((item) => [item.id, item])),
    [media.data],
  )
  const eligibleSpeakers = useMemo(
    () => (speakers.data ?? [])
      .filter((speaker) => {
        const item = speaker.media_file_id ? mediaById.get(speaker.media_file_id) : null
        return Boolean(
          item?.has_diarization
          && ['audio', 'video', 'compound'].includes(item.kind),
        )
      })
      .sort((a, b) => (
        (a.media_name ?? '').localeCompare(b.media_name ?? '')
        || a.label.localeCompare(b.label)
      )),
    [mediaById, speakers.data],
  )
  const readyProfiles = useMemo(
    () => (profiles.data ?? []).filter(
      (profile) => profile.status === 'ready' && Boolean(profile.engine_id),
    ),
    [profiles.data],
  )
  const defaultProfileId = readyProfiles[0]?.id ?? ''
  const invalidatePreflight = () => setPreflightSignature('')
  const requestBody = () => ({
    project_id: projectId,
    name: name.trim(),
    items: eligibleSpeakers
      .filter((speaker) => selected.has(speaker.id))
      .map((speaker) => ({
        media_file_id: speaker.media_file_id,
        target_speaker_id: speaker.id,
        voice_profile_id: profileBySpeaker[speaker.id] || defaultProfileId,
      })),
    params: {
      pitch_shift_semitones: pitch,
      index_rate: indexRate,
      volume_envelope: 1,
      protect,
      merge_gap_ms: 250,
      pad_ms: 200,
      min_span_ms: 300,
      crossfade_ms: 40,
      overlap_policy: overlapPolicy,
      engine: null,
    },
  })
  const signature = JSON.stringify(requestBody())

  const preflight = useMutation({
    mutationFn: () => api.post<RenderBatchPreflightOut>(
      '/render-batches/preflight',
      requestBody(),
    ),
    onSuccess: (result) => {
      if (result.ready) setPreflightSignature(signature)
    },
  })
  const create = useMutation({
    mutationFn: (expectedInputHash: string | null) => api.post<RenderBatchOut>('/render-batches', {
      ...requestBody(),
      expected_input_hash: expectedInputHash,
    }),
    onSuccess: (batch) => {
      showToast('info', `${batch.items.length} renders queued`)
      setPreflightSignature('')
      setSelected(new Set())
      void queryClient.invalidateQueries({ queryKey: ['render-batches', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
  })
  const cancel = useMutation({
    mutationFn: (batchId: string) => api.post<RenderBatchOut>(
      `/render-batches/${batchId}/cancel`,
    ),
    onSuccess: () => {
      showToast('ok', 'Active batch jobs canceled')
      void queryClient.invalidateQueries({ queryKey: ['render-batches', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
  })

  if (
    projectLoading
    || media.isLoading
    || speakers.isLoading
    || profiles.isLoading
  ) return <Loading />
  if (!projectId) return <ErrorNote error={new Error('Select a project')} />
  if (media.isError) return <ErrorNote error={media.error} />
  if (speakers.isError) return <ErrorNote error={speakers.error} />
  if (profiles.isError) return <ErrorNote error={profiles.error} />

  const complete = Boolean(
    name.trim()
    && selected.size
    && selected.size <= 100
    && defaultProfileId
    && eligibleSpeakers
      .filter((speaker) => selected.has(speaker.id))
      .every((speaker) => profileBySpeaker[speaker.id] || defaultProfileId),
  )
  const tuningChips: ReactNode[] = []
  if (pitch !== 0) {
    tuningChips.push(
      <AdvancedSummaryChip key="pitch">pitch {pitch > 0 ? '+' : ''}{pitch} st</AdvancedSummaryChip>,
    )
  }
  if (indexRate !== 0.5) {
    tuningChips.push(
      <AdvancedSummaryChip key="similarity">similarity {Math.round(indexRate * 100)}%</AdvancedSummaryChip>,
    )
  }
  if (protect !== 0.5) {
    tuningChips.push(
      <AdvancedSummaryChip key="clarity">clarity {Math.round(protect * 100)}%</AdvancedSummaryChip>,
    )
  }
  if (overlapPolicy !== 'skip') {
    tuningChips.push(<AdvancedSummaryChip key="overlap">convert overlaps</AdvancedSummaryChip>)
  }
  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="Batch voice rendering"
        sub={`Queue up to 100 speaker conversions across ${project?.name ?? 'this project'}, then monitor them as one exact-input batch.`}
      />

      <section className="card mb-8 p-4">
        <label className="block">
          <span className="label">Batch name</span>
          <input
            className="input"
            maxLength={200}
            value={name}
            onChange={(event) => {
              setName(event.target.value)
              invalidatePreflight()
            }}
          />
        </label>
        <div className="mt-3">
          <AdvancedSection
            id="batch.tuning"
            label="Conversion tuning"
            summary={tuningChips.length > 0 ? tuningChips : undefined}
          >
            <div className="grid gap-3 sm:grid-cols-2">
              <label>
                <span className="label">Pitch · {pitch > 0 ? '+' : ''}{pitch} semitones</span>
                <input
                  className="mt-2 w-full accent-violet-400"
                  type="range"
                  min="-24"
                  max="24"
                  value={pitch}
                  onChange={(event) => {
                    setPitch(Number(event.target.value))
                    invalidatePreflight()
                  }}
                />
              </label>
              <label>
                <span className="label">Overlap handling</span>
                <select
                  className="input"
                  value={overlapPolicy}
                  onChange={(event) => {
                    setOverlapPolicy(event.target.value as typeof overlapPolicy)
                    invalidatePreflight()
                  }}
                >
                  <option value="skip">Skip overlaps · safest</option>
                  <option value="convert_anyway">Convert overlaps · review required</option>
                </select>
              </label>
              <label>
                <span className="label flex items-center gap-1.5">
                  Voice similarity · {Math.round(indexRate * 100)}%
                  <HelpTip>
                    Higher follows the target voice more closely; lower keeps more
                    of the original delivery. Sent as index_rate.
                  </HelpTip>
                </span>
                <input
                  className="mt-2 w-full accent-violet-400"
                  type="range"
                  min="0"
                  max="1"
                  step="0.05"
                  value={indexRate}
                  onChange={(event) => {
                    setIndexRate(Number(event.target.value))
                    invalidatePreflight()
                  }}
                />
              </label>
              <label>
                <span className="label flex items-center gap-1.5">
                  Consonant clarity · {Math.round(protect * 100)}%
                  <HelpTip>
                    Protects consonants and breaths from conversion artifacts.
                    Sent as protect.
                  </HelpTip>
                </span>
                <input
                  className="mt-2 w-full accent-violet-400"
                  type="range"
                  min="0"
                  max="1"
                  step="0.05"
                  value={protect}
                  onChange={(event) => {
                    setProtect(Number(event.target.value))
                    invalidatePreflight()
                  }}
                />
              </label>
            </div>
          </AdvancedSection>
        </div>

        <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-edge pt-4">
          <div>
            <div className="text-xs font-semibold text-zinc-300">
              Targets · {selected.size}/100 selected
            </div>
            <div className="mt-1 text-[10px] text-zinc-600">
              Each target gets its own immutable render, queue job, output, and retry history.
            </div>
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              className="btn"
              onClick={() => {
                setSelected(new Set(eligibleSpeakers.slice(0, 100).map((row) => row.id)))
                invalidatePreflight()
              }}
            >
              Select first 100
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => {
                setSelected(new Set())
                invalidatePreflight()
              }}
            >
              Clear
            </button>
          </div>
        </div>

        <div className="mt-3 max-h-[30rem] overflow-y-auto rounded-md border border-edge">
          {eligibleSpeakers.length === 0 ? (
            <div className="p-6 text-center text-sm text-zinc-500">
              No reviewed diarized speakers are ready. Run diarization from the Library first.
            </div>
          ) : eligibleSpeakers.map((speaker) => {
            const checked = selected.has(speaker.id)
            return (
              <div
                key={speaker.id}
                className="grid items-center gap-3 border-b border-edge/70 px-3 py-3 last:border-b-0 md:grid-cols-[2rem_1fr_1fr]"
              >
                <input
                  type="checkbox"
                  className="size-4 accent-violet-400"
                  checked={checked}
                  disabled={!checked && selected.size >= 100}
                  aria-label={`Select ${speaker.media_name} ${speaker.label}`}
                  onChange={(event) => {
                    const next = new Set(selected)
                    if (event.target.checked) next.add(speaker.id)
                    else next.delete(speaker.id)
                    setSelected(next)
                    invalidatePreflight()
                  }}
                />
                <div className="min-w-0">
                  <div className="truncate text-xs font-medium text-zinc-300">
                    {speaker.media_name ?? speaker.media_file_id}
                  </div>
                  <div className="mt-1 text-[10px] text-zinc-600">
                    {speaker.label} · {speaker.global_speaker_id ? 'linked identity speaker' : 'local speaker'}
                  </div>
                </div>
                <select
                  className="input"
                  value={profileBySpeaker[speaker.id] || defaultProfileId}
                  disabled={!checked}
                  onChange={(event) => {
                    setProfileBySpeaker({
                      ...profileBySpeaker,
                      [speaker.id]: event.target.value,
                    })
                    invalidatePreflight()
                  }}
                >
                  <option value="">Select ready target voice…</option>
                  {readyProfiles.map((profile) => (
                    <option key={profile.id} value={profile.id}>{profile.name}</option>
                  ))}
                </select>
              </div>
            )
          })}
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-3">
          <button
            type="button"
            className="btn btn-accent"
            disabled={!complete || preflight.isPending || create.isPending}
            onClick={() => {
              preflight.mutate(undefined, {
                onSuccess: (result) => {
                  if (result.ready) create.mutate(result.input_hash)
                },
              })
            }}
          >
            {preflight.isPending
              ? 'Checking…'
              : create.isPending
                ? 'Queuing…'
                : `Check & queue ${selected.size} renders`}
          </button>
          <span className="text-[10px] text-zinc-600">
            Inputs are checked exactly as configured right before queuing.
          </span>
        </div>
        {preflight.data && (!preflight.data.ready || preflightSignature === signature) ? (
          <div
            className={`mt-3 rounded-md border p-3 text-xs ${
              preflight.data.ready
                ? 'border-emerald-400/20 bg-emerald-400/5 text-emerald-200'
                : 'border-red-400/20 bg-red-400/5 text-red-200'
            }`}
            title={preflight.data.input_hash ? `Exact-input hash: ${preflight.data.input_hash}` : undefined}
          >
            {preflight.data.ready ? (
              <>
                Ready · {preflight.data.item_count} targets
                {preflight.data.warnings.map((warning) => (
                  <div key={warning} className="mt-1 text-amber-300">{warning}</div>
                ))}
              </>
            ) : preflight.data.blockers.map((blocker) => (
              <div key={blocker}>• {blocker}</div>
            ))}
          </div>
        ) : null}
        {preflight.isError ? <div className="mt-3"><ErrorNote error={preflight.error} /></div> : null}
        {create.isError ? <div className="mt-3"><ErrorNote error={create.error} /></div> : null}
      </section>

      <section>
        <SectionTitle>Batch history</SectionTitle>
        {batches.isLoading ? <Loading /> : batches.isError ? (
          <ErrorNote error={batches.error} />
        ) : (batches.data ?? []).length === 0 ? (
          <div className="card p-7 text-center text-sm text-zinc-500">
            No render batches in this project.
          </div>
        ) : (
          <div className="space-y-4">
            {(batches.data ?? []).map((batch) => (
              <BatchCard
                key={batch.id}
                batch={batch}
                canceling={cancel.isPending}
                onCancel={() => setCancelTarget(batch)}
              />
            ))}
          </div>
        )}
        {cancel.isError ? <div className="mt-3"><ErrorNote error={cancel.error} /></div> : null}
      </section>

      <ConfirmDialog
        busy={cancel.isPending}
        confirmLabel="Cancel active renders"
        description={
          cancelTarget
            ? `Queued and running renders in ${cancelTarget.name} will be canceled. Completed outputs are kept.`
            : undefined
        }
        open={cancelTarget !== null}
        title="Cancel active renders?"
        tone="danger"
        onCancel={() => setCancelTarget(null)}
        onConfirm={() => {
          if (cancelTarget) cancel.mutate(cancelTarget.id, { onSuccess: () => setCancelTarget(null) })
        }}
      />
    </div>
  )
}

function BatchCard({
  batch,
  canceling,
  onCancel,
}: {
  batch: RenderBatchOut
  canceling: boolean
  onCancel(): void
}) {
  const active = batch.aggregate.pending + batch.aggregate.running > 0
  return (
    <article className="card overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-edge px-4 py-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-zinc-200">{batch.name}</h3>
            <StatusChip status={batch.aggregate.status} />
          </div>
          <div
            className="mt-1 text-[10px] text-zinc-600"
            title={`Exact-input hash: ${batch.input_hash}`}
          >
            {batch.aggregate.total} targets · {batch.created_by} · {formatDate(batch.created_at)}
          </div>
        </div>
        <div className="flex gap-2">
          <a
            className="btn text-xs"
            href={`${API_BASE}/render-batches/${batch.id}/manifest`}
            target="_blank"
            rel="noreferrer"
          >
            Manifest
          </a>
          {active ? (
            <button
              type="button"
              className="btn text-xs"
              disabled={canceling}
              onClick={onCancel}
            >
              Cancel active
            </button>
          ) : null}
        </div>
        <div className="h-1.5 w-full overflow-hidden rounded bg-ink">
          <div
            className="h-full bg-violet-400 transition-all"
            style={{ width: `${Math.round(batch.aggregate.progress * 100)}%` }}
          />
        </div>
        <div className="w-full text-[10px] text-zinc-500">
          {batch.aggregate.succeeded} complete · {batch.aggregate.running} running ·{' '}
          {batch.aggregate.pending} queued · {batch.aggregate.failed} failed ·{' '}
          {batch.aggregate.canceled} canceled
        </div>
      </div>
      <div className="divide-y divide-edge/70">
        {batch.items.map((item) => (
          <div
            key={item.id}
            className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
          >
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-300">
                <Link className="hover:text-violet-300" to={`/media/${item.media_file_id}`}>
                  {item.media_name}
                </Link>
                <span className="text-zinc-600">· {item.speaker_label}</span>
                <span className="text-violet-300">→ {item.voice_profile_name}</span>
                <StatusChip status={item.status} />
              </div>
              <div className="mt-1 text-[10px] text-zinc-600">
                {item.progress_message || `item ${item.position + 1}`}
                {item.error ? <span className="text-red-300"> · {item.error}</span> : null}
              </div>
              {item.output_asset_id ? (
                <div className="mt-1 text-[10px] text-amber-200">
                  Synthetic audio · in-band marked · disclosure required
                </div>
              ) : null}
            </div>
            {item.output_asset_id ? (
              <a
                className="btn text-xs"
                href={`${API_BASE}/assets/${item.output_asset_id}/download`}
                download
              >
                Download output
              </a>
            ) : null}
          </div>
        ))}
      </div>
    </article>
  )
}
