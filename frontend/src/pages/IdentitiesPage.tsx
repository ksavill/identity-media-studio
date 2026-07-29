import { useEffect, useMemo, useRef, useState } from 'react'
import type { RefObject } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { API_BASE, api } from '../lib/api'
import { currentLocale } from '../lib/locale'
import type {
  AssetOut,
  FaceMatchMonitoringOut,
  GlobalSpeakerOut,
  IdentityActivityOut,
  IdentityCandidateOut,
  IdentityExternalIdOut,
  IdentityMergeOut,
  IdentityObservationOut,
  IdentityObservationPage,
  IdentityOperationOut,
  IdentityOut,
  IdentityPage,
  IdentityPinOut,
  IdentityReferenceOut,
  IdentityReportOut,
  IdentityScope,
  IdentitySplitOut,
  JobOut,
  ObservationModality,
  ProjectOut,
  VoiceProfileOut,
} from '../lib/api'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { ConfirmDialog, TextPromptDialog } from '../components/Dialog'
import { showToast } from '../lib/toast'

type ViewMode = 'registry' | 'review'
type StatusFilter = 'active' | 'archived' | 'merged' | 'all'

const MODALITY_LABELS: Record<ObservationModality, string> = {
  audio_speaker: 'Audio speaker',
  photo_face: 'Photo face',
  video_face_track: 'Video face track',
  voice_reference: 'Voice reference',
  manual: 'Manual evidence',
}

const QUALITY_TONE: Record<IdentityOut['quality']['grade'], string> = {
  insufficient: 'border-zinc-500/30 bg-zinc-500/10 text-zinc-400',
  limited: 'border-amber-400/30 bg-amber-400/10 text-amber-300',
  good: 'border-sky-400/30 bg-sky-400/10 text-sky-300',
  strong: 'border-emerald-400/30 bg-emerald-400/10 text-emerald-300',
}

function modalityLabel(value: ObservationModality): string {
  return MODALITY_LABELS[value]
}

function formatDate(value: string | null): string {
  if (!value) return 'Never'
  return new Intl.DateTimeFormat(currentLocale(), { dateStyle: 'medium', timeStyle: 'short' }).format(
    new Date(value),
  )
}

function confidence(value: number | null): string {
  return value == null ? '—' : `${Math.round(value * 100)}%`
}

function formatRegion(region: Record<string, unknown>): string | null {
  const { x, y, width, height } = region
  if (
    typeof x !== 'number'
    || typeof y !== 'number'
    || typeof width !== 'number'
    || typeof height !== 'number'
    || ![x, y, width, height].every(Number.isFinite)
  ) {
    return null
  }
  const pct = (fraction: number) => `${Math.round(fraction * 100)}%`
  return `region: ${pct(x)} × ${pct(y)} · ${pct(width)} × ${pct(height)} area`
}

function invalidateIdentityQueries(qc: ReturnType<typeof useQueryClient>) {
  void qc.invalidateQueries({ queryKey: ['identities'] })
  void qc.invalidateQueries({ queryKey: ['identity-observations'] })
  void qc.invalidateQueries({ queryKey: ['identity-references'] })
  void qc.invalidateQueries({ queryKey: ['identity-operations'] })
  void qc.invalidateQueries({ queryKey: ['identity-duplicates'] })
  void qc.invalidateQueries({ queryKey: ['identity-activity'] })
  void qc.invalidateQueries({ queryKey: ['face-name-suggestions'] })
}

export function IdentitiesPage() {
  const qc = useQueryClient()
  const [params, setParams] = useSearchParams()
  const [view, setView] = useState<ViewMode>(
    params.get('view') === 'review' ? 'review' : 'registry',
  )
  const [selectedId, setSelectedId] = useState<string | null>(params.get('identity'))
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState<StatusFilter>('active')
  const [showCreate, setShowCreate] = useState(false)

  const identities = useQuery({
    queryKey: ['identities', 'registry'],
    queryFn: () => api.get<IdentityPage>('/identities?limit=200'),
  })
  const unassigned = useQuery({
    queryKey: ['identity-observations', 'unassigned-count'],
    queryFn: () =>
      api.get<IdentityObservationPage>('/identity-observations?unassigned=true&limit=200'),
  })
  const pins = useQuery({
    queryKey: ['identity-pins'],
    queryFn: () => api.get<IdentityPinOut[]>('/identity-pins'),
  })
  const pinnedIds = useMemo(
    () => new Set((pins.data ?? []).map((pin) => pin.identity_id)),
    [pins.data],
  )
  const togglePin = useMutation({
    mutationFn: async ({ identityId, pinned }: { identityId: string; pinned: boolean }) => {
      if (pinned) await api.del<void>(`/identities/${identityId}/pin`)
      else await api.put<IdentityPinOut>(`/identities/${identityId}/pin`, {})
    },
    onSuccess: (_result, variables) => {
      showToast('ok', variables.pinned ? 'Identity unpinned' : 'Identity pinned')
      void qc.invalidateQueries({ queryKey: ['identity-pins'] })
      void qc.invalidateQueries({ queryKey: ['identity-activity', variables.identityId] })
    },
  })

  const filtered = useMemo(() => {
    const query = search.trim().toLowerCase()
    return (identities.data?.items ?? [])
      .filter((identity) => status === 'all' || identity.status === status)
      .filter(
        (identity) =>
          !query ||
          identity.display_name.toLowerCase().includes(query) ||
          identity.description.toLowerCase().includes(query) ||
          identity.tags.some((tag) => tag.toLowerCase().includes(query)) ||
          identity.aliases.some((alias) => alias.value.toLowerCase().includes(query)),
      )
      .sort((a, b) => (
        Number(pinnedIds.has(b.id)) - Number(pinnedIds.has(a.id))
        || a.display_name.localeCompare(b.display_name)
      ))
  }, [identities.data, pinnedIds, search, status])

  const all = identities.data?.items ?? []
  const selected = all.find((identity) => identity.id === selectedId) ?? filtered[0] ?? null

  useEffect(() => {
    if (view !== 'registry' || !selected || selected.id === selectedId) return
    setSelectedId(selected.id)
    setParams({ identity: selected.id }, { replace: true })
  }, [selected, selectedId, setParams, view])

  const changeView = (next: ViewMode) => {
    setView(next)
    setParams(next === 'review' ? { view: 'review' } : selected ? { identity: selected.id } : {})
  }

  if (identities.isLoading) return <Loading />
  if (identities.error) return <ErrorNote error={identities.error} />

  return (
    <div>
      <PageHeader
        title="Identity registry"
        sub={
          <>
            Cross-media person records — faces, voices, appearances and review evidence. To name audio speakers
            and create voices, start in the <Link className="text-violet-300 hover:underline" to="/speakers">Speaker registry</Link>.
          </>
        }
        actions={
          <>
            <button
              type="button"
              className={`btn ${view === 'registry' ? 'btn-accent' : ''}`}
              onClick={() => changeView('registry')}
            >
              Registry
            </button>
            <button
              type="button"
              className={`btn ${view === 'review' ? 'btn-accent' : ''}`}
              onClick={() => changeView('review')}
            >
              Review queue
              {(unassigned.data?.items.length ?? 0) > 0 ? (
                <span className="ml-1.5 rounded-full bg-amber-400/20 px-1.5 text-[10px] text-amber-200">
                  {unassigned.data?.items.length}
                </span>
              ) : null}
            </button>
            <button type="button" className="btn" onClick={() => setShowCreate((value) => !value)}>
              New identity
            </button>
          </>
        }
      />

      {showCreate ? (
        <CreateIdentity
          onCancel={() => setShowCreate(false)}
          onCreated={(identity) => {
            setShowCreate(false)
            setView('registry')
            setSelectedId(identity.id)
            setParams({ identity: identity.id })
            invalidateIdentityQueries(qc)
          }}
        />
      ) : null}

      {view === 'review' ? (
        <ReviewQueue identities={all.filter((identity) => identity.status === 'active')} />
      ) : (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-[20rem_minmax(0,1fr)]">
          <aside>
            <div className="mb-2 grid grid-cols-[1fr_7rem] gap-2">
              <input
                className="input min-w-0"
                placeholder="Search names, aliases, tags…"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
              <select
                className="input"
                aria-label="Identity status"
                value={status}
                onChange={(event) => setStatus(event.target.value as StatusFilter)}
              >
                <option value="active">Active</option>
                <option value="archived">Archived</option>
                <option value="merged">Merged</option>
                <option value="all">All</option>
              </select>
            </div>
            <div className="space-y-1">
              {filtered.map((identity) => (
                <button
                  key={identity.id}
                  type="button"
                  className={`block w-full rounded-md border px-3 py-2.5 text-left transition-colors ${
                    selected?.id === identity.id
                      ? 'border-violet-400/50 bg-violet-400/10'
                      : 'border-edge bg-panel hover:border-zinc-600'
                  }`}
                  onClick={() => {
                    setSelectedId(identity.id)
                    setParams({ identity: identity.id }, { replace: true })
                  }}
                >
                  <div className="flex items-center gap-2">
                    {pinnedIds.has(identity.id) ? (
                      <span aria-label="Pinned identity" className="text-amber-300">★</span>
                    ) : null}
                    <span className="min-w-0 flex-1 truncate text-sm font-medium text-zinc-200">
                      {identity.display_name}
                    </span>
                    <span
                      className={`rounded border px-1.5 py-0.5 text-[9px] font-semibold uppercase ${QUALITY_TONE[identity.quality.grade]}`}
                    >
                      {identity.quality.grade}
                    </span>
                  </div>
                  <div className="mt-1 flex flex-wrap gap-x-2 text-[11px] text-zinc-500">
                    <span>{identity.observation_count} observations</span>
                    <span>{identity.quality.modalities.length} modalities</span>
                    <span>{identity.quality.project_count} projects</span>
                  </div>
                </button>
              ))}
              {filtered.length === 0 ? <Empty>No identities match this filter.</Empty> : null}
            </div>
          </aside>
          {selected ? (
            <IdentityDetail
              key={selected.id}
              identity={selected}
              all={all}
              pinned={pinnedIds.has(selected.id)}
              pinPending={togglePin.isPending}
              onTogglePin={() => togglePin.mutate({
                identityId: selected.id,
                pinned: pinnedIds.has(selected.id),
              })}
            />
          ) : (
            <Empty>Create an identity or assign an observation from the review queue.</Empty>
          )}
        </div>
      )}
    </div>
  )
}

