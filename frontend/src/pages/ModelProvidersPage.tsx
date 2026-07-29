import { useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type {
  EvaluationDatasetOut,
  EvaluationComparisonOut,
  EvaluationRequirementOut,
  EvaluationRunOut,
  ModelProviderOut,
  ProviderOperationalLimits,
  ProviderUsageOut,
  RouteDecisionOut,
  RouteSimulationOut,
  RoutingMode,
  RoutingPolicyOut,
} from '../lib/api'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { TextPromptDialog } from '../components/Dialog'
import { currentLocale } from '../lib/locale'

type View = 'providers' | 'evaluations' | 'routing'

const CAPABILITIES = [
  'separation',
  'diarization',
  'asr',
  'restoration',
  'audio_events',
  'transcript_safety',
  'translation',
  'diarize_transcribe',
  'embedding',
  'semantic_embedding',
  'vc',
  'tts',
  'detection',
  'tracking',
  'person_segmentation',
  'captioning',
  'generation',
  'replacement',
]

function json(value: string, label: string): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(value || '{}')
    if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') {
      throw new Error()
    }
    return parsed as Record<string, unknown>
  } catch {
    throw new Error(`${label} must be a JSON object`)
  }
}

function words(value: string): string[] {
  return value.split(',').map((item) => item.trim()).filter(Boolean)
}

interface LimitsFormFields {
  max_attempts: string
  retry_base_seconds: string
  retry_max_seconds: string
  retryable_error_codes: string
  circuit_failure_threshold: string
  circuit_open_seconds: string
  rate_limit_requests: string
  rate_limit_window_seconds: string
  daily_budget: string
  monthly_budget: string
}

function limitsFormFrom(limits: Partial<ProviderOperationalLimits>): LimitsFormFields {
  return {
    max_attempts: String(limits.max_attempts ?? 2),
    retry_base_seconds: String(limits.retry_base_seconds ?? 2),
    retry_max_seconds: String(limits.retry_max_seconds ?? 300),
    retryable_error_codes: (limits.retryable_error_codes ?? [
      'service_temporarily_unavailable',
      'provider_rate_limited',
      'provider_unavailable',
      'worker_lost',
    ]).join(', '),
    circuit_failure_threshold: String(limits.circuit_failure_threshold ?? 3),
    circuit_open_seconds: String(limits.circuit_open_seconds ?? 300),
    rate_limit_requests: limits.rate_limit_requests == null ? '' : String(limits.rate_limit_requests),
    rate_limit_window_seconds: String(limits.rate_limit_window_seconds ?? 60),
    daily_budget: limits.daily_budget == null ? '' : String(limits.daily_budget),
    monthly_budget: limits.monthly_budget == null ? '' : String(limits.monthly_budget),
  }
}

function parseNumber(value: string, label: string): number {
  const parsed = Number(value.trim())
  if (!value.trim() || !Number.isFinite(parsed)) {
    throw new Error(`${label} must be a number`)
  }
  return parsed
}

function parseOptionalNumber(value: string, label: string): number | null {
  return value.trim() ? parseNumber(value, label) : null
}

function limitsPayload(fields: LimitsFormFields): ProviderOperationalLimits {
  return {
    max_attempts: parseNumber(fields.max_attempts, 'Retry attempts'),
    retry_base_seconds: parseNumber(fields.retry_base_seconds, 'Retry backoff start'),
    retry_max_seconds: parseNumber(fields.retry_max_seconds, 'Retry backoff cap'),
    retryable_error_codes: words(fields.retryable_error_codes),
    circuit_failure_threshold: parseNumber(fields.circuit_failure_threshold, 'Circuit failure threshold'),
    circuit_open_seconds: parseNumber(fields.circuit_open_seconds, 'Circuit open duration'),
    rate_limit_requests: parseOptionalNumber(fields.rate_limit_requests, 'Rate ceiling'),
    rate_limit_window_seconds: parseNumber(fields.rate_limit_window_seconds, 'Rate window'),
    daily_budget: parseOptionalNumber(fields.daily_budget, 'Daily budget'),
    monthly_budget: parseOptionalNumber(fields.monthly_budget, 'Monthly budget'),
  }
}

function date(value: string | null): string {
  return value
    ? new Intl.DateTimeFormat(currentLocale(), { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))
    : '—'
}

function badge(tone: 'green' | 'amber' | 'red' | 'neutral'): string {
  return {
    green: 'border-emerald-400/30 bg-emerald-400/10 text-emerald-300',
    amber: 'border-amber-400/30 bg-amber-400/10 text-amber-300',
    red: 'border-red-400/30 bg-red-400/10 text-red-300',
    neutral: 'border-edge bg-panel2 text-zinc-400',
  }[tone]
}

function invalidate(qc: ReturnType<typeof useQueryClient>) {
  for (const key of [
    'model-providers',
    'evaluation-datasets',
    'evaluation-runs',
    'routing-policies',
    'route-decisions',
    'provider-usage',
  ]) {
    void qc.invalidateQueries({ queryKey: [key] })
  }
}

