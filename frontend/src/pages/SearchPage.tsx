// Cross-modal discovery over canonical identity names and active observations.

import { useInfiniteQuery, useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { AdvancedSection, AdvancedSummaryChip } from '../components/AdvancedSection'
import { Empty, ErrorNote, Loading, PageHeader } from '../components/bits'
import { TextPromptDialog } from '../components/Dialog'
import { HelpTip } from '../components/HelpTip'
import { msToClock } from '../lib/format'
import { API_BASE, api } from '../lib/api'
import type { JobOut, UserOut } from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { showToast } from '../lib/toast'

type HitKind =
  | 'project'
  | 'media'
  | 'transcript'
  | 'identity'
  | 'appearance'
  | 'metadata'
  | 'caption'
  | 'provenance'
type SearchRanking = 'keyword' | 'hybrid' | 'semantic'

interface Hit {
  kind: HitKind
  entity_id: string
  title: string
  snippet: string
  score: number
  media_file_id?: string
  media_name?: string
  media_kind?: string
  status?: string
  start_ms?: number | null
  end_ms?: number | null
  project_id?: string
  project_name?: string
  identity_id?: string
  identity_name?: string
  modality?: string
  duration_ms?: number | null
  model_id?: string | null
  confidence?: number | null
  identity_scope?: string | null
  metadata_type?: string | null
  edit_project_id?: string | null
  sequence_id?: string | null
  timeline_revision_id?: string | null
  asset_kind?: string | null
  engine_version?: string | null
  semantic_type?: string | null
  semantic_similarity?: number | null
  route_decision_id?: string | null
  ranking_signals?: {
    keyword_rank: number | null
    semantic_rank: number | null
    semantic_similarity: number | null
    identity: number
    recency: number
  } | null
  feedback_token?: string | null
}

interface SearchResponse {
  items: Hit[]
  facets: {
    kind: Record<string, number>
    media_kind: Record<string, number>
    status: Record<string, number>
    modality: Record<string, number>
    duration: Record<string, number>
    model: Record<string, number>
    confidence: Record<string, number>
    identity_scope: Record<string, number>
  }
  next_cursor: string | null
  query_hash: string
  interaction_id: string | null
  ranking: {
    requested: SearchRanking
    applied: SearchRanking | 'keyword_fallback'
    minimum_semantic_similarity: number
    external_processing_allowed: boolean
    semantic: {
      status: 'ready' | 'index_empty' | 'unavailable' | 'not_requested' | 'not_applicable'
      detail?: string
      provider_key?: string
      engine_version?: string
      hit_count: number
    }
  }
}

interface SemanticIndexStatus {
  project_id: string
  document_count: number
  fresh_document_count: number
  stale_document_count: number
  indexes: Array<{
    provider_id: string
    provider_key: string
    evaluation_run_id: string
    engine_id: string
    engine_version: string
    embedding_count: number
    indexed_at: string | null
  }>
}

const KIND_BADGE: Record<HitKind, { label: string; className: string }> = {
  project: { label: 'project', className: 'bg-amber-400/15 text-amber-300' },
  media: { label: 'media', className: 'bg-zinc-400/15 text-zinc-300' },
  transcript: { label: 'transcript', className: 'bg-violet-400/15 text-violet-300' },
  identity: { label: 'identity', className: 'bg-emerald-400/15 text-emerald-300' },
  appearance: { label: 'appearance', className: 'bg-sky-400/15 text-sky-300' },
  metadata: { label: 'enrichment', className: 'bg-cyan-400/15 text-cyan-300' },
  caption: { label: 'caption', className: 'bg-fuchsia-400/15 text-fuchsia-300' },
  provenance: { label: 'provenance', className: 'bg-orange-400/15 text-orange-300' },
}

function hitTarget(hit: Hit): string {
  if (hit.kind === 'project') return `/projects/${hit.project_id}`
  if (hit.kind === 'identity') return `/identities?identity=${hit.identity_id}`
  if (hit.kind === 'caption' && hit.project_id && hit.edit_project_id) {
    const query = new URLSearchParams()
    if (hit.sequence_id) query.set('sequence', hit.sequence_id)
    query.set('caption', hit.entity_id)
    if (hit.start_ms != null) query.set('t', (hit.start_ms / 1000).toFixed(3))
    return `/projects/${hit.project_id}/editor/${hit.edit_project_id}?${query}`
  }
  if (hit.kind === 'appearance') {
    const query = new URLSearchParams()
    if (hit.modality === 'photo_face') query.set('tab', 'faces')
    else if (hit.modality === 'video_face_track') query.set('tab', 'overview')
    if (hit.start_ms != null) query.set('t', (hit.start_ms / 1000).toFixed(3))
    query.set('appearance', hit.entity_id)
    const encoded = query.toString()
    return `/media/${hit.media_file_id}${encoded ? `?${encoded}` : ''}`
  }
  if (hit.kind === 'transcript' && hit.start_ms != null) {
    return `/media/${hit.media_file_id}?t=${(hit.start_ms / 1000).toFixed(3)}&segment=${hit.entity_id}`
  }
  return `/media/${hit.media_file_id}`
}

function facetLabel(value: string): string {
  return value.replaceAll('_', ' ')
}

export function SearchPage({ user }: { user: UserOut }) {
  const { projectId, project } = useProjectScope()
  const [params, setParams] = useSearchParams()
  const q = params.get('q') ?? ''
  const kind = params.get('kind') ?? ''
  const mediaKind = params.get('media_kind') ?? ''
  const status = params.get('status') ?? ''
  const duration = params.get('duration') ?? ''
  const model = params.get('model') ?? ''
  const confidence = params.get('confidence') ?? ''
  const identityScope = params.get('identity_scope') ?? ''
  const requestedRanking = params.get('ranking')
  const ranking: SearchRanking =
    requestedRanking === 'keyword' ||
    requestedRanking === 'semantic' ||
    requestedRanking === 'hybrid'
      ? requestedRanking
      : 'hybrid'
  const allowHostedQuery = params.get('external_processing_allowed') === 'true'
  const [saveOpen, setSaveOpen] = useState(false)
  const [allowHostedIndex, setAllowHostedIndex] = useState(false)
  const [judgments, setJudgments] = useState<Record<string, 'useful' | 'not_useful'>>({})
  const [queryDraft, setQueryDraft] = useState(q)

  useEffect(() => {
    setQueryDraft(q)
  }, [q])

  const activeFilterCount = [
    ranking !== 'hybrid',
    allowHostedQuery,
    mediaKind !== '',
    status !== '',
    duration !== '',
    model !== '',
    confidence !== '',
    identityScope !== '',
  ].filter(Boolean).length

  const buildQuery = (limit?: string) => {
    const query = new URLSearchParams({ q })
    if (limit) query.set('limit', limit)
    if (projectId) query.set('project_id', projectId)
    if (kind) query.set('kinds', kind)
    if (mediaKind) query.set('media_kind', mediaKind)
    if (status) query.set('status', status)
    if (duration) {
      const [minimum, maximum] = duration.split(':')
      if (minimum) query.set('duration_min_ms', minimum)
      if (maximum) query.set('duration_max_ms', maximum)
    }
    if (model) query.set('model_id', model)
    if (confidence) query.set('min_confidence', confidence)
    if (identityScope) query.set('identity_scope', identityScope)
    query.set('ranking', ranking)
    if (allowHostedQuery && ranking !== 'keyword') {
      query.set('external_processing_allowed', 'true')
    }
    return query
  }

  const results = useInfiniteQuery({
    queryKey: [
      'search-v2',
      projectId,
      q,
      kind,
      mediaKind,
      status,
      duration,
      model,
      confidence,
      identityScope,
      ranking,
      allowHostedQuery,
    ],
    queryFn: ({ pageParam }) => {
      const query = buildQuery('40')
      query.set('interaction', 'true')
      if (pageParam) query.set('cursor', pageParam)
      return api.get<SearchResponse>(`/search/v2?${query}`)
    },
    initialPageParam: '',
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
    enabled: q.trim().length >= 2,
  })

  const hits = results.data?.pages.flatMap((page) => page.items) ?? []
  const facets = results.data?.pages[0]?.facets
  const rankingInfo = results.data?.pages[0]?.ranking
  const semanticIndex = useQuery({
    queryKey: ['semantic-search-index', projectId],
    queryFn: () =>
      api.get<SemanticIndexStatus>(`/search/v2/semantic-index?project_id=${projectId}`),
    enabled: Boolean(projectId),
  })
  const buildSemanticIndex = useMutation({
    mutationFn: () =>
      api.post<JobOut>('/search/v2/semantic-index', {
        project_id: projectId,
        max_documents: 20_000,
        external_processing_allowed: allowHostedIndex,
      }),
    onSuccess: (job) => {
      showToast('ok', `Semantic indexing queued as job ${job.id.slice(0, 8)}`)
    },
  })
  const saveSearch = useMutation({
    mutationFn: (name: string) =>
      api.post('/media-collections', {
        project_id: projectId,
        name,
        description: `Live results for “${q}”`,
        kind: 'smart',
        query: {
          q,
          ...(mediaKind ? { media_kind: mediaKind } : {}),
          ...(status ? { status } : {}),
          ...(duration ? { duration } : {}),
          ...(model ? { model_id: model } : {}),
          ...(confidence ? { min_confidence: confidence } : {}),
          ...(identityScope ? { identity_scope: identityScope } : {}),
          ranking,
          ...(allowHostedQuery && ranking !== 'keyword'
            ? { external_processing_allowed: true }
            : {}),
        },
      }),
    onSuccess: () => {
      setSaveOpen(false)
      showToast('ok', 'Saved as a live smart collection')
    },
  })
  const feedback = useMutation({
    mutationFn: ({
      token,
      action,
    }: {
      token: string
      action: 'useful' | 'not_useful'
    }) => api.post('/search/v2/feedback', { token, action }),
    onSuccess: (_result, variables) => {
      setJudgments((current) => ({ ...current, [variables.token]: variables.action }))
    },
    onError: (error) => showToast('err', error instanceof Error ? error.message : String(error)),
  })

  const recordOpen = (token: string | null | undefined) => {
    if (!token) return
    void api.post('/search/v2/feedback', { token, action: 'opened' }).catch(() => undefined)
  }

  const setFilter = (
    key: 'kind' | 'media_kind' | 'status' | 'duration' | 'model' | 'confidence' | 'identity_scope' | 'ranking' | 'external_processing_allowed',
    value: string,
  ) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    setParams(next)
  }
  const exportHref = (format: 'csv' | 'json') => {
    const query = buildQuery()
    query.set('format', format)
    return `${API_BASE}/search/v2/export?${query}`
  }

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title={projectId ? 'Project discovery' : 'Workspace discovery'}
        sub={projectId
          ? <>Full-text transcripts, captions, allow-listed enrichment, media, identities, and exact appearance seeks inside <Link to={`/projects/${projectId}`} className="text-violet-300 hover:underline">{project?.name ?? 'this project'}</Link>.</>
          : 'Fuzzy names, transcripts, captions, allow-listed enrichment, and provenance across the workspace.'}
        actions={q.trim().length >= 2 ? (
          <div className="flex flex-wrap gap-2">
            <button type="button" className="btn" onClick={() => setSaveOpen(true)}>
              Save live collection
            </button>
            <a className="btn" href={exportHref('csv')} download>Export CSV</a>
            <a className="btn" href={exportHref('json')} download>Export JSON</a>
          </div>
        ) : undefined}
      />
      <form
        className="card mb-5 flex flex-wrap items-end gap-3 p-3"
        role="search"
        onSubmit={(event) => {
          event.preventDefault()
          const next = new URLSearchParams(params)
          const trimmed = queryDraft.trim()
          if (trimmed) next.set('q', trimmed)
          else next.delete('q')
          setParams(next)
        }}
      >
        <label className="min-w-56 flex-1 text-[11px] font-medium uppercase tracking-wide text-zinc-500">
          Search
          <input
            type="search"
            className="input mt-1"
            value={queryDraft}
            onChange={(event) => setQueryDraft(event.target.value)}
            placeholder={projectId ? 'Search this project…' : 'Search the workspace…'}
          />
        </label>
        <button type="submit" className="btn btn-accent">Search</button>
        {facets ? (
          <label className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">
            Result type
            <select
              className="input mt-1"
              value={kind}
              onChange={(event) => setFilter('kind', event.target.value)}
            >
              <option value="">All ({Object.values(facets.kind).reduce((a, b) => a + b, 0)})</option>
              {Object.entries(facets.kind).map(([value, count]) => (
                <option key={value} value={value}>{facetLabel(value)} ({count})</option>
              ))}
            </select>
          </label>
        ) : null}
      </form>
      {projectId && user.role === 'admin' ? (
        <div className="mb-5">
          <AdvancedSection id="search.semanticIndex" label="Semantic index (admin)">
            <div className="flex flex-wrap items-center gap-3">
              <div className="min-w-60 flex-1">
                <div className="text-xs font-medium text-zinc-300">Evaluated semantic index</div>
                <p className="mt-1 text-[11px] text-zinc-500">
                  {semanticIndex.isLoading
                    ? 'Checking the current project index…'
                    : semanticIndex.data?.indexes.length
                    ? `${semanticIndex.data.fresh_document_count} current, ${semanticIndex.data.stale_document_count} stale documents; ${semanticIndex.data.indexes.map((entry) => `${entry.provider_key} ${entry.engine_version}`).join(', ')}`
                    : 'No current project index. An allow policy and promoted semantic provider are required.'}
                </p>
              </div>
              <label className="flex items-center gap-2 text-[11px] text-zinc-400">
                <input
                  type="checkbox"
                  checked={allowHostedIndex}
                  onChange={(event) => setAllowHostedIndex(event.target.checked)}
                />
                Permit evaluated hosted processing for this run
              </label>
              <button
                type="button"
                className="btn"
                disabled={buildSemanticIndex.isPending}
                onClick={() => buildSemanticIndex.mutate()}
              >
                {buildSemanticIndex.isPending ? 'Queueing…' : 'Rebuild semantic index'}
              </button>
              {semanticIndex.error ? <ErrorNote error={semanticIndex.error} /> : null}
              {buildSemanticIndex.error ? <ErrorNote error={buildSemanticIndex.error} /> : null}
            </div>
          </AdvancedSection>
        </div>
      ) : null}
      <TextPromptDialog
        open={saveOpen}
        title="Save live collection"
        description="The collection stays current as media names, tags, transcripts, identities, and status change."
        label="Collection name"
        initialValue={q ? `Search: ${q}` : ''}
        confirmLabel={saveSearch.isPending ? 'Saving…' : 'Save'}
        onCancel={() => setSaveOpen(false)}
        onConfirm={(name) => saveSearch.mutate(name)}
      />
      {saveSearch.error ? <ErrorNote error={saveSearch.error} /> : null}
      {q ? (
        <div className="mb-4 text-xs text-zinc-500">
          Ranked results for <span className="font-medium text-zinc-300">“{q}”</span>.{' '}
          <HelpTip label="How results are scoped">
            Restricted/private identities are omitted for callers without access; pending
            identity results use canonical assignments only.
          </HelpTip>
          {rankingInfo ? (
            <span className="ml-1">
              Ranking: {facetLabel(rankingInfo.applied)}
              {rankingInfo.semantic.provider_key
                ? ` via ${rankingInfo.semantic.provider_key} ${rankingInfo.semantic.engine_version ?? ''}`
                : rankingInfo.semantic.status === 'unavailable'
                  ? '; semantic retrieval is unavailable for this scope'
                  : ''}.
            </span>
          ) : null}
        </div>
      ) : null}

      {facets ? (
        <div className="mb-5">
          <AdvancedSection
            id="search.filters"
            label="More filters"
            count={8}
            summary={activeFilterCount > 0 ? (
              <AdvancedSummaryChip>{activeFilterCount} active</AdvancedSummaryChip>
            ) : undefined}
          >
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <label className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">
                Ranking
                <select
                  className="input mt-1"
                  value={ranking}
                  onChange={(event) => setFilter('ranking', event.target.value)}
                >
                  <option value="hybrid">Hybrid keyword + semantic</option>
                  <option value="keyword">Keyword only</option>
                  <option value="semantic">Semantic only</option>
                </select>
              </label>
              <label className="flex items-center gap-2 self-end pb-2 text-[11px] text-zinc-400">
                <input
                  type="checkbox"
                  checked={allowHostedQuery}
                  disabled={ranking === 'keyword'}
                  onChange={(event) =>
                    setFilter(
                      'external_processing_allowed',
                      event.target.checked ? 'true' : '',
                    )
                  }
                />
                Permit an evaluated hosted provider to process this query
              </label>
              <label className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">
                Media type
                <select
                  className="input mt-1"
                  value={mediaKind}
                  onChange={(event) => setFilter('media_kind', event.target.value)}
                >
                  <option value="">All media</option>
                  {Object.entries(facets.media_kind).map(([value, count]) => (
                    <option key={value} value={value}>{facetLabel(value)} ({count})</option>
                  ))}
                </select>
              </label>
              <label className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">
                Processing status
                <select
                  className="input mt-1"
                  value={status}
                  onChange={(event) => setFilter('status', event.target.value)}
                >
                  <option value="">Any status</option>
                  {Object.entries(facets.status).map(([value, count]) => (
                    <option key={value} value={value}>{facetLabel(value)} ({count})</option>
                  ))}
                </select>
              </label>
              <label className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">
                Duration
                <select
                  className="input mt-1"
                  value={duration}
                  onChange={(event) => setFilter('duration', event.target.value)}
                >
                  <option value="">Any duration</option>
                  <option value="0:59999">Under 1 minute ({facets.duration.under_1m ?? 0})</option>
                  <option value="60000:299999">1–5 minutes ({facets.duration['1m_to_5m'] ?? 0})</option>
                  <option value="300000:1799999">5–30 minutes ({facets.duration['5m_to_30m'] ?? 0})</option>
                  <option value="1800000:">30+ minutes ({facets.duration['30m_plus'] ?? 0})</option>
                </select>
              </label>
              <label className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">
                Analysis model
                <select
                  className="input mt-1"
                  value={model}
                  onChange={(event) => setFilter('model', event.target.value)}
                >
                  <option value="">Any model</option>
                  {Object.entries(facets.model).map(([value, count]) => (
                    <option key={value} value={value}>{value} ({count})</option>
                  ))}
                </select>
              </label>
              <label className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">
                Minimum confidence
                <select
                  className="input mt-1"
                  value={confidence}
                  onChange={(event) => setFilter('confidence', event.target.value)}
                >
                  <option value="">Any confidence</option>
                  <option value="0.6">60%+ ({(facets.confidence.medium ?? 0) + (facets.confidence.high ?? 0)})</option>
                  <option value="0.85">85%+ ({facets.confidence.high ?? 0})</option>
                </select>
              </label>
              <label className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">
                Identity visibility
                <select
                  className="input mt-1"
                  value={identityScope}
                  onChange={(event) => setFilter('identity_scope', event.target.value)}
                >
                  <option value="">Any scope</option>
                  {(['workspace', 'project', 'restricted', 'private'] as const).map((value) => (
                    <option key={value} value={value}>
                      {facetLabel(value)} ({facets.identity_scope[value] ?? 0})
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </AdvancedSection>
        </div>
      ) : null}

      {results.isLoading ? <Loading /> : null}
      {results.error != null ? <ErrorNote error={results.error} /> : null}
      {!q ? <Empty>Enter at least two characters to search {projectId ? 'this project' : 'the workspace'}.</Empty> : null}
      {q && hits.length === 0 && !results.isLoading ? <Empty>No matches for “{q}”.</Empty> : null}
      <div className="space-y-2">
        {hits.map((hit) => {
          const badge = KIND_BADGE[hit.kind]
          return (
            <article
              key={`${hit.kind}-${hit.entity_id}`}
              className="card overflow-hidden transition-all hover:-translate-y-px hover:border-edge2 hover:shadow-md"
            >
              <Link
                to={hitTarget(hit)}
                className="block px-4 py-3"
                onClick={() => recordOpen(hit.feedback_token)}
              >
                <div className="flex items-center gap-2 text-sm">
                  <span className="font-medium text-zinc-200">{hit.title}</span>
                  {!projectId && hit.project_name && hit.kind !== 'project' ? (
                    <span className="text-[11px] text-zinc-500">{hit.project_name}</span>
                  ) : null}
                  {hit.media_kind ? (
                    <span className="text-[10px] uppercase text-zinc-600">{hit.media_kind}</span>
                  ) : null}
                  <span className={`ml-auto rounded-md px-1.5 py-0.5 text-[10px] font-semibold uppercase ${badge.className}`}>
                    {badge.label}
                  </span>
                  {hit.start_ms != null ? (
                    <span className="font-mono text-[11px] text-zinc-500" title="Open at this moment">
                      {msToClock(hit.start_ms, true)}
                    </span>
                  ) : null}
                </div>
                {hit.snippet && hit.kind !== 'media' && hit.kind !== 'project' ? (
                  <div className="mt-1.5 truncate text-xs text-zinc-400">{hit.snippet}</div>
                ) : null}
                {hit.modality || hit.duration_ms != null || hit.model_id || hit.identity_scope
                  || hit.metadata_type || hit.asset_kind || hit.engine_version
                  || hit.semantic_type || hit.semantic_similarity != null ? (
                  <div className="mt-2 flex flex-wrap gap-2 text-[10px] uppercase tracking-wide text-zinc-600">
                    {hit.modality ? <span>{facetLabel(hit.modality)}</span> : null}
                    {hit.duration_ms != null ? <span>{msToClock(hit.duration_ms)}</span> : null}
                    {hit.model_id ? <span>{hit.model_id}</span> : null}
                    {hit.engine_version ? <span>version {hit.engine_version}</span> : null}
                    {hit.confidence != null ? <span>{Math.round(hit.confidence * 100)}% confidence</span> : null}
                    {hit.identity_scope ? <span>{facetLabel(hit.identity_scope)} visibility</span> : null}
                    {hit.metadata_type ? <span>{facetLabel(hit.metadata_type)}</span> : null}
                    {hit.asset_kind ? <span>{facetLabel(hit.asset_kind)}</span> : null}
                    {hit.semantic_type ? <span>{facetLabel(hit.semantic_type)}</span> : null}
                    {hit.semantic_similarity != null ? (
                      <span>{Math.round(hit.semantic_similarity * 100)}% semantic similarity</span>
                    ) : null}
                  </div>
                ) : null}
              </Link>
              {hit.feedback_token ? (
                <div className="flex items-center justify-end gap-2 border-t border-edge/60 px-3 py-2">
                  <span className="mr-auto text-[11px] text-zinc-500">Was this result useful?</span>
                  <button
                    type="button"
                    className="btn py-1"
                    aria-pressed={judgments[hit.feedback_token] === 'useful'}
                    disabled={feedback.isPending}
                    onClick={() => feedback.mutate({
                      token: hit.feedback_token!,
                      action: 'useful',
                    })}
                  >
                    Useful
                  </button>
                  <button
                    type="button"
                    className="btn py-1"
                    aria-pressed={judgments[hit.feedback_token] === 'not_useful'}
                    disabled={feedback.isPending}
                    onClick={() => feedback.mutate({
                      token: hit.feedback_token!,
                      action: 'not_useful',
                    })}
                  >
                    Not useful
                  </button>
                </div>
              ) : null}
            </article>
          )
        })}
      </div>
      {results.hasNextPage ? (
        <button
          className="btn-secondary mt-4 w-full"
          disabled={results.isFetchingNextPage}
          onClick={() => void results.fetchNextPage()}
        >
          {results.isFetchingNextPage ? 'Loading…' : 'Load more'}
        </button>
      ) : null}
    </div>
  )
}