function CreateIdentity({
  onCancel,
  onCreated,
}: {
  onCancel(): void
  onCreated(identity: IdentityOut): void
}) {
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [scope, setScope] = useState<IdentityScope>('workspace')
  const create = useMutation({
    mutationFn: () =>
      api.post<IdentityOut>('/identities', {
        display_name: name.trim(),
        description: description.trim(),
        scope,
        tags: [],
        aliases: [],
        meta: {},
      }),
    onSuccess: (identity) => {
      showToast('ok', `Created ${identity.display_name}`)
      onCreated(identity)
    },
  })
  return (
    <form
      className="card mb-5 grid gap-3 p-4 md:grid-cols-[1fr_1.5fr_10rem_auto]"
      onSubmit={(event) => {
        event.preventDefault()
        if (name.trim()) create.mutate()
      }}
    >
      <div>
        <label className="label" htmlFor="new-identity-name">Display name</label>
        <input
          id="new-identity-name"
          className="input"
          value={name}
          onChange={(event) => setName(event.target.value)}
          autoFocus
        />
      </div>
      <div>
        <label className="label" htmlFor="new-identity-description">Description</label>
        <input
          id="new-identity-description"
          className="input"
          value={description}
          onChange={(event) => setDescription(event.target.value)}
        />
      </div>
      <div>
        <label className="label" htmlFor="new-identity-scope">Visibility</label>
        <select
          id="new-identity-scope"
          className="input"
          value={scope}
          onChange={(event) => setScope(event.target.value as IdentityScope)}
        >
          <option value="workspace">Workspace</option>
          <option value="project">Project</option>
          <option value="restricted">Restricted</option>
          <option value="private">Private</option>
        </select>
      </div>
      <div className="flex items-end gap-2">
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
        <button type="submit" className="btn btn-accent" disabled={!name.trim() || create.isPending}>
          {create.isPending ? 'Creating…' : 'Create'}
        </button>
      </div>
      {create.error ? <div className="md:col-span-4"><ErrorNote error={create.error} /></div> : null}
    </form>
  )
}