export function ModelProvidersPage() {
  const qc = useQueryClient()
  const [view, setView] = useState<View>('providers')
  const [emergencyOpen, setEmergencyOpen] = useState(false)
  const [emergencyReason, setEmergencyReason] = useState('')
  const [emergencyConfirmation, setEmergencyConfirmation] = useState('')
  const providers = useQuery({
    queryKey: ['model-providers'],
    queryFn: () => api.get<ModelProviderOut[]>('/model-providers'),
  })
  const datasets = useQuery({
    queryKey: ['evaluation-datasets'],
    queryFn: () => api.get<EvaluationDatasetOut[]>('/evaluation-datasets'),
  })
  const runs = useQuery({
    queryKey: ['evaluation-runs'],
    queryFn: () => api.get<EvaluationRunOut[]>('/evaluation-runs?limit=500'),
  })
  const requirements = useQuery({
    queryKey: ['evaluation-requirements'],
    queryFn: () => api.get<EvaluationRequirementOut[]>('/evaluation-requirements'),
  })
  const policies = useQuery({
    queryKey: ['routing-policies'],
    queryFn: () => api.get<RoutingPolicyOut[]>('/routing-policies'),
  })
  const decisions = useQuery({
    queryKey: ['route-decisions'],
    queryFn: () => api.get<RouteDecisionOut[]>('/route-decisions?limit=100'),
  })
  const usage = useQuery({
    queryKey: ['provider-usage'],
    queryFn: () => api.get<ProviderUsageOut[]>('/provider-usage'),
  })
  const allProviders = providers.data ?? []
  const active = allProviders.filter((row) => row.lifecycle === 'active' && row.enabled).length
  const evaluating = allProviders.filter((row) => ['draft', 'evaluating'].includes(row.lifecycle)).length
  const unhealthy = allProviders.filter((row) => !['healthy', 'unknown'].includes(row.health)).length
  const emergencyDisable = useMutation({
    mutationFn: () => api.post<{ disabled_providers: number; canceled_jobs: number }>(
      '/face-replacement-emergency-disable',
      {
        confirmation: emergencyConfirmation,
        reason: emergencyReason.trim(),
      },
    ),
    onSuccess: () => {
      setEmergencyOpen(false)
      setEmergencyReason('')
      setEmergencyConfirmation('')
      invalidate(qc)
    },
  })

  return (
    <div>
      <PageHeader
        title="Models and routing"
        sub="Evaluate interchangeable AI providers, promote known-good versions, and inspect every routing decision."
        actions={
          <>
            {(['providers', 'evaluations', 'routing'] as View[]).map((item) => (
              <button
                key={item}
                type="button"
                className={`btn ${view === item ? 'btn-accent' : ''}`}
                onClick={() => setView(item)}
              >
                {item[0].toUpperCase() + item.slice(1)}
              </button>
            ))}
            <button type="button" className="btn btn-danger" onClick={() => setEmergencyOpen(true)}>
              Replacement safety stop
            </button>
          </>
        }
      />
      <p className="-mt-4 mb-5 max-w-3xl text-xs text-zinc-500">
        This is an operations console for evaluating and routing AI providers. Most workspaces only need it when adding or replacing a model.
      </p>
      {emergencyOpen ? (
        <div className="mb-5 rounded-lg border border-red-400/40 bg-red-950/25 p-4">
          <h2 className="font-semibold text-red-200">Emergency-disable face replacement</h2>
          <p className="mt-1 text-xs leading-relaxed text-red-200/70">
            This disables every replacement provider and cancels queued or running replacement jobs. Existing outputs remain available.
          </p>
          <textarea
            className="input mt-3 min-h-20"
            placeholder="Incident reason (required)"
            value={emergencyReason}
            onChange={(event) => setEmergencyReason(event.target.value)}
          />
          <input
            className="input mt-2"
            placeholder="Type DISABLE FACE REPLACEMENT"
            value={emergencyConfirmation}
            onChange={(event) => setEmergencyConfirmation(event.target.value)}
          />
          {emergencyDisable.error ? <div className="mt-2"><ErrorNote error={emergencyDisable.error} /></div> : null}
          <div className="mt-3 flex justify-end gap-2">
            <button type="button" className="btn" onClick={() => setEmergencyOpen(false)}>Cancel</button>
            <button
              type="button"
              className="btn btn-danger"
              disabled={emergencyConfirmation !== 'DISABLE FACE REPLACEMENT' || emergencyReason.trim().length < 10 || emergencyDisable.isPending}
              onClick={() => emergencyDisable.mutate()}
            >
              {emergencyDisable.isPending ? 'Disabling…' : 'Disable and cancel jobs'}
            </button>
          </div>
        </div>
      ) : null}
      <div className="mb-5 grid gap-3 sm:grid-cols-3">
        <Metric label="Active and enabled" value={active} tone="green" />
        <Metric label="Awaiting evaluation" value={evaluating} tone={evaluating ? 'amber' : 'green'} />
        <Metric label="Degraded or unavailable" value={unhealthy} tone={unhealthy ? 'red' : 'green'} />
      </div>
      {providers.isLoading || datasets.isLoading || runs.isLoading || requirements.isLoading ? <Loading /> : null}
      {providers.isError ? <ErrorNote error={providers.error} /> : null}
      {view === 'providers' ? (
        <ProvidersView providers={allProviders} runs={runs.data ?? []} />
      ) : null}
      {view === 'evaluations' ? (
        <EvaluationsView
          providers={allProviders}
          datasets={datasets.data ?? []}
          runs={runs.data ?? []}
          requirements={requirements.data ?? []}
        />
      ) : null}
      {view === 'routing' ? (
        <RoutingView
          providers={allProviders}
          policies={policies.data ?? []}
          decisions={decisions.data ?? []}
          usage={usage.data ?? []}
        />
      ) : null}
    </div>
  )
}

function Metric({ label, value, tone }: {
  label: string
  value: number
  tone: 'green' | 'amber' | 'red'
}) {
  return (
    <div className="card px-4 py-3">
      <div className="text-[10px] font-semibold tracking-wider text-zinc-600 uppercase">{label}</div>
      <div className={`mt-1 text-2xl font-semibold ${tone === 'green' ? 'text-emerald-300' : tone === 'amber' ? 'text-amber-300' : 'text-red-300'}`}>{value}</div>
    </div>
  )
}