function IdentityDetail({
  identity,
  all,
  pinned,
  pinPending,
  onTogglePin,
}: {
  identity: IdentityOut
  all: IdentityOut[]
  pinned: boolean
  pinPending: boolean
  onTogglePin(): void
}) {
  const qc = useQueryClient()
  const [name, setName] = useState(identity.display_name)
  const [description, setDescription] = useState(identity.description)
  const [scope, setScope] = useState(identity.scope)
  const [tags, setTags] = useState(identity.tags.join(', '))
  const [alias, setAlias] = useState('')
  const [aliasKind, setAliasKind] = useState<'alias' | 'external_id'>('alias')
  const [externalSystem, setExternalSystem] = useState('crm')
  const [externalNamespace, setExternalNamespace] = useState('default')
  const [externalValue, setExternalValue] = useState('')
  const [externalUrl, setExternalUrl] = useState('')
  const [externalToRemove, setExternalToRemove] = useState<IdentityExternalIdOut | null>(null)
  const [mergeTarget, setMergeTarget] = useState('')
  const [splitIds, setSplitIds] = useState<Set<string>>(new Set())
  const [splitOpen, setSplitOpen] = useState(false)
  const [mergeOpen, setMergeOpen] = useState(false)
  const [appearanceProjectSelection, setAppearanceProjectSelection] = useState('')

  const observations = useQuery({
    queryKey: ['identity-observations', identity.id],
    queryFn: () =>
      api.get<IdentityObservationPage>(
        `/identity-observations?identity_id=${identity.id}&limit=500`,
      ),
  })
  const references = useQuery({
    queryKey: ['identity-references', identity.id],
    queryFn: () => api.get<IdentityReferenceOut[]>(`/identities/${identity.id}/references`),
  })
  const duplicates = useQuery({
    queryKey: ['identity-duplicates', identity.id],
    queryFn: () => api.get<IdentityCandidateOut[]>(`/identities/${identity.id}/duplicates`),
    enabled: identity.reference_count > 0,
  })
  const operations = useQuery({
    queryKey: ['identity-operations', identity.id],
    queryFn: () => api.get<IdentityOperationOut[]>(`/identities/${identity.id}/operations`),
  })
  const voices = useQuery({
    queryKey: ['voice-profiles'],
    queryFn: () => api.get<VoiceProfileOut[]>('/voice-profiles'),
  })
  // Identities created from the Speaker registry share their UUID with the global
  // speaker, so speaker-linked profiles (global_speaker_id) can be bridged in.
  const globalSpeakers = useQuery({
    queryKey: ['global-speakers'],
    queryFn: () => api.get<GlobalSpeakerOut[]>('/global-speakers'),
    staleTime: 60_000,
  })
  const activity = useQuery({
    queryKey: ['identity-activity', identity.id],
    queryFn: () =>
      api.get<IdentityActivityOut[]>(`/identities/${identity.id}/activity?limit=100`),
  })
  const projects = useQuery({
    queryKey: ['projects'],
    queryFn: () => api.get<ProjectOut[]>('/projects'),
  })
  const projectNamesById = new Map(
    (projects.data ?? []).map((project) => [project.id, project.name]),
  )
  const speakerNameById = new Map(
    (globalSpeakers.data ?? []).map((speaker) => [speaker.id, speaker.name]),
  )
  const voiceRows = [
    ...new Map(
      (voices.data ?? [])
        .filter(
          (profile) =>
            profile.identity_id === identity.id
            || (profile.global_speaker_id != null && profile.global_speaker_id === identity.id),
        )
        .map((profile) => [profile.id, profile] as const),
    ).values(),
  ].map((profile) => {
    const bridged = profile.identity_id !== identity.id
    const speakerName = bridged
      ? speakerNameById.get(profile.global_speaker_id ?? '')
      : undefined
    return {
      profile,
      bridgeLabel: bridged
        ? speakerName
          ? `via speaker ${speakerName}`
          : 'via the Speaker registry'
        : null,
    }
  })
  const observationRows = observations.data?.items ?? []
  const appearanceProjectIds = Array.from(
    new Set(
      observationRows
        .map((observation) => observation.project_id)
        .filter((projectId): projectId is string => !!projectId),
    ),
  ).sort()
  const appearanceProjectId =
    appearanceProjectSelection || appearanceProjectIds[0] || ''
  const hasVideoAppearances = observationRows.some(
    (observation) =>
      observation.project_id === appearanceProjectId
      && observation.modality === 'video_face_track'
      && observation.status === 'active'
      && observation.start_ms != null
      && observation.end_ms != null,
  )
  const appearanceReels = useQuery({
    queryKey: ['identity-appearance-reels', identity.id, appearanceProjectId],
    queryFn: () => api.get<AssetOut[]>(
      `/identities/${identity.id}/appearance-reels?project_id=${appearanceProjectId}`,
    ),
    enabled: !!appearanceProjectId,
    refetchInterval: 5000,
  })

  const refresh = () => invalidateIdentityQueries(qc)
  const exportReport = useMutation({
    mutationFn: () => api.get<IdentityReportOut>(`/identities/${identity.id}/report`),
    onSuccess: (report) => {
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' }),
      )
      const link = document.createElement('a')
      link.href = url
      link.download = `identity-${identity.id}.json`
      link.click()
      URL.revokeObjectURL(url)
      showToast('ok', 'Identity report exported')
      void qc.invalidateQueries({ queryKey: ['identity-activity', identity.id] })
    },
  })
  const exportAppearanceReport = useMutation({
    mutationFn: (projectId: string) =>
      api.post<AssetOut>(`/identities/${identity.id}/appearance-report`, {
        project_id: projectId,
        maximum_contact_sheet_items: 100,
      }),
    onSuccess: (asset) => {
      const link = document.createElement('a')
      link.href = `${API_BASE}/assets/${asset.id}/download`
      link.download = ''
      link.click()
      showToast('ok', 'Contact sheet and appearance report created')
      void qc.invalidateQueries({ queryKey: ['identity-activity', identity.id] })
    },
  })
  const renderAppearanceReel = useMutation({
    mutationFn: (projectId: string) =>
      api.post<JobOut>(`/identities/${identity.id}/appearance-reel`, {
        project_id: projectId,
        context_ms: 750,
        maximum_clips: 50,
        maximum_clip_ms: 15_000,
        maximum_total_ms: 600_000,
        reason: 'Identity appearance review reel',
      }),
    onSuccess: () => {
      showToast('info', 'Appearance reel queued')
      void qc.invalidateQueries({ queryKey: ['jobs'] })
      void qc.invalidateQueries({
        queryKey: ['identity-appearance-reels', identity.id],
      })
    },
  })
  const patch = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api.patch<IdentityOut>(`/identities/${identity.id}`, body),
    onSuccess: () => {
      showToast('ok', 'Identity updated')
      refresh()
    },
  })
  const addAlias = useMutation({
    mutationFn: () =>
      api.post(`/identities/${identity.id}/aliases`, {
        value: alias.trim(),
        kind: aliasKind,
        source: 'registry',
      }),
    onSuccess: () => {
      setAlias('')
      showToast('ok', aliasKind === 'alias' ? 'Alias added' : 'External ID added')
      refresh()
    },
  })
  const addExternalId = useMutation({
    mutationFn: () =>
      api.post<IdentityExternalIdOut>(`/identities/${identity.id}/external-ids`, {
        system: externalSystem.trim().toLowerCase(),
        namespace: externalNamespace.trim().toLowerCase(),
        value: externalValue.trim(),
        url: externalUrl.trim() || null,
        metadata_json: {},
        verified: false,
      }),
    onSuccess: () => {
      setExternalValue('')
      setExternalUrl('')
      showToast('ok', 'External identity ID added')
      refresh()
    },
  })
  const verifyExternalId = useMutation({
    mutationFn: (externalId: IdentityExternalIdOut) =>
      api.post<IdentityExternalIdOut>(
        `/identities/${identity.id}/external-ids/${externalId.id}/verify`,
        {
          verified: externalId.verified_at == null,
          reason:
            externalId.verified_at == null
              ? 'Administrator verified the source-system binding'
              : 'Administrator removed verification pending reconciliation',
        },
      ),
    onSuccess: () => {
      showToast('ok', 'External ID verification updated')
      refresh()
    },
  })
  const removeExternalId = useMutation({
    mutationFn: (externalId: IdentityExternalIdOut) =>
      api.post<void>(
        `/identities/${identity.id}/external-ids/${externalId.id}/remove`,
        {
          confirmation: 'remove-external-identity-id',
          reason: 'Administrator removed the source-system binding',
        },
      ),
    onSuccess: () => {
      setExternalToRemove(null)
      showToast('ok', 'External identity ID removed')
      refresh()
    },
  })
  const merge = useMutation({
    mutationFn: () =>
      api.post<IdentityMergeOut>(`/identities/${mergeTarget}/merge`, {
        absorb_identity_id: identity.id,
      }),
    onSuccess: (result) => {
      setMergeOpen(false)
      showToast('ok', `Merged into ${result.identity.display_name}`)
      refresh()
    },
  })
  const split = useMutation({
    mutationFn: (displayName: string) =>
      api.post<IdentitySplitOut>(`/identities/${identity.id}/split`, {
        observation_ids: [...splitIds],
        display_name: displayName,
      }),
    onSuccess: (result) => {
      setSplitOpen(false)
      setSplitIds(new Set())
      showToast('ok', `Created ${result.created.display_name}`)
      refresh()
    },
  })
  const referenceMutation = useMutation({
    mutationFn: async ({
      observation,
      reference,
    }: {
      observation: IdentityObservationOut
      reference?: IdentityReferenceOut
    }) => {
      if (!reference) {
        return api.post<IdentityReferenceOut>(`/identities/${identity.id}/references`, {
          observation_id: observation.id,
          quality_score: observation.quality_score,
          note: 'Confirmed in the identity registry',
        })
      }
      return api.patch<IdentityReferenceOut>(`/identity-references/${reference.id}`, {
        status: reference.status === 'active' ? 'inactive' : 'active',
      })
    },
    onSuccess: () => {
      showToast('ok', 'Reference set updated')
      refresh()
    },
  })
  const reverse = useMutation({
    mutationFn: (operationId: string) =>
      api.post<IdentityOperationOut>(`/identity-operations/${operationId}/reverse`),
    onSuccess: () => {
      showToast('ok', 'Identity operation reversed')
      refresh()
    },
  })

  const referenceByObservation = new Map(
    (references.data ?? []).map((reference) => [reference.observation_id, reference]),
  )
  const mergeOptions = all.filter(
    (candidate) => candidate.id !== identity.id && candidate.status === 'active',
  )
  const dirty =
    name !== identity.display_name ||
    description !== identity.description ||
    scope !== identity.scope ||
    tags !== identity.tags.join(', ')

  return (
    <section className="min-w-0 space-y-4">
      {identity.status === 'merged' ? (
        <div className="rounded-md border border-violet-400/25 bg-violet-400/10 px-4 py-3 text-sm text-violet-200">
          This historical identity was merged into{' '}
          <button
            type="button"
            className="font-semibold underline"
            onClick={() => window.location.assign(`/identities?identity=${identity.merged_into_id}`)}
          >
            another identity
          </button>
          . Use the operation history below to reverse it.
        </div>
      ) : null}

      <div className="card p-4">
        <div className="grid gap-3 md:grid-cols-2">
          <div>
            <label className="label" htmlFor={`identity-name-${identity.id}`}>Display name</label>
            <input
              id={`identity-name-${identity.id}`}
              className="input"
              value={name}
              disabled={identity.status === 'merged'}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div>
            <label className="label" htmlFor={`identity-scope-${identity.id}`}>Visibility</label>
            <select
              id={`identity-scope-${identity.id}`}
              className="input"
              value={scope}
              disabled={identity.status === 'merged'}
              onChange={(event) => setScope(event.target.value as IdentityScope)}
            >
              <option value="workspace">Workspace</option>
              <option value="project">Project</option>
              <option value="restricted">Restricted</option>
              <option value="private">Private</option>
            </select>
          </div>
          <div className="md:col-span-2">
            <label className="label" htmlFor={`identity-description-${identity.id}`}>Description</label>
            <textarea
              id={`identity-description-${identity.id}`}
              className="input min-h-20"
              value={description}
              disabled={identity.status === 'merged'}
              onChange={(event) => setDescription(event.target.value)}
            />
          </div>
          <div className="md:col-span-2">
            <label className="label" htmlFor={`identity-tags-${identity.id}`}>Tags</label>
            <input
              id={`identity-tags-${identity.id}`}
              className="input"
              value={tags}
              disabled={identity.status === 'merged'}
              placeholder="cast, customer, presenter"
              onChange={(event) => setTags(event.target.value)}
            />
          </div>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <button
            type="button"
            className="btn"
            disabled={pinPending || identity.status === 'merged'}
            onClick={onTogglePin}
          >
            {pinned ? '★ Pinned' : '☆ Pin identity'}
          </button>
          <button
            type="button"
            className="btn btn-accent"
            disabled={!dirty || !name.trim() || patch.isPending || identity.status === 'merged'}
            onClick={() =>
              patch.mutate({
                display_name: name.trim(),
                description: description.trim(),
                scope,
                tags: tags.split(',').map((tag) => tag.trim()).filter(Boolean),
              })
            }
          >
            {patch.isPending ? 'Saving…' : 'Save identity'}
          </button>
          <button
            type="button"
            className="btn"
            disabled={exportReport.isPending}
            onClick={() => exportReport.mutate()}
          >
            {exportReport.isPending ? 'Exporting…' : 'Export registry JSON'}
          </button>
          <select
            className="input w-auto min-w-44"
            aria-label="Appearance-report project"
            value={appearanceProjectId}
            onChange={(event) => setAppearanceProjectSelection(event.target.value)}
          >
            {appearanceProjectIds.map((projectId) => (
              <option key={projectId} value={projectId}>
                {projectNamesById.get(projectId) ?? `Project ${projectId.slice(0, 8)}`}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn"
            disabled={!appearanceProjectId || exportAppearanceReport.isPending}
            onClick={() => exportAppearanceReport.mutate(appearanceProjectId)}
          >
            {exportAppearanceReport.isPending
              ? 'Building report…'
              : 'Export contact sheet + appearances'}
          </button>
          <button
            type="button"
            className="btn"
            disabled={
              !appearanceProjectId
              || !hasVideoAppearances
              || renderAppearanceReel.isPending
            }
            title={
              hasVideoAppearances
                ? 'Render video appearances with bounded context'
                : 'This project has no bounded video appearances for this identity'
            }
            onClick={() => renderAppearanceReel.mutate(appearanceProjectId)}
          >
            {renderAppearanceReel.isPending
              ? 'Queueing reel…'
              : 'Generate appearance reel'}
          </button>
          {identity.status === 'active' ? (
            <button
              type="button"
              className="btn"
              onClick={() => patch.mutate({ status: 'archived' })}
            >
              Archive
            </button>
          ) : identity.status === 'archived' ? (
            <button
              type="button"
              className="btn"
              onClick={() => patch.mutate({ status: 'active' })}
            >
              Restore
            </button>
          ) : null}
          <span className="ml-auto text-xs text-zinc-600">ID {identity.id}</span>
        </div>
        {patch.error ? <div className="mt-3"><ErrorNote error={patch.error} /></div> : null}
        {exportReport.error ? (
          <div className="mt-3"><ErrorNote error={exportReport.error} /></div>
        ) : null}
        {exportAppearanceReport.error ? (
          <div className="mt-3"><ErrorNote error={exportAppearanceReport.error} /></div>
        ) : null}
        {renderAppearanceReel.error ? (
          <div className="mt-3"><ErrorNote error={renderAppearanceReel.error} /></div>
        ) : null}
        {(appearanceReels.data ?? []).length ? (
          <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-edge pt-3">
            <span className="text-xs font-medium text-zinc-400">Appearance reels</span>
            {(appearanceReels.data ?? []).slice(0, 5).map((asset, index) => (
              <a
                className="btn"
                href={`${API_BASE}/assets/${asset.id}/download`}
                download
                key={asset.id}
              >
                Reel {index + 1} · {Number(asset.meta.clip_count ?? 0)} clips
              </a>
            ))}
          </div>
        ) : null}
      </div>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <QualityMetric label="Evidence quality" value={identity.quality.grade} />
        <QualityMetric
          label="Modalities"
          value={String(identity.quality.modalities.length)}
          detail={identity.quality.modalities.map(modalityLabel).join(', ') || 'None'}
        />
        <QualityMetric
          label="References"
          value={String(identity.quality.reference_count)}
          detail={`${identity.quality.observation_count} observations`}
        />
        <QualityMetric
          label="Confirm confidence"
          value={confidence(identity.quality.average_confirmation_confidence)}
          detail={`Last seen ${formatDate(identity.quality.last_observed_at)}`}
        />
      </div>

      <div className="card p-4">
        <SectionTitle>Aliases and external IDs</SectionTitle>
        <div className="flex flex-wrap gap-1.5">
          {identity.aliases.map((item) => (
            <span
              key={item.id}
              className="rounded border border-edge bg-panel2 px-2 py-1 text-xs text-zinc-300"
              title={`${item.kind} from ${item.source ?? 'unknown source'}`}
            >
              {item.value}
              {item.kind === 'external_id' ? (
                <span className="ml-1 text-[9px] uppercase text-zinc-600">external</span>
              ) : null}
            </span>
          ))}
          {identity.aliases.length === 0 ? <span className="text-sm text-zinc-600">No aliases.</span> : null}
        </div>
        {identity.status !== 'merged' ? (
          <form
            className="mt-3 flex flex-wrap gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              if (alias.trim()) addAlias.mutate()
            }}
          >
            <input
              className="input min-w-48 flex-1"
              placeholder="Add a name or source ID"
              value={alias}
              onChange={(event) => setAlias(event.target.value)}
            />
            <select
              className="input w-32"
              value={aliasKind}
              onChange={(event) => setAliasKind(event.target.value as 'alias' | 'external_id')}
            >
              <option value="alias">Alias</option>
              <option value="external_id">External ID</option>
            </select>
            <button className="btn" type="submit" disabled={!alias.trim() || addAlias.isPending}>
              Add
            </button>
          </form>
        ) : null}
        {addAlias.error ? <div className="mt-3"><ErrorNote error={addAlias.error} /></div> : null}

        <div className="mt-5 border-t border-edge pt-4">
          <div className="mb-2 text-xs font-semibold tracking-wide text-zinc-400 uppercase">
            Resolvable source-system IDs
          </div>
          <div className="space-y-2">
            {identity.external_ids.map((externalId) => (
              <div
                className="flex flex-wrap items-center gap-2 rounded border border-edge bg-panel2 px-3 py-2"
                key={externalId.id}
              >
                <span className="rounded border border-violet-400/30 bg-violet-400/10 px-1.5 py-0.5 text-[9px] font-semibold uppercase text-violet-300">
                  {externalId.system}
                </span>
                <span className="text-[11px] text-zinc-500">{externalId.namespace}</span>
                {externalId.url ? (
                  <a
                    className="min-w-0 flex-1 truncate text-sm text-violet-300 hover:underline"
                    href={externalId.url}
                    rel="noreferrer"
                    target="_blank"
                  >
                    {externalId.value}
                  </a>
                ) : (
                  <span className="min-w-0 flex-1 truncate text-sm text-zinc-200">
                    {externalId.value}
                  </span>
                )}
                <span
                  className={`rounded border px-1.5 py-0.5 text-[9px] font-semibold uppercase ${
                    externalId.verified_at
                      ? 'border-emerald-400/30 bg-emerald-400/10 text-emerald-300'
                      : 'border-amber-400/30 bg-amber-400/10 text-amber-300'
                  }`}
                  title={
                    externalId.verified_at
                      ? `Verified by ${externalId.verified_by ?? 'unknown'} on ${formatDate(externalId.verified_at)}`
                      : 'Not human-verified'
                  }
                >
                  {externalId.verified_at ? 'Verified' : 'Unverified'}
                </span>
                <button
                  className="btn"
                  disabled={verifyExternalId.isPending}
                  onClick={() => verifyExternalId.mutate(externalId)}
                  type="button"
                >
                  {externalId.verified_at ? 'Unverify' : 'Verify'}
                </button>
                <button
                  className="btn text-red-300"
                  disabled={removeExternalId.isPending}
                  onClick={() => setExternalToRemove(externalId)}
                  type="button"
                >
                  Remove
                </button>
              </div>
            ))}
            {identity.external_ids.length === 0 ? (
              <p className="text-sm text-zinc-600">
                No CRM, casting, or archive IDs are linked.
              </p>
            ) : null}
          </div>
          {identity.status !== 'merged' ? (
            <form
              className="mt-3 grid gap-2 md:grid-cols-[120px_150px_minmax(160px,1fr)_minmax(180px,1fr)_auto]"
              onSubmit={(event) => {
                event.preventDefault()
                if (externalValue.trim()) addExternalId.mutate()
              }}
            >
              <select
                className="input"
                onChange={(event) => setExternalSystem(event.target.value)}
                value={externalSystem}
              >
                <option value="crm">CRM</option>
                <option value="casting">Casting</option>
                <option value="archive">Archive</option>
                <option value="custom">Custom</option>
              </select>
              <input
                className="input"
                onChange={(event) => setExternalNamespace(event.target.value)}
                pattern="[a-z0-9][a-z0-9._:-]*"
                placeholder="Namespace"
                value={externalNamespace}
              />
              <input
                className="input"
                onChange={(event) => setExternalValue(event.target.value)}
                placeholder="Source record ID"
                value={externalValue}
              />
              <input
                className="input"
                onChange={(event) => setExternalUrl(event.target.value)}
                placeholder="https:// source record (optional)"
                type="url"
                value={externalUrl}
              />
              <button
                className="btn"
                disabled={
                  !externalNamespace.trim() ||
                  !externalValue.trim() ||
                  addExternalId.isPending
                }
                type="submit"
              >
                Add ID
              </button>
            </form>
          ) : null}
          {addExternalId.error ? (
            <div className="mt-3"><ErrorNote error={addExternalId.error} /></div>
          ) : null}
          {verifyExternalId.error ? (
            <div className="mt-3"><ErrorNote error={verifyExternalId.error} /></div>
          ) : null}
          {removeExternalId.error ? (
            <div className="mt-3"><ErrorNote error={removeExternalId.error} /></div>
          ) : null}
        </div>
      </div>

      <div>
        <div className="card p-4">
          <SectionTitle
            right={<Link className="text-xs text-violet-300 hover:underline" to="/voices">Open voice library</Link>}
          >
            Voices and outputs
          </SectionTitle>
          {voices.isLoading ? <Loading /> : null}
          {voices.error ? <ErrorNote error={voices.error} /> : null}
          <div className="space-y-2">
            {voiceRows.map(({ profile, bridgeLabel }) => (
              <div key={profile.id} className="rounded border border-edge bg-panel2 px-3 py-2">
                <div className="flex items-center gap-2">
                  <span className="min-w-0 flex-1 truncate text-sm font-medium text-zinc-200">{profile.name}</span>
                  <span className="text-[10px] uppercase text-zinc-500">{profile.status}</span>
                </div>
                <div className="mt-1 text-[11px] text-zinc-500">
                  {profile.engine_id ?? 'No trained engine'}
                  {bridgeLabel ? ` · ${bridgeLabel}` : ''}
                </div>
              </div>
            ))}
            {!voices.isLoading && voiceRows.length === 0 ? (
              <p className="text-sm text-zinc-600">No voice profiles are linked to this identity.</p>
            ) : null}
          </div>
        </div>
      </div>

      <div className="card p-4">
        <SectionTitle>Identity activity</SectionTitle>
        {activity.isLoading ? <Loading /> : null}
        {activity.error ? <ErrorNote error={activity.error} /> : null}
        <div className="space-y-2">
          {(activity.data ?? []).map((event) => (
            <div
              key={event.id}
              className="flex flex-wrap items-center gap-3 rounded border border-edge bg-panel2 px-3 py-2"
            >
              <div className="min-w-0 flex-1">
                <div className="text-sm font-medium text-zinc-200">
                  {event.action.replaceAll('_', ' ')}
                </div>
                <div className="text-[11px] text-zinc-500">
                  {event.actor} · {formatDate(event.occurred_at)}
                </div>
              </div>
              <span className="rounded border border-edge px-1.5 py-0.5 text-[9px] uppercase text-zinc-500">
                {event.entity_type.replaceAll('_', ' ')}
              </span>
            </div>
          ))}
          {!activity.isLoading && (activity.data?.length ?? 0) === 0 ? (
            <p className="text-sm text-zinc-600">No attributed identity activity.</p>
          ) : null}
        </div>
      </div>

      <div className="card p-4">
        <SectionTitle
          right={
            splitIds.size > 0 && splitIds.size < observationRows.length ? (
              <button type="button" className="btn" onClick={() => setSplitOpen(true)}>
                Split {splitIds.size} selected
              </button>
            ) : undefined
          }
        >
          Observations and reference set
        </SectionTitle>
        {observations.isLoading ? <Loading /> : null}
        {observations.error ? <ErrorNote error={observations.error} /> : null}
        <div className="space-y-2">
          {observationRows.map((observation) => {
            const reference = referenceByObservation.get(observation.id)
            return (
              <div
                key={observation.id}
                className="flex flex-wrap items-center gap-3 rounded-md border border-edge bg-panel2 px-3 py-2.5"
              >
                <input
                  type="checkbox"
                  aria-label={`Select ${modalityLabel(observation.modality)} for split`}
                  checked={splitIds.has(observation.id)}
                  disabled={identity.status !== 'active'}
                  onChange={(event) => {
                    const next = new Set(splitIds)
                    if (event.target.checked) next.add(observation.id)
                    else next.delete(observation.id)
                    setSplitIds(next)
                  }}
                />
                <div className="min-w-48 flex-1">
                  <div className="text-sm font-medium text-zinc-200">
                    {modalityLabel(observation.modality)}
                  </div>
                  <div className="mt-0.5 text-[11px] text-zinc-500">
                    {observation.engine_id ?? observation.source_entity_type ?? 'Manual'}
                    {observation.engine_version ? ` ${observation.engine_version}` : ''}
                    {' · '}
                    quality {confidence(observation.quality_score)}
                    {observation.start_ms != null ? ` · ${observation.start_ms}–${observation.end_ms} ms` : ''}
                  </div>
                </div>
                {observation.project_id ? (
                  <Link
                    to={
                      observation.media_file_id
                        ? `/media/${observation.media_file_id}`
                        : `/projects/${observation.project_id}`
                    }
                    className="text-xs text-violet-300 hover:underline"
                  >
                    Open source
                  </Link>
                ) : null}
                <span
                  className={`rounded border px-2 py-1 text-[10px] font-semibold uppercase ${
                    reference?.status === 'active'
                      ? 'border-emerald-400/30 bg-emerald-400/10 text-emerald-300'
                      : 'border-edge text-zinc-500'
                  }`}
                >
                  {reference?.status === 'active' ? 'Reference' : reference?.status ?? 'Evidence'}
                </span>
                <button
                  type="button"
                  className="btn"
                  disabled={referenceMutation.isPending || identity.status !== 'active'}
                  onClick={() => referenceMutation.mutate({ observation, reference })}
                >
                  {!reference
                    ? 'Confirm reference'
                    : reference.status === 'active'
                      ? 'Demote'
                      : 'Reactivate'}
                </button>
              </div>
            )
          })}
          {!observations.isLoading && observationRows.length === 0 ? (
            <Empty>No observations are assigned to this identity.</Empty>
          ) : null}
        </div>
        {referenceMutation.error ? (
          <div className="mt-3"><ErrorNote error={referenceMutation.error} /></div>
        ) : null}
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <div className="card p-4">
          <SectionTitle>Potential duplicates</SectionTitle>
          {duplicates.isLoading ? <Loading /> : null}
          {duplicates.error ? <ErrorNote error={duplicates.error} /> : null}
          <div className="space-y-2">
            {(duplicates.data ?? []).map((candidate) => (
              <div
                key={candidate.identity_id}
                className="flex items-center gap-3 rounded border border-edge bg-panel2 px-3 py-2"
              >
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-medium text-zinc-200">
                    {candidate.display_name}
                  </div>
                  <div className="text-[11px] text-zinc-500">
                    {confidence(candidate.confidence)} match · {modalityLabel(candidate.modality)} · {candidate.model_id}
                  </div>
                </div>
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setMergeTarget(candidate.identity_id)
                    setMergeOpen(true)
                  }}
                >
                  Review merge
                </button>
              </div>
            ))}
            {!duplicates.isLoading && (duplicates.data?.length ?? 0) === 0 ? (
              <p className="text-sm text-zinc-600">
                No model-compatible duplicate candidates from the confirmed reference set.
              </p>
            ) : null}
          </div>
          {identity.status === 'active' && mergeOptions.length > 0 ? (
            <div className="mt-3 flex gap-2">
              <select
                className="input min-w-0 flex-1"
                value={mergeTarget}
                onChange={(event) => setMergeTarget(event.target.value)}
              >
                <option value="">Choose another identity…</option>
                {mergeOptions.map((candidate) => (
                  <option key={candidate.id} value={candidate.id}>{candidate.display_name}</option>
                ))}
              </select>
              <button
                type="button"
                className="btn"
                disabled={!mergeTarget}
                onClick={() => setMergeOpen(true)}
              >
                Merge
              </button>
            </div>
          ) : null}
        </div>

        <div className="card p-4">
          <SectionTitle>Operation history</SectionTitle>
          {operations.isLoading ? <Loading /> : null}
          {operations.error ? <ErrorNote error={operations.error} /> : null}
          <div className="space-y-2">
            {(operations.data ?? []).map((operation) => (
              <div
                key={operation.id}
                className="flex items-center gap-3 rounded border border-edge bg-panel2 px-3 py-2"
              >
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-medium capitalize text-zinc-200">
                    {operation.type} · {operation.status}
                  </div>
                  <div className="text-[11px] text-zinc-500">
                    {operation.actor} · {formatDate(operation.created_at)}
                    {operation.reversed_by ? ` · reversed by ${operation.reversed_by}` : ''}
                  </div>
                </div>
                {operation.status === 'applied' ? (
                  <button
                    type="button"
                    className="btn"
                    disabled={reverse.isPending}
                    onClick={() => reverse.mutate(operation.id)}
                  >
                    Reverse
                  </button>
                ) : null}
              </div>
            ))}
            {!operations.isLoading && (operations.data?.length ?? 0) === 0 ? (
              <p className="text-sm text-zinc-600">No merge or split operations.</p>
            ) : null}
          </div>
          {reverse.error ? <div className="mt-3"><ErrorNote error={reverse.error} /></div> : null}
        </div>
      </div>

      <TextPromptDialog
        open={splitOpen}
        title="Split selected observations"
        description="The selected evidence and its confirmed references move to a new identity. You can reverse this operation from history."
        label="New identity name"
        initialValue={`${identity.display_name} (split)`}
        confirmLabel={split.isPending ? 'Splitting…' : 'Split identity'}
        onCancel={() => setSplitOpen(false)}
        onConfirm={(value) => split.mutate(value)}
      />
      <ConfirmDialog
        open={mergeOpen}
        title="Merge identities?"
        description={
          <>
            <strong>{identity.display_name}</strong> will be merged into{' '}
            <strong>{mergeOptions.find((candidate) => candidate.id === mergeTarget)?.display_name}</strong> and
            retired — all of its evidence moves there. The merged record stays in history and the operation can
            be reversed.
          </>
        }
        confirmLabel="Merge identities"
        busy={merge.isPending}
        onCancel={() => setMergeOpen(false)}
        onConfirm={() => merge.mutate()}
      />
      <ConfirmDialog
        open={externalToRemove != null}
        title="Remove external identity ID?"
        description={
          <>
            Remove <strong>{externalToRemove?.system}:{externalToRemove?.namespace}</strong>{' '}
            <code>{externalToRemove?.value}</code>. Integrations will no longer resolve this
            source record to {identity.display_name}.
          </>
        }
        confirmLabel="Remove external ID"
        tone="danger"
        busy={removeExternalId.isPending}
        onCancel={() => setExternalToRemove(null)}
        onConfirm={() => {
          if (externalToRemove) removeExternalId.mutate(externalToRemove)
        }}
      />
      {merge.error ? <ErrorNote error={merge.error} /> : null}
      {split.error ? <ErrorNote error={split.error} /> : null}
    </section>
  )
}

function QualityMetric({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="card px-4 py-3">
      <div className="text-[10px] font-semibold tracking-wider text-zinc-600 uppercase">{label}</div>
      <div className="mt-1 text-lg font-semibold capitalize text-zinc-200">{value}</div>
      {detail ? <div className="mt-0.5 truncate text-[11px] text-zinc-500" title={detail}>{detail}</div> : null}
    </div>
  )
}

function ReviewQueue({ identities }: { identities: IdentityOut[] }) {
  const qc = useQueryClient()
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [reviewTag, setReviewTag] = useState('')
  const [reviewAssignee, setReviewAssignee] = useState('')
  const observations = useQuery({
    queryKey: ['identity-observations', 'unassigned'],
    queryFn: () =>
      api.get<IdentityObservationPage>('/identity-observations?unassigned=true&limit=500'),
  })
  const monitoring = useQuery({
    queryKey: ['face-match-monitoring'],
    queryFn: () => api.get<FaceMatchMonitoringOut>('/identity-monitoring/face-matches?days=30'),
  })
  const decide = useMutation({
    mutationFn: ({
      observationId,
      identityId,
      decision,
      candidate,
    }: {
      observationId: string
      identityId: string
      decision: 'confirmed' | 'rejected'
      candidate?: IdentityCandidateOut
    }) => {
      return api.post(`/identity-observations/${observationId}/assertions`, {
        candidate_identity_id: identityId,
        decision,
        score: candidate == null ? null : 1 - candidate.distance,
        confidence: candidate?.confidence ?? null,
        model_id: candidate?.model_id ?? null,
        model_version: candidate?.model_version ?? null,
        reason:
          decision === 'confirmed'
            ? 'Confirmed in the identity observation review queue'
            : 'Rejected in the identity observation review queue',
      })
    },
    onSuccess: (_, variables) => {
      setSelected((current) => {
        const next = new Set(current)
        if (variables.decision === 'confirmed') next.delete(variables.observationId)
        return next
      })
      showToast('ok', variables.decision === 'confirmed' ? 'Identity assigned' : 'Candidate rejected')
      invalidateIdentityQueries(qc)
    },
  })
  const bulkReviewMetadata = useMutation({
    mutationFn: (action: 'add_tags' | 'remove_tags' | 'assign' | 'clear_assignment') =>
      api.post('/identity-observations/bulk', {
        ids: [...selected],
        action: action === 'clear_assignment' ? 'assign' : action,
        tags: action === 'add_tags' || action === 'remove_tags' ? [reviewTag.trim()] : [],
        assigned_to: action === 'assign' ? reviewAssignee.trim() : null,
        clear_assignment: action === 'clear_assignment',
      }),
    onSuccess: () => {
      showToast('ok', `Updated ${selected.size} review observations`)
      setReviewTag('')
      invalidateIdentityQueries(qc)
    },
  })

  if (observations.isLoading) return <Loading />
  if (observations.error) return <ErrorNote error={observations.error} />
  const rows = observations.data?.items ?? []

  return (
    <div className="space-y-3">
      {monitoring.data ? (
        <section className={`card p-4 ${monitoring.data.alert_state === 'critical' ? 'border-red-400/50' : monitoring.data.alert_state === 'warning' ? 'border-amber-400/50' : ''}`}>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="text-sm font-medium text-zinc-200">Automatic face-match monitoring · last 30 days</div>
              <div className="mt-1 text-xs text-zinc-500">
                Corrections after automatic application are the false-match signal.
              </div>
            </div>
            <span className={`rounded border px-2 py-1 text-[10px] uppercase ${monitoring.data.alert_state === 'critical' ? 'border-red-400/30 bg-red-400/10 text-red-300' : monitoring.data.alert_state === 'warning' ? 'border-amber-400/30 bg-amber-400/10 text-amber-300' : monitoring.data.alert_state === 'healthy' ? 'border-emerald-400/30 bg-emerald-400/10 text-emerald-300' : 'border-edge bg-panel2 text-zinc-400'}`}>
              {monitoring.data.alert_state.replaceAll('_', ' ')}
            </span>
          </div>
          <div className="mt-3 grid gap-2 sm:grid-cols-4">
            <QualityMetric label="Reviewed" value={String(monitoring.data.reviewed)} detail={`${monitoring.data.pending} pending`} />
            <QualityMetric label="Applied" value={String(monitoring.data.applied)} />
            <QualityMetric label="Proposal dismissal" value={`${(monitoring.data.proposal_dismissal_rate * 100).toFixed(2)}%`} detail={`${monitoring.data.dismissed} dismissed before assignment`} />
            <QualityMetric label="Post-application false match" value={`${(monitoring.data.post_application_false_match_rate * 100).toFixed(2)}%`} detail={`${monitoring.data.rolled_back} corrected assignment${monitoring.data.rolled_back === 1 ? '' : 's'}`} />
          </div>
          <details className="mt-3 text-xs text-zinc-500">
            <summary className="cursor-pointer text-violet-300">Break down by model and confidence</summary>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full text-left">
                <thead><tr><th className="pb-1">Group</th><th>Reviewed</th><th>Dismissed</th><th>Corrected after application</th></tr></thead>
                <tbody>
                  {[...monitoring.data.by_model, ...monitoring.data.by_confidence].map((group) => (
                    <tr className="border-t border-edge" key={`${group.key}-${group.label}`}>
                      <td className="py-1 text-zinc-300">{group.label}</td>
                      <td>{group.reviewed}</td>
                      <td>{(group.proposal_dismissal_rate * 100).toFixed(2)}%</td>
                      <td>{(group.post_application_false_match_rate * 100).toFixed(2)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </section>
      ) : null}
      {monitoring.error ? <ErrorNote error={monitoring.error} /> : null}
      <div className="card flex flex-wrap items-center gap-2 p-3">
        <div className="min-w-48 flex-1">
          <div className="text-sm font-medium text-zinc-200">Review organization</div>
          <div className="text-xs text-zinc-500">
            Tag or assign the selected observations without deciding their identity.
          </div>
        </div>
        <input
          className="input w-40"
          value={reviewTag}
          onChange={(event) => setReviewTag(event.target.value)}
          placeholder="review tag"
          aria-label="Observation review tag"
        />
        <button
          type="button"
          className="btn"
          disabled={selected.size === 0 || !reviewTag.trim() || bulkReviewMetadata.isPending}
          onClick={() => bulkReviewMetadata.mutate('add_tags')}
        >
          Add tag
        </button>
        <button
          type="button"
          className="btn"
          disabled={selected.size === 0 || !reviewTag.trim() || bulkReviewMetadata.isPending}
          onClick={() => bulkReviewMetadata.mutate('remove_tags')}
        >
          Remove tag
        </button>
        <input
          className="input w-52"
          value={reviewAssignee}
          onChange={(event) => setReviewAssignee(event.target.value)}
          placeholder="reviewer@example.com"
          aria-label="Observation review assignee"
        />
        <button
          type="button"
          className="btn"
          disabled={selected.size === 0 || !reviewAssignee.trim() || bulkReviewMetadata.isPending}
          onClick={() => bulkReviewMetadata.mutate('assign')}
        >
          Assign
        </button>
        <button
          type="button"
          className="btn"
          disabled={selected.size === 0 || bulkReviewMetadata.isPending}
          onClick={() => bulkReviewMetadata.mutate('clear_assignment')}
        >
          Clear assignment
        </button>
      </div>
      {bulkReviewMetadata.error ? <ErrorNote error={bulkReviewMetadata.error} /> : null}
      {rows.map((observation) => (
        <ObservationReviewRow
          key={observation.id}
          observation={observation}
          identities={identities}
          checked={selected.has(observation.id)}
          busy={decide.isPending}
          onChecked={(checked) => {
            const next = new Set(selected)
            if (checked) next.add(observation.id)
            else next.delete(observation.id)
            setSelected(next)
          }}
          onDecision={(identityId, decision, candidate) => decide.mutate({
            observationId: observation.id,
            identityId,
            decision,
            candidate,
          })}
        />
      ))}
      {rows.length === 0 ? (
        <Empty>
          The queue is clear. New detected speakers, photo faces and video face tracks will appear
          here when they need a canonical name.
        </Empty>
      ) : null}
      {decide.error ? <ErrorNote error={decide.error} /> : null}
    </div>
  )
}

function ObservationReviewRow({
  observation,
  identities,
  checked,
  busy,
  onChecked,
  onDecision,
}: {
  observation: IdentityObservationOut
  identities: IdentityOut[]
  checked: boolean
  busy: boolean
  onChecked(checked: boolean): void
  onDecision(
    identityId: string,
    decision: 'confirmed' | 'rejected',
    candidate?: IdentityCandidateOut,
  ): void
}) {
  const [manualIdentity, setManualIdentity] = useState('')
  const candidates = useQuery({
    queryKey: ['identity-candidates', observation.id],
    queryFn: () =>
      api.get<IdentityCandidateOut[]>(
        `/identity-observations/${observation.id}/candidates?limit=5`,
      ),
  })
  const regionLabel = formatRegion(observation.region)
  return (
    <article className="card p-4">
      <div className="flex flex-wrap items-start gap-3">
        <input
          className="mt-1"
          type="checkbox"
          checked={checked}
          onChange={(event) => onChecked(event.target.checked)}
          aria-label={`Select ${modalityLabel(observation.modality)}`}
        />
        <div className="min-w-56 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold text-zinc-200">
              {modalityLabel(observation.modality)}
            </span>
            <span className="rounded border border-edge bg-panel2 px-1.5 py-0.5 text-[10px] uppercase text-zinc-500">
              quality {confidence(observation.quality_score)}
            </span>
          </div>
          <div className="mt-1 text-xs text-zinc-500">
            {observation.engine_id ?? observation.source_entity_type ?? 'Manual source'}
            {observation.engine_version ? ` ${observation.engine_version}` : ''}
            {' · detected '}
            {formatDate(observation.created_at)}
          </div>
          {regionLabel ? (
            <code className="mt-2 block max-w-xl truncate rounded bg-ink px-2 py-1 text-[10px] text-zinc-500">
              {regionLabel}
            </code>
          ) : null}
          {observation.review_tags.length > 0 || observation.review_assigned_to ? (
            <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px]">
              {observation.review_tags.map((tag) => (
                <span key={tag} className="rounded border border-edge px-1.5 py-0.5 text-zinc-400">
                  {tag}
                </span>
              ))}
              {observation.review_assigned_to ? (
                <span className="text-violet-300">assigned to {observation.review_assigned_to}</span>
              ) : null}
            </div>
          ) : null}
        </div>
        {observation.project_id ? (
          <Link
            className="btn"
            to={
              observation.media_file_id
                ? `/media/${observation.media_file_id}`
                : `/projects/${observation.project_id}`
            }
          >
            Inspect source
          </Link>
        ) : null}
      </div>

      <div className="mt-3 border-t border-edge pt-3">
        <SectionTitle>Model-compatible candidates</SectionTitle>
        {candidates.isLoading ? <Loading /> : null}
        {candidates.error ? <ErrorNote error={candidates.error} /> : null}
        <div className="grid gap-2 lg:grid-cols-2">
          {(candidates.data ?? []).map((candidate) => (
            <div key={candidate.identity_id} className="rounded border border-edge bg-panel2 p-3">
              <div className="flex items-center gap-2">
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-medium text-zinc-200">
                    {candidate.display_name}
                  </div>
                  <div className="text-[11px] text-zinc-500">
                    {confidence(candidate.confidence)} · {candidate.model_id}
                  </div>
                </div>
                <button
                  type="button"
                  className="btn btn-accent"
                  disabled={busy}
                  onClick={() => onDecision(candidate.identity_id, 'confirmed', candidate)}
                >
                  Assign
                </button>
                <button
                  type="button"
                  className="btn"
                  disabled={busy}
                  onClick={() => onDecision(candidate.identity_id, 'rejected', candidate)}
                >
                  Reject
                </button>
              </div>
              <CandidateEvidence observation={observation} candidate={candidate} />
            </div>
          ))}
        </div>
        {!candidates.isLoading && (candidates.data?.length ?? 0) === 0 ? (
          <p className="text-xs text-zinc-600">
            No confirmed reference has a compatible modality, model version and embedding size.
          </p>
        ) : null}
        <div className="mt-3 flex flex-wrap gap-2">
          <select
            className="input min-w-56 flex-1"
            value={manualIdentity}
            onChange={(event) => setManualIdentity(event.target.value)}
          >
            <option value="">Choose any identity…</option>
            {identities.map((identity) => (
              <option key={identity.id} value={identity.id}>{identity.display_name}</option>
            ))}
          </select>
          <button
            type="button"
            className="btn"
            disabled={!manualIdentity || busy}
            onClick={() => onDecision(manualIdentity, 'confirmed')}
          >
            Assign manual match
          </button>
        </div>
      </div>
    </article>
  )
}

function CandidateEvidence({
  observation,
  candidate,
}: {
  observation: IdentityObservationOut
  candidate: IdentityCandidateOut
}) {
  const subjectAudio = useRef<HTMLAudioElement>(null)
  const referenceAudio = useRef<HTMLAudioElement>(null)
  const subjectAssetId = candidate.subject_asset_id ?? observation.asset_id
  const referenceAssetId = candidate.reference_asset_id
  const audio = candidate.modality === 'audio_speaker' || candidate.modality === 'voice_reference'
  if (!subjectAssetId && !referenceAssetId) {
    return (
      <p className="mt-2 text-[11px] text-zinc-600">
        Evidence assets are unavailable; inspect the linked source records before deciding.
      </p>
    )
  }
  const playTogether = () => {
    const players = [subjectAudio.current, referenceAudio.current].filter(
      (player): player is HTMLAudioElement => player != null,
    )
    for (const player of players) player.pause()
    if (subjectAudio.current) {
      subjectAudio.current.currentTime = (candidate.subject_start_ms ?? 0) / 1000
    }
    if (referenceAudio.current) {
      referenceAudio.current.currentTime = (candidate.reference_start_ms ?? 0) / 1000
    }
    void Promise.all(players.map((player) => player.play())).catch(() => undefined)
  }
  return (
    <div className="mt-3 border-t border-edge pt-3">
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="text-[10px] font-semibold tracking-wider text-zinc-500 uppercase">
          Evidence comparison
        </span>
        {audio && subjectAssetId && referenceAssetId ? (
          <button type="button" className="btn" onClick={playTogether}>
            Play in sync
          </button>
        ) : null}
      </div>
      <div className="grid grid-cols-2 gap-2">
        <EvidencePreview
          assetId={subjectAssetId}
          audio={audio}
          label="Observed"
          mediaFileId={candidate.subject_media_file_id ?? observation.media_file_id}
          playerRef={subjectAudio}
          quality={observation.quality_score}
          startMs={candidate.subject_start_ms}
          endMs={candidate.subject_end_ms}
        />
        <EvidencePreview
          assetId={referenceAssetId}
          audio={audio}
          label={`${candidate.display_name} reference`}
          mediaFileId={candidate.reference_media_file_id}
          playerRef={referenceAudio}
          quality={candidate.reference_quality_score}
          startMs={candidate.reference_start_ms}
          endMs={candidate.reference_end_ms}
        />
      </div>
    </div>
  )
}

function EvidencePreview({
  assetId,
  audio,
  label,
  mediaFileId,
  playerRef,
  quality,
  startMs,
  endMs,
}: {
  assetId: string | null
  audio: boolean
  label: string
  mediaFileId: string | null
  playerRef: RefObject<HTMLAudioElement | null>
  quality: number | null
  startMs: number | null
  endMs: number | null
}) {
  return (
    <div className="min-w-0 rounded border border-edge bg-ink/60 p-2">
      <div className="mb-1 truncate text-[10px] font-medium text-zinc-400" title={label}>{label}</div>
      {assetId ? (
        audio ? (
          <audio
            ref={playerRef}
            className="h-8 w-full"
            controls
            preload="metadata"
            src={`${API_BASE}/assets/${assetId}/download?inline=true`}
          />
        ) : (
          <img
            className="aspect-square w-full rounded bg-black object-cover"
            src={`${API_BASE}/assets/${assetId}/download?inline=true`}
            alt={label}
          />
        )
      ) : (
        <div className="flex aspect-square items-center justify-center rounded border border-dashed border-edge text-[10px] text-zinc-600">
          No preview
        </div>
      )}
      <div className="mt-1 flex flex-wrap gap-x-2 text-[9px] text-zinc-600">
        <span>quality {confidence(quality)}</span>
        {startMs != null && endMs != null ? <span>{startMs}–{endMs} ms</span> : null}
        {mediaFileId ? <Link className="text-violet-300 hover:underline" to={`/media/${mediaFileId}`}>source</Link> : null}
      </div>
    </div>
  )
}