function ProvidersView({
  providers,
  runs,
}: {
  providers: ModelProviderOut[]
  runs: EvaluationRunOut[]
}) {
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [limitsEditor, setLimitsEditor] = useState<string | null>(null)
  const [limitsDraft, setLimitsDraft] = useState('')
  const [limitsForm, setLimitsForm] = useState<LimitsFormFields | null>(null)
  const [limitsJsonMode, setLimitsJsonMode] = useState(false)
  const [circuitReset, setCircuitReset] = useState<string | null>(null)
  const [resetReason, setResetReason] = useState('')
  const [lifecycleTarget, setLifecycleTarget] = useState<{
    provider: ModelProviderOut
    value: 'deprecated' | 'disabled'
  } | null>(null)
  const [rollbackProvider, setRollbackProvider] = useState<string | null>(null)
  const [rollbackRun, setRollbackRun] = useState('')
  const [rollbackReason, setRollbackReason] = useState('')
  const [cacheProvider, setCacheProvider] = useState<ModelProviderOut | null>(null)
  const [cacheAction, setCacheAction] = useState<'prewarm' | 'evict'>('prewarm')
  const [cacheReason, setCacheReason] = useState('')
  const [cacheConfirmation, setCacheConfirmation] = useState('')
  const [cacheLane, setCacheLane] = useState<'cpu' | 'gpu'>('gpu')
  const [form, setForm] = useState({
    key: '',
    name: '',
    deployment: 'custom',
    capabilities: 'captioning',
    modalities: 'image, video',
    version: '1',
    source: '',
    license: '',
  })
  const sync = useMutation({
    mutationFn: () => api.post<ModelProviderOut[]>('/model-providers/sync-runtime'),
    onSuccess: () => invalidate(qc),
  })
  const create = useMutation({
    mutationFn: () => api.post<ModelProviderOut>('/model-providers', {
      ...form,
      capabilities: words(form.capabilities),
      modalities: words(form.modalities),
    }),
    onSuccess: () => {
      setShowCreate(false)
      setForm({ ...form, key: '', name: '' })
      invalidate(qc)
    },
  })
  const lifecycle = useMutation({
    mutationFn: ({ id, value, reason }: {
      id: string
      value: 'deprecated' | 'disabled'
      reason: string
    }) =>
      api.post<ModelProviderOut>(`/model-providers/${id}/lifecycle`, {
        lifecycle: value,
        reason,
      }),
    onSuccess: () => {
      setLifecycleTarget(null)
      invalidate(qc)
    },
  })
  const saveLimits = useMutation({
    mutationFn: ({ id }: { id: string }) =>
      api.patch<ModelProviderOut>(`/model-providers/${id}`, {
        operational_limits: limitsJsonMode || limitsForm == null
          ? json(limitsDraft, 'Operational limits')
          : limitsPayload(limitsForm),
      }),
    onSuccess: () => {
      setLimitsEditor(null)
      setLimitsDraft('')
      setLimitsForm(null)
      setLimitsJsonMode(false)
      invalidate(qc)
    },
  })
  const toggleLimitsJsonMode = () => {
    if (limitsJsonMode) {
      try {
        setLimitsForm(limitsFormFrom(json(limitsDraft, 'Operational limits') as Partial<ProviderOperationalLimits>))
      } catch {
        // Keep the previous structured values when the JSON draft does not parse.
      }
      setLimitsJsonMode(false)
    } else {
      try {
        if (limitsForm) setLimitsDraft(JSON.stringify(limitsPayload(limitsForm), null, 2))
      } catch {
        // Keep the previous JSON draft when the structured values do not parse.
      }
      setLimitsJsonMode(true)
    }
  }
  const resetProviderCircuit = useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) =>
      api.post<ModelProviderOut>(`/model-providers/${id}/reset-circuit`, { reason }),
    onSuccess: () => {
      setCircuitReset(null)
      setResetReason('')
      invalidate(qc)
    },
  })
  const rollback = useMutation({
    mutationFn: ({ providerId, runId, reason }: {
      providerId: string
      runId: string
      reason: string
    }) =>
      api.post<ModelProviderOut>(`/model-providers/${providerId}/rollback`, {
        evaluation_run_id: runId,
        reason,
      }),
    onSuccess: () => {
      setRollbackProvider(null)
      setRollbackRun('')
      setRollbackReason('')
      invalidate(qc)
    },
  })
  const evictCache = useMutation({
    mutationFn: ({ provider, reason, confirmation }: {
      provider: ModelProviderOut
      reason: string
      confirmation: string
    }) =>
      api.post(`/model-providers/${provider.id}/evict-cache`, {
        reason,
        confirmation,
      }),
    onSuccess: () => {
      setCacheProvider(null)
      setCacheReason('')
      setCacheConfirmation('')
      invalidate(qc)
    },
  })
  const prewarmCache = useMutation({
    mutationFn: ({ provider, reason, confirmation, lane }: {
      provider: ModelProviderOut
      reason: string
      confirmation: string
      lane: 'cpu' | 'gpu'
    }) =>
      api.post(`/model-providers/${provider.id}/prewarm-cache`, {
        reason,
        confirmation,
        lane,
        params: {},
      }),
    onSuccess: () => {
      setCacheProvider(null)
      setCacheReason('')
      setCacheConfirmation('')
      invalidate(qc)
    },
  })
  const rollbackCandidates = (provider: ModelProviderOut) => {
    const current = runs.find((run) => run.id === provider.promoted_evaluation_run_id)
    return runs.filter(
      (run) =>
        run.provider_id === provider.id
        && run.status === 'passed'
        && run.id !== provider.promoted_evaluation_run_id
        && (current == null || new Date(run.created_at) < new Date(current.created_at)),
    )
  }

  return (
    <section>
      <SectionTitle right={
        <>
          <button type="button" className="btn" onClick={() => setShowCreate((value) => !value)}>
            Register provider
          </button>
          <button type="button" className="btn btn-accent" disabled={sync.isPending} onClick={() => sync.mutate()}>
            {sync.isPending ? 'Syncing…' : 'Sync runtime'}
          </button>
        </>
      }>Provider registry</SectionTitle>
      {showCreate ? (
        <form
          className="card mb-4 grid gap-3 p-4 md:grid-cols-2 xl:grid-cols-4"
          onSubmit={(event) => { event.preventDefault(); create.mutate() }}
        >
          <Field label="Provider key"><input className="input" required value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} placeholder="vendor-model" /></Field>
          <Field label="Display name"><input className="input" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Deployment"><select className="input" value={form.deployment} onChange={(e) => setForm({ ...form, deployment: e.target.value })}><option value="custom">Custom</option><option value="hosted">Hosted</option><option value="local">Local</option></select></Field>
          <Field label="Version"><input className="input" required value={form.version} onChange={(e) => setForm({ ...form, version: e.target.value })} /></Field>
          <Field label="Capabilities"><input className="input" required value={form.capabilities} onChange={(e) => setForm({ ...form, capabilities: e.target.value })} /></Field>
          <Field label="Modalities"><input className="input" value={form.modalities} onChange={(e) => setForm({ ...form, modalities: e.target.value })} /></Field>
          <Field label="Model source"><input className="input" value={form.source} onChange={(e) => setForm({ ...form, source: e.target.value })} /></Field>
          <Field label="License"><input className="input" value={form.license} onChange={(e) => setForm({ ...form, license: e.target.value })} /></Field>
          <div className="flex items-end gap-2 md:col-span-2 xl:col-span-4">
            <button className="btn btn-accent" disabled={create.isPending}>Create as draft</button>
            <span className="text-xs text-zinc-500">A reviewed passing evaluation is required before this provider can run.</span>
          </div>
          {create.isError ? <div className="md:col-span-2 xl:col-span-4"><ErrorNote error={create.error} /></div> : null}
        </form>
      ) : null}
      <div className="grid gap-3 xl:grid-cols-2">
        {providers.map((provider) => (
          <article key={provider.id} className="card p-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="font-medium text-zinc-100">{provider.name}</h3>
                  <span className={`rounded border px-1.5 py-0.5 text-[10px] uppercase ${badge(provider.lifecycle === 'active' ? 'green' : provider.lifecycle === 'disabled' || provider.lifecycle === 'deprecated' ? 'red' : 'amber')}`}>{provider.lifecycle}</span>
                  <span className={`rounded border px-1.5 py-0.5 text-[10px] uppercase ${badge(provider.health === 'healthy' ? 'green' : provider.health === 'unavailable' || provider.health === 'circuit_open' ? 'red' : 'neutral')}`}>{provider.health}</span>
                </div>
                <div className="mono mt-1 text-[11px] text-zinc-500">{provider.key} · {provider.version} · {provider.deployment}</div>
              </div>
              <div className="flex flex-wrap justify-end gap-2">
                <button
                  className="btn"
                  type="button"
                  onClick={() => {
                    setLimitsEditor(provider.id)
                    setLimitsDraft(JSON.stringify(provider.operational_limits, null, 2))
                    setLimitsForm(limitsFormFrom(provider.operational_limits))
                    setLimitsJsonMode(false)
                  }}
                >
                  Edit controls
                </button>
                {['circuit_open', 'half_open', 'degraded'].includes(provider.health) ? (
                  <button
                    className="btn"
                    type="button"
                    onClick={() => {
                      setCircuitReset(provider.id)
                      setResetReason('')
                    }}
                  >
                    Reset circuit
                  </button>
                ) : null}
                {rollbackCandidates(provider).length > 0 ? (
                  <button
                    className="btn"
                    type="button"
                    onClick={() => {
                      setRollbackProvider(provider.id)
                      setRollbackRun(rollbackCandidates(provider)[0]?.id ?? '')
                      setRollbackReason('')
                    }}
                  >
                    Roll back
                  </button>
                ) : null}
                {provider.deployment === 'local' ? (
                  <>
                    {provider.lifecycle === 'active' && provider.enabled ? (
                      <button
                        className="btn"
                        type="button"
                        onClick={() => {
                          setCacheProvider(provider)
                          setCacheAction('prewarm')
                          setCacheReason('')
                          setCacheConfirmation('')
                          setCacheLane('gpu')
                        }}
                      >
                        Prewarm cache
                      </button>
                    ) : null}
                    <button
                      className="btn"
                      type="button"
                      onClick={() => {
                        setCacheProvider(provider)
                        setCacheAction('evict')
                        setCacheReason('')
                        setCacheConfirmation('')
                      }}
                    >
                      Evict cache
                    </button>
                  </>
                ) : null}
                {!['deprecated', 'disabled'].includes(provider.lifecycle) ? (
                  <>
                    <button className="btn" type="button" disabled={lifecycle.isPending} onClick={() => setLifecycleTarget({ provider, value: 'deprecated' })}>Deprecate</button>
                    <button className="btn btn-danger" type="button" disabled={lifecycle.isPending} onClick={() => setLifecycleTarget({ provider, value: 'disabled' })}>Disable</button>
                  </>
                ) : null}
              </div>
            </div>
            <div className="mt-3 flex flex-wrap gap-1.5">
              {provider.capabilities.map((capability) => <span key={capability} className="rounded bg-panel2 px-2 py-1 text-[11px] text-zinc-400">{capability}</span>)}
            </div>
            <dl className="mt-3 grid grid-cols-2 gap-2 text-xs text-zinc-500 sm:grid-cols-4">
              <div><dt>Readiness</dt><dd className="text-zinc-300">{provider.readiness}</dd></div>
              <div><dt>Latency</dt><dd className="text-zinc-300">{provider.latency_ms == null ? '—' : `${provider.latency_ms} ms`}</dd></div>
              <div><dt>Unit cost</dt><dd className="text-zinc-300">{provider.cost_per_unit == null ? '—' : `$${provider.cost_per_unit}`}</dd></div>
              <div><dt>Evaluation</dt><dd className="mono truncate text-zinc-300" title={provider.promoted_evaluation_run_id ?? ''}>{provider.promoted_evaluation_run_id ? provider.promoted_evaluation_run_id.slice(0, 8) : 'not promoted'}</dd></div>
              <div><dt>Retry attempts</dt><dd className="text-zinc-300">{provider.operational_limits.max_attempts}</dd></div>
              <div>
                <dt>Rate ceiling</dt>
                <dd className="text-zinc-300">
                  {provider.operational_limits.rate_limit_requests == null
                    ? 'No ceiling'
                    : `${provider.operational_limits.rate_limit_requests} / ${provider.operational_limits.rate_limit_window_seconds}s`}
                </dd>
              </div>
              <div><dt>Daily budget</dt><dd className="text-zinc-300">{provider.operational_limits.daily_budget == null ? 'No ceiling' : `$${provider.operational_limits.daily_budget}`}</dd></div>
              <div><dt>Monthly budget</dt><dd className="text-zinc-300">{provider.operational_limits.monthly_budget == null ? 'No ceiling' : `$${provider.operational_limits.monthly_budget}`}</dd></div>
            </dl>
            {provider.circuit_open_until ? <p className="mt-3 text-xs text-red-300">Circuit open until {date(provider.circuit_open_until)}</p> : null}
            {limitsEditor === provider.id ? (
              <form
                className="mt-4 rounded-lg border border-edge bg-panel2/40 p-3"
                onSubmit={(event) => {
                  event.preventDefault()
                  saveLimits.mutate({ id: provider.id })
                }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-medium text-zinc-300">
                    Retry, circuit, rate, and budget controls
                  </span>
                  <button
                    type="button"
                    className="text-[11px] text-violet-300 hover:underline"
                    onClick={toggleLimitsJsonMode}
                  >
                    {limitsJsonMode ? 'Edit as fields' : 'Edit as JSON (advanced)'}
                  </button>
                </div>
                {limitsJsonMode || limitsForm == null ? (
                  <textarea
                    id={`limits-${provider.id}`}
                    aria-label="Retry, circuit, rate, and budget controls JSON"
                    className="input mono mt-2 min-h-64 text-[11px]"
                    value={limitsDraft}
                    onChange={(event) => setLimitsDraft(event.target.value)}
                  />
                ) : (
                  <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                    <Field label="Retry attempts (1–10)">
                      <input className="input" type="number" min={1} max={10} step={1} value={limitsForm.max_attempts} onChange={(event) => setLimitsForm({ ...limitsForm, max_attempts: event.target.value })} />
                    </Field>
                    <Field label="Retry backoff start (seconds)">
                      <input className="input" type="number" min={0.1} step="any" value={limitsForm.retry_base_seconds} onChange={(event) => setLimitsForm({ ...limitsForm, retry_base_seconds: event.target.value })} />
                    </Field>
                    <Field label="Retry backoff cap (seconds)">
                      <input className="input" type="number" min={0.1} step="any" value={limitsForm.retry_max_seconds} onChange={(event) => setLimitsForm({ ...limitsForm, retry_max_seconds: event.target.value })} />
                    </Field>
                    <Field label="Circuit opens after (failures)">
                      <input className="input" type="number" min={1} max={100} step={1} value={limitsForm.circuit_failure_threshold} onChange={(event) => setLimitsForm({ ...limitsForm, circuit_failure_threshold: event.target.value })} />
                    </Field>
                    <Field label="Circuit stays open (seconds)">
                      <input className="input" type="number" min={1} step={1} value={limitsForm.circuit_open_seconds} onChange={(event) => setLimitsForm({ ...limitsForm, circuit_open_seconds: event.target.value })} />
                    </Field>
                    <Field label="Rate ceiling (requests, blank = none)">
                      <input className="input" type="number" min={1} step={1} value={limitsForm.rate_limit_requests} onChange={(event) => setLimitsForm({ ...limitsForm, rate_limit_requests: event.target.value })} />
                    </Field>
                    <Field label="Rate window (seconds)">
                      <input className="input" type="number" min={1} step={1} value={limitsForm.rate_limit_window_seconds} onChange={(event) => setLimitsForm({ ...limitsForm, rate_limit_window_seconds: event.target.value })} />
                    </Field>
                    <Field label="Daily budget (USD, blank = none)">
                      <input className="input" type="number" min={0} step="any" value={limitsForm.daily_budget} onChange={(event) => setLimitsForm({ ...limitsForm, daily_budget: event.target.value })} />
                    </Field>
                    <Field label="Monthly budget (USD, blank = none)">
                      <input className="input" type="number" min={0} step="any" value={limitsForm.monthly_budget} onChange={(event) => setLimitsForm({ ...limitsForm, monthly_budget: event.target.value })} />
                    </Field>
                    <div className="sm:col-span-2 xl:col-span-3">
                      <Field label="Retryable error codes (comma-separated)">
                        <input className="input mono" value={limitsForm.retryable_error_codes} onChange={(event) => setLimitsForm({ ...limitsForm, retryable_error_codes: event.target.value })} placeholder="provider_rate_limited, provider_unavailable" />
                      </Field>
                    </div>
                  </div>
                )}
                {saveLimits.error ? <div className="mt-2"><ErrorNote error={saveLimits.error} /></div> : null}
                <div className="mt-3 flex justify-end gap-2">
                  <button type="button" className="btn" onClick={() => setLimitsEditor(null)}>Cancel</button>
                  <button type="submit" className="btn btn-accent" disabled={saveLimits.isPending}>
                    {saveLimits.isPending ? 'Saving…' : 'Save controls'}
                  </button>
                </div>
              </form>
            ) : null}
            {circuitReset === provider.id ? (
              <form
                className="mt-4 rounded-lg border border-amber-400/30 bg-amber-950/20 p-3"
                onSubmit={(event) => {
                  event.preventDefault()
                  resetProviderCircuit.mutate({ id: provider.id, reason: resetReason.trim() })
                }}
              >
                <label className="text-xs font-medium text-amber-200" htmlFor={`reset-${provider.id}`}>
                  Confirm why this provider is safe to probe again
                </label>
                <textarea
                  id={`reset-${provider.id}`}
                  className="input mt-2 min-h-20"
                  value={resetReason}
                  onChange={(event) => setResetReason(event.target.value)}
                  placeholder="Incident reviewed and provider health confirmed"
                />
                {resetProviderCircuit.error ? <div className="mt-2"><ErrorNote error={resetProviderCircuit.error} /></div> : null}
                <div className="mt-3 flex justify-end gap-2">
                  <button type="button" className="btn" onClick={() => setCircuitReset(null)}>Cancel</button>
                  <button type="submit" className="btn btn-accent" disabled={resetReason.trim().length < 3 || resetProviderCircuit.isPending}>
                    {resetProviderCircuit.isPending ? 'Resetting…' : 'Reset circuit'}
                  </button>
                </div>
              </form>
            ) : null}
            {rollbackProvider === provider.id ? (
              <form
                className="mt-4 rounded-lg border border-violet-400/30 bg-violet-950/20 p-3"
                onSubmit={(event) => {
                  event.preventDefault()
                  rollback.mutate({
                    providerId: provider.id,
                    runId: rollbackRun,
                    reason: rollbackReason.trim(),
                  })
                }}
              >
                <label className="text-xs font-medium text-violet-200" htmlFor={`rollback-${provider.id}`}>
                  Previously reviewed passing evaluation
                </label>
                <select
                  id={`rollback-${provider.id}`}
                  className="input mt-2"
                  value={rollbackRun}
                  onChange={(event) => setRollbackRun(event.target.value)}
                >
                  {rollbackCandidates(provider).map((run) => (
                    <option key={run.id} value={run.id}>
                      {run.capability} · {date(run.created_at)} · {run.id.slice(0, 8)}
                    </option>
                  ))}
                </select>
                <textarea
                  className="input mt-2 min-h-20"
                  value={rollbackReason}
                  onChange={(event) => setRollbackReason(event.target.value)}
                  placeholder="Why the current promoted evaluation must be rolled back"
                />
                {rollback.error ? <div className="mt-2"><ErrorNote error={rollback.error} /></div> : null}
                <div className="mt-3 flex justify-end gap-2">
                  <button type="button" className="btn" onClick={() => setRollbackProvider(null)}>Cancel</button>
                  <button type="submit" className="btn btn-accent" disabled={!rollbackRun || rollbackReason.trim().length < 3 || rollback.isPending}>
                    {rollback.isPending ? 'Rolling back…' : 'Roll back evaluation'}
                  </button>
                </div>
              </form>
            ) : null}
            {cacheProvider?.id === provider.id ? (
              <form
                className="mt-4 rounded-lg border border-amber-400/30 bg-amber-950/20 p-3"
                onSubmit={(event) => {
                  event.preventDefault()
                  if (cacheAction === 'prewarm') {
                    prewarmCache.mutate({
                      provider,
                      reason: cacheReason.trim(),
                      confirmation: cacheConfirmation,
                      lane: cacheLane,
                    })
                  } else {
                    evictCache.mutate({
                      provider,
                      reason: cacheReason.trim(),
                      confirmation: cacheConfirmation,
                    })
                  }
                }}
              >
                <p className="text-xs leading-relaxed text-amber-200/80">
                  {cacheAction === 'prewarm'
                    ? 'Queues the evaluated model for loading inside an actual worker and records the resulting process-local cache identity.'
                    : 'Releases this API runtime adapter\u2019s memory/VRAM only. Active routed work blocks eviction.'}
                </p>
                {cacheAction === 'prewarm' ? (
                  <label className="mt-2 block text-xs text-zinc-300">
                    Worker lane
                    <select
                      className="input mt-1"
                      value={cacheLane}
                      onChange={(event) => setCacheLane(event.target.value as 'cpu' | 'gpu')}
                    >
                      <option value="gpu">GPU worker</option>
                      <option value="cpu">CPU worker</option>
                    </select>
                  </label>
                ) : null}
                <textarea
                  className="input mt-2 min-h-20"
                  value={cacheReason}
                  onChange={(event) => setCacheReason(event.target.value)}
                  placeholder={cacheAction === 'prewarm'
                    ? 'Why this evaluated model should be loaded before work arrives'
                    : 'Why runtime cache eviction is required'}
                />
                <input
                  className="input mono mt-2"
                  value={cacheConfirmation}
                  onChange={(event) => setCacheConfirmation(event.target.value)}
                  placeholder={`Type ${cacheAction}-${provider.key}-cache`}
                />
                {(cacheAction === 'prewarm' ? prewarmCache.error : evictCache.error)
                  ? <div className="mt-2"><ErrorNote error={cacheAction === 'prewarm' ? prewarmCache.error : evictCache.error} /></div>
                  : null}
                <div className="mt-3 flex justify-end gap-2">
                  <button type="button" className="btn" onClick={() => setCacheProvider(null)}>Cancel</button>
                  <button
                    type="submit"
                    className="btn btn-accent"
                    disabled={
                      cacheReason.trim().length < 3
                      || cacheConfirmation !== `${cacheAction}-${provider.key}-cache`
                      || (cacheAction === 'prewarm' ? prewarmCache.isPending : evictCache.isPending)
                    }
                  >
                    {cacheAction === 'prewarm'
                      ? (prewarmCache.isPending ? 'Queueing…' : 'Queue worker prewarm')
                      : (evictCache.isPending ? 'Evicting…' : 'Evict runtime cache')}
                  </button>
                </div>
              </form>
            ) : null}
          </article>
        ))}
      </div>
      {!providers.length ? <Empty>No providers are registered.</Empty> : null}
      {sync.isError ? <div className="mt-3"><ErrorNote error={sync.error} /></div> : null}
      {lifecycle.isError ? <div className="mt-3"><ErrorNote error={lifecycle.error} /></div> : null}
      <TextPromptDialog
        open={lifecycleTarget != null}
        title={`${lifecycleTarget?.value === 'disabled' ? 'Disable' : 'Deprecate'} provider?`}
        description={`This stops new routing to ${lifecycleTarget?.provider.name ?? 'this provider'} while preserving evaluations, route decisions, usage, and provenance.`}
        label="Reason"
        initialValue=""
        confirmLabel={lifecycleTarget?.value === 'disabled' ? 'Disable provider' : 'Deprecate provider'}
        onCancel={() => setLifecycleTarget(null)}
        onConfirm={(reason) => {
          if (lifecycleTarget) {
            lifecycle.mutate({
              id: lifecycleTarget.provider.id,
              value: lifecycleTarget.value,
              reason,
            })
          }
        }}
      />
    </section>
  )
}

function EvaluationsView({ providers, datasets, runs, requirements }: {
  providers: ModelProviderOut[]
  datasets: EvaluationDatasetOut[]
  runs: EvaluationRunOut[]
  requirements: EvaluationRequirementOut[]
}) {
  const qc = useQueryClient()
  const [datasetForm, setDatasetForm] = useState({ key: '', version: '1', name: '', capabilities: 'captioning', modalities: 'image, video' })
  const [runForm, setRunForm] = useState({ provider_id: '', dataset_id: '', capability: 'captioning', thresholds: '{"quality_score":{"min":0.9}}', shadow: true })
  const [finalMetrics, setFinalMetrics] = useState<Record<string, string>>({})
  const [finalCohorts, setFinalCohorts] = useState<Record<string, string>>({})
  const [finalCalibration, setFinalCalibration] = useState<Record<string, string>>({})
  const [finalAdversarial, setFinalAdversarial] = useState<Record<string, string>>({})
  const [finalRubrics, setFinalRubrics] = useState<Record<string, string>>({})
  const [shadowTarget, setShadowTarget] = useState<EvaluationRunOut | null>(null)
  const [compareLeft, setCompareLeft] = useState('')
  const [compareRight, setCompareRight] = useState('')
  const createDataset = useMutation({
    mutationFn: () => api.post<EvaluationDatasetOut>('/evaluation-datasets', {
      key: datasetForm.key,
      version: datasetForm.version,
      name: datasetForm.name,
      capabilities: words(datasetForm.capabilities),
      modalities: words(datasetForm.modalities),
      provenance: { registered_from: 'model_providers_ui' },
    }),
    onSuccess: () => { setDatasetForm({ ...datasetForm, key: '', name: '' }); invalidate(qc) },
  })
  const createRun = useMutation({
    mutationFn: () => api.post<EvaluationRunOut>('/evaluation-runs', {
      provider_id: runForm.provider_id,
      dataset_id: runForm.dataset_id,
      capability: runForm.capability,
      thresholds: json(runForm.thresholds, 'Thresholds'),
      lineage: { initiated_from: 'model_providers_ui' },
      shadow: runForm.shadow,
    }),
    onSuccess: () => invalidate(qc),
  })
  const finalize = useMutation({
    mutationFn: ({ id, metrics }: { id: string; metrics: string }) =>
      api.post<EvaluationRunOut>(`/evaluation-runs/${id}/finalize`, {
        metrics: json(metrics, 'Metrics'),
        cohort_metrics: json(finalCohorts[id] ?? '{}', 'Cohort metrics'),
        calibration: json(finalCalibration[id] ?? '{}', 'Calibration'),
        adversarial_tests: JSON.parse(finalAdversarial[id] ?? '[]') as unknown[],
        human_rubric: json(finalRubrics[id] ?? '{}', 'Human rubric'),
      }),
    onSuccess: () => invalidate(qc),
  })
  const promote = useMutation({
    mutationFn: ({ providerId, runId }: { providerId: string; runId: string }) =>
      api.post<ModelProviderOut>(`/model-providers/${providerId}/promote`, { evaluation_run_id: runId }),
    onSuccess: () => invalidate(qc),
  })
  const graduateShadow = useMutation({
    mutationFn: ({ runId, reason }: { runId: string; reason: string }) =>
      api.post<EvaluationRunOut>(`/evaluation-runs/${runId}/graduate-shadow`, { reason }),
    onSuccess: () => {
      setShadowTarget(null)
      invalidate(qc)
    },
  })
  const compare = useMutation({
    mutationFn: () =>
      api.get<EvaluationComparisonOut>(
        `/evaluation-runs/compare?left_id=${compareLeft}&right_id=${compareRight}`,
      ),
  })
  const providerName = (id: string) => providers.find((row) => row.id === id)?.name ?? id.slice(0, 8)
  const datasetName = (id: string) => {
    const row = datasets.find((item) => item.id === id)
    return row ? `${row.key}@${row.version}` : id.slice(0, 8)
  }
  const selectedRequirement = requirements.find((row) => row.capability === runForm.capability)

  return (
    <div className="space-y-5">
      <section>
        <SectionTitle>Evaluation datasets</SectionTitle>
        <form className="card grid gap-3 p-4 md:grid-cols-2 xl:grid-cols-5" onSubmit={(e) => { e.preventDefault(); createDataset.mutate() }}>
          <Field label="Dataset key"><input className="input" required value={datasetForm.key} onChange={(e) => setDatasetForm({ ...datasetForm, key: e.target.value })} /></Field>
          <Field label="Version"><input className="input" required value={datasetForm.version} onChange={(e) => setDatasetForm({ ...datasetForm, version: e.target.value })} /></Field>
          <Field label="Name"><input className="input" required value={datasetForm.name} onChange={(e) => setDatasetForm({ ...datasetForm, name: e.target.value })} /></Field>
          <Field label="Capabilities"><input className="input" value={datasetForm.capabilities} onChange={(e) => setDatasetForm({ ...datasetForm, capabilities: e.target.value })} /></Field>
          <Field label="Modalities"><input className="input" value={datasetForm.modalities} onChange={(e) => setDatasetForm({ ...datasetForm, modalities: e.target.value })} /></Field>
          <button className="btn btn-accent w-fit" disabled={createDataset.isPending}>Register version</button>
        </form>
        <div className="mt-2 flex flex-wrap gap-2">
          {datasets.map((dataset) => <span key={dataset.id} className="rounded border border-edge bg-panel px-2 py-1 text-xs text-zinc-400">{dataset.key}@{dataset.version} · {dataset.capabilities.join(', ')}</span>)}
        </div>
        {createDataset.isError ? <div className="mt-2"><ErrorNote error={createDataset.error} /></div> : null}
      </section>
      <section>
        <SectionTitle>Run evaluation</SectionTitle>
        <form className="card grid gap-3 p-4 md:grid-cols-2 xl:grid-cols-4" onSubmit={(e) => { e.preventDefault(); createRun.mutate() }}>
          <Field label="Provider"><select className="input" required value={runForm.provider_id} onChange={(e) => setRunForm({ ...runForm, provider_id: e.target.value })}><option value="">Choose provider</option>{providers.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></Field>
          <Field label="Dataset"><select className="input" required value={runForm.dataset_id} onChange={(e) => setRunForm({ ...runForm, dataset_id: e.target.value })}><option value="">Choose dataset</option>{datasets.map((row) => <option key={row.id} value={row.id}>{row.key}@{row.version}</option>)}</select></Field>
          <Field label="Capability"><select className="input" value={runForm.capability} onChange={(e) => setRunForm({ ...runForm, capability: e.target.value })}>{CAPABILITIES.map((value) => <option key={value}>{value}</option>)}</select></Field>
          <Field label="Thresholds JSON"><input className="input mono" value={runForm.thresholds} onChange={(e) => setRunForm({ ...runForm, thresholds: e.target.value })} /></Field>
          <label className="flex items-center gap-2 text-xs text-zinc-300">
            <input
              type="checkbox"
              checked={runForm.shadow}
              onChange={(event) => setRunForm({ ...runForm, shadow: event.target.checked })}
            />
            Run in shadow mode before promotion
          </label>
          <button className="btn btn-accent w-fit" disabled={createRun.isPending}>Start evaluation</button>
        </form>
        {selectedRequirement ? (
          <div className="card mt-3 p-4 text-xs text-zinc-400">
            <div className="font-medium text-zinc-200">{selectedRequirement.description}</div>
            <div className="mt-2"><span className="text-zinc-500">Required metrics:</span> {selectedRequirement.required_metrics.join(', ')}</div>
            <div className="mt-1"><span className="text-zinc-500">Cohorts:</span> {selectedRequirement.required_cohort_dimensions.join(', ') || 'none'}</div>
            <div className="mt-1"><span className="text-zinc-500">Risk suites:</span> {selectedRequirement.required_adversarial_categories.join(', ') || 'none'}</div>
            {selectedRequirement.requires_calibration ? <div className="mt-1 text-amber-300">Calibrated operating-threshold evidence is required.</div> : null}
            {selectedRequirement.required_human_rubric_dimensions.length ? <div className="mt-1"><span className="text-zinc-500">Human rubric:</span> {selectedRequirement.required_human_rubric_dimensions.join(', ')} ({selectedRequirement.minimum_human_reviewers}+ reviewers)</div> : null}
          </div>
        ) : null}
        {createRun.isError ? <div className="mt-2"><ErrorNote error={createRun.error} /></div> : null}
      </section>
      <section>
        <SectionTitle>Side-by-side comparison</SectionTitle>
        <div className="card grid gap-3 p-4 md:grid-cols-[1fr_1fr_auto]">
          <Field label="Left run">
            <select className="input" value={compareLeft} onChange={(event) => setCompareLeft(event.target.value)}>
              <option value="">Choose finalized run</option>
              {runs.filter((run) => ['passed', 'failed'].includes(run.status)).map((run) => (
                <option key={run.id} value={run.id}>{providerName(run.provider_id)} · {run.capability} · {run.id.slice(0, 8)}</option>
              ))}
            </select>
          </Field>
          <Field label="Right run">
            <select className="input" value={compareRight} onChange={(event) => setCompareRight(event.target.value)}>
              <option value="">Choose finalized run</option>
              {runs.filter((run) => ['passed', 'failed'].includes(run.status)).map((run) => (
                <option key={run.id} value={run.id}>{providerName(run.provider_id)} · {run.capability} · {run.id.slice(0, 8)}</option>
              ))}
            </select>
          </Field>
          <button
            className="btn btn-accent self-end"
            type="button"
            disabled={!compareLeft || !compareRight || compareLeft === compareRight || compare.isPending}
            onClick={() => compare.mutate()}
          >
            Compare
          </button>
        </div>
        {compare.data ? (
          <div className="card mt-3 overflow-x-auto p-4">
            <table className="w-full text-left text-xs">
              <thead className="text-zinc-500">
                <tr><th className="pb-2">Metric</th><th>Left</th><th>Right</th><th>Delta</th><th>Preferred</th></tr>
              </thead>
              <tbody>
                {compare.data.metrics.map((metric) => (
                  <tr key={metric.metric} className="border-t border-edge">
                    <td className="py-2 font-medium text-zinc-300">{metric.metric}</td>
                    <td>{metric.left ?? '—'}</td>
                    <td>{metric.right ?? '—'}</td>
                    <td>{metric.delta ?? '—'}</td>
                    <td className="capitalize text-violet-300">{metric.preferred}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {compare.data.warnings.map((warning) => <p key={warning} className="mt-2 text-xs text-amber-300">{warning}</p>)}
          </div>
        ) : null}
        {compare.error ? <div className="mt-2"><ErrorNote error={compare.error} /></div> : null}
      </section>
      <section>
        <SectionTitle>Versioned runs</SectionTitle>
        <div className="space-y-2">
          {runs.map((run) => {
            const promoted = providers.find((row) => row.id === run.provider_id)?.promoted_evaluation_run_id === run.id
            return (
              <article key={run.id} className="card p-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-medium text-zinc-200">{providerName(run.provider_id)}</span>
                      <span className={`rounded border px-1.5 py-0.5 text-[10px] uppercase ${badge(run.status === 'passed' ? 'green' : run.status === 'failed' ? 'red' : 'amber')}`}>{run.status}</span>
                      {promoted ? <span className={`rounded border px-1.5 py-0.5 text-[10px] uppercase ${badge('green')}`}>promoted</span> : null}
                      {run.shadow ? <span className={`rounded border px-1.5 py-0.5 text-[10px] uppercase ${badge('neutral')}`}>shadow</span> : null}
                      <span className={`rounded border px-1.5 py-0.5 text-[10px] uppercase ${badge(run.evidence_status === 'complete' || run.evidence_status === 'conformance' ? 'green' : run.evidence_status === 'incomplete' ? 'red' : 'amber')}`}>evidence {run.evidence_status}</span>
                    </div>
                    <div className="mt-1 text-xs text-zinc-500">{run.capability} · {datasetName(run.dataset_id)} · {date(run.created_at)}</div>
                  </div>
                  <div className="flex gap-2">
                    {run.status === 'passed' && run.shadow ? (
                      <button className="btn" type="button" disabled={graduateShadow.isPending} onClick={() => setShadowTarget(run)}>Graduate shadow</button>
                    ) : null}
                    {run.status === 'passed' && !run.shadow && !promoted && run.lineage.graduated_from_shadow_run_id ? (
                      <button className="btn btn-accent" disabled={promote.isPending} onClick={() => promote.mutate({ providerId: run.provider_id, runId: run.id })}>Promote</button>
                    ) : null}
                  </div>
                </div>
                {run.status === 'running' ? (
                  <form className="mt-3 grid gap-2 md:grid-cols-2" onSubmit={(e) => { e.preventDefault(); finalize.mutate({ id: run.id, metrics: finalMetrics[run.id] ?? '{}' }) }}>
                    <Field label="Metrics JSON"><textarea className="input mono min-h-24" value={finalMetrics[run.id] ?? '{}'} onChange={(e) => setFinalMetrics({ ...finalMetrics, [run.id]: e.target.value })} placeholder='{"quality_score":0.95,"latency_ms_p95":500}' /></Field>
                    <Field label="Cohort metrics JSON"><textarea className="input mono min-h-24" value={finalCohorts[run.id] ?? '{}'} onChange={(e) => setFinalCohorts({ ...finalCohorts, [run.id]: e.target.value })} placeholder='{"content_condition":{"studio":{"quality_score":0.95}}}' /></Field>
                    <Field label="Calibration JSON"><textarea className="input mono min-h-24" value={finalCalibration[run.id] ?? '{}'} onChange={(e) => setFinalCalibration({ ...finalCalibration, [run.id]: e.target.value })} placeholder='{"method":"isotonic","operating_threshold":0.84}' /></Field>
                    <Field label="Adversarial tests JSON array"><textarea className="input mono min-h-24" value={finalAdversarial[run.id] ?? '[]'} onChange={(e) => setFinalAdversarial({ ...finalAdversarial, [run.id]: e.target.value })} placeholder='[{"category":"bias","suite":"suite","version":"1","samples":100,"passed":true}]' /></Field>
                    <Field label="Human rubric JSON"><textarea className="input mono min-h-24" value={finalRubrics[run.id] ?? '{}'} onChange={(e) => setFinalRubrics({ ...finalRubrics, [run.id]: e.target.value })} placeholder='{"reviewers":2,"dimensions":{"quality":4.5}}' /></Field>
                    <button className="btn btn-accent self-end justify-self-start" disabled={finalize.isPending}>Review and finalize evidence</button>
                  </form>
                ) : (
                  <div className="mt-3 text-[11px] text-zinc-500">
                    <pre className="overflow-x-auto">{JSON.stringify(run.metrics)}</pre>
                    {run.evidence_failures.map((failure) => <div key={failure} className="mt-1 text-red-300">{failure}</div>)}
                    {run.evidence_warnings.map((warning) => <div key={warning} className="mt-1 text-amber-300">{warning}</div>)}
                  </div>
                )}
              </article>
            )
          })}
          {!runs.length ? <Empty>No evaluation runs yet.</Empty> : null}
        </div>
        {finalize.isError ? <div className="mt-2"><ErrorNote error={finalize.error} /></div> : null}
        {promote.isError ? <div className="mt-2"><ErrorNote error={promote.error} /></div> : null}
        {graduateShadow.isError ? <div className="mt-2"><ErrorNote error={graduateShadow.error} /></div> : null}
      </section>
      <TextPromptDialog
        open={shadowTarget != null}
        title="Graduate passing shadow evaluation?"
        description="This creates a separate immutable, promotion-eligible run linked to the reviewed shadow evidence. It does not enable the provider."
        label="Graduation reason"
        initialValue=""
        confirmLabel="Graduate shadow"
        onCancel={() => setShadowTarget(null)}
        onConfirm={(reason) => {
          if (shadowTarget) graduateShadow.mutate({ runId: shadowTarget.id, reason })
        }}
      />
    </div>
  )
}

function RoutingView({ providers, policies, decisions, usage }: {
  providers: ModelProviderOut[]
  policies: RoutingPolicyOut[]
  decisions: RouteDecisionOut[]
  usage: ProviderUsageOut[]
}) {
  const qc = useQueryClient()
  const [policy, setPolicy] = useState({ name: '', capability: 'asr', mode: 'preferred' as RoutingMode, preferred_provider_id: '', constraints: '{}' })
  const [simulation, setSimulation] = useState({ capability: 'asr', localOnly: false, external: true })
  const createPolicy = useMutation({
    mutationFn: () => api.post<RoutingPolicyOut>('/routing-policies', {
      name: policy.name,
      capability: policy.capability,
      mode: policy.mode,
      preferred_provider_id: policy.preferred_provider_id || null,
      constraints: json(policy.constraints, 'Constraints'),
    }),
    onSuccess: () => { setPolicy({ ...policy, name: '' }); invalidate(qc) },
  })
  const deactivate = useMutation({
    mutationFn: (id: string) => api.patch<RoutingPolicyOut>(`/routing-policies/${id}`, { active: false }),
    onSuccess: () => invalidate(qc),
  })
  const simulate = useMutation({
    mutationFn: () => api.post<RouteSimulationOut>('/routes/simulate', {
      capability: simulation.capability,
      context: {
        privacy_mode: simulation.localOnly ? 'local_only' : 'standard',
        external_processing_allowed: simulation.external,
      },
      persist: true,
    }),
    onSuccess: () => invalidate(qc),
  })
  const providerById = useMemo(() => new Map(providers.map((row) => [row.id, row])), [providers])

  return (
    <div className="space-y-5">
      <section>
        <SectionTitle>Routing policies</SectionTitle>
        <form className="card grid gap-3 p-4 md:grid-cols-2 xl:grid-cols-5" onSubmit={(e) => { e.preventDefault(); createPolicy.mutate() }}>
          <Field label="Policy name"><input className="input" required value={policy.name} onChange={(e) => setPolicy({ ...policy, name: e.target.value })} /></Field>
          <Field label="Capability"><select className="input" value={policy.capability} onChange={(e) => setPolicy({ ...policy, capability: e.target.value })}>{CAPABILITIES.map((value) => <option key={value}>{value}</option>)}</select></Field>
          <Field label="Mode"><select className="input" value={policy.mode} onChange={(e) => setPolicy({ ...policy, mode: e.target.value as RoutingMode })}><option value="preferred">Preferred</option><option value="ordered_fallback">Ordered fallback</option><option value="local_only">Local only</option></select></Field>
          <Field label="Preferred provider"><select className="input" value={policy.preferred_provider_id} onChange={(e) => setPolicy({ ...policy, preferred_provider_id: e.target.value })}><option value="">Automatic</option>{providers.filter((row) => row.capabilities.includes(policy.capability)).map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></Field>
          <Field label="Constraints JSON"><input className="input mono" value={policy.constraints} onChange={(e) => setPolicy({ ...policy, constraints: e.target.value })} /></Field>
          <button className="btn btn-accent w-fit" disabled={createPolicy.isPending}>Create policy</button>
        </form>
        <div className="mt-3 grid gap-2 lg:grid-cols-2">
          {policies.map((row) => (
            <div key={row.id} className={`card flex items-center justify-between gap-3 p-3 ${row.active ? '' : 'opacity-60'}`}>
              <div><div className="text-sm font-medium text-zinc-200">{row.name}</div><div className="text-xs text-zinc-500">{row.capability} · {row.mode} · {row.project_id ? 'project' : 'workspace'}</div></div>
              {row.active ? <button className="btn" disabled={deactivate.isPending} onClick={() => deactivate.mutate(row.id)}>Deactivate</button> : <span className="text-xs text-zinc-600">inactive</span>}
            </div>
          ))}
        </div>
        {createPolicy.isError ? <div className="mt-2"><ErrorNote error={createPolicy.error} /></div> : null}
      </section>
      <section>
        <SectionTitle>Route simulator</SectionTitle>
        <form className="card p-4" onSubmit={(e) => { e.preventDefault(); simulate.mutate() }}>
          <div className="flex flex-wrap items-end gap-4">
            <Field label="Capability"><select className="input min-w-48" value={simulation.capability} onChange={(e) => setSimulation({ ...simulation, capability: e.target.value })}>{CAPABILITIES.map((value) => <option key={value}>{value}</option>)}</select></Field>
            <label className="flex items-center gap-2 pb-2 text-sm text-zinc-400"><input type="checkbox" checked={simulation.localOnly} onChange={(e) => setSimulation({ ...simulation, localOnly: e.target.checked })} />Local-only privacy</label>
            <label className="flex items-center gap-2 pb-2 text-sm text-zinc-400"><input type="checkbox" checked={simulation.external} onChange={(e) => setSimulation({ ...simulation, external: e.target.checked })} />Allow external processing</label>
            <button className="btn btn-accent" disabled={simulate.isPending}>Simulate and record</button>
          </div>
          {simulate.data ? (
            <div className="mt-4 border-t border-edge pt-4">
              <div className="text-sm text-zinc-300">Selected: <strong>{simulate.data.selected_provider?.name ?? 'No eligible provider'}</strong></div>
              <div className="mt-2 space-y-1">
                {simulate.data.decision.candidates.map((candidate) => (
                  <div key={candidate.provider_id} className="flex flex-wrap items-center justify-between gap-2 rounded bg-ink/60 px-3 py-2 text-xs">
                    <span className={candidate.eligible ? 'text-emerald-300' : 'text-zinc-400'}>{candidate.provider_key}</span>
                    <span className="text-zinc-600">{candidate.eligible ? 'eligible' : candidate.reasons.join(', ')}</span>
                  </div>
                ))}
              </div>
            </div>
          ) : null}
          {simulate.isError ? <div className="mt-3"><ErrorNote error={simulate.error} /></div> : null}
        </form>
      </section>
      <section className="grid gap-5 xl:grid-cols-2">
        <div>
          <SectionTitle>Usage, cost and reliability</SectionTitle>
          <div className="card overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-edge text-zinc-600"><tr><th className="p-3">Provider</th><th>Task</th><th>Requests</th><th>Failures</th><th>Cost</th><th>Avg latency</th></tr></thead>
              <tbody>{usage.map((row) => <tr key={`${row.provider_key}:${row.capability}`} className="border-b border-edge/60 last:border-0"><td className="p-3 text-zinc-300">{row.provider_key}</td><td>{row.capability}</td><td>{row.requests}</td><td className={row.failures ? 'text-red-300' : ''}>{row.failures}</td><td>${row.cost.toFixed(4)}</td><td>{row.average_latency_ms == null ? '—' : `${Math.round(row.average_latency_ms)} ms`}</td></tr>)}</tbody>
            </table>
            {!usage.length ? <div className="p-4 text-sm text-zinc-600">Usage appears after routed jobs run.</div> : null}
          </div>
        </div>
        <div>
          <SectionTitle>Recent decisions</SectionTitle>
          <div className="space-y-2">
            {decisions.slice(0, 12).map((row) => (
              <div key={row.id} className="card p-3">
                <div className="flex items-center justify-between gap-2 text-xs"><span className="font-medium text-zinc-300">{row.capability}</span><span className="text-zinc-600">{date(row.created_at)}</span></div>
                <div className="mt-1 text-xs text-zinc-500">{row.selected_provider_id ? providerById.get(row.selected_provider_id)?.name ?? row.selected_provider_id.slice(0, 8) : 'No eligible provider'} · {row.mode}</div>
                <div className="mono mt-1 truncate text-[10px] text-zinc-700" title={row.context_hash}>{row.context_hash}</div>
              </div>
            ))}
            {!decisions.length ? <Empty>No route decisions recorded.</Empty> : null}
          </div>
        </div>
      </section>
    </div>
  )
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="block text-xs text-zinc-500"><span className="mb-1 block">{label}</span>{children}</label>
}
