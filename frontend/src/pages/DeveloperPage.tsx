import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type {
  ApiTokenCreated,
  ApiTokenOut,
  ApiTokenScope,
  ServiceAccountOut,
  WebhookDeliveryOut,
  WebhookEndpointCreated,
  WebhookEndpointOut,
  WebhookEventType,
} from '../lib/api'
import { ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { ConfirmDialog } from '../components/Dialog'
import { currentLocale } from '../lib/locale'

const DEFAULT_SCOPES: ApiTokenScope[] = [
  'projects:read',
  'projects:write',
  'media:read',
  'media:write',
  'processing:write',
  'rendering:write',
  'identities:read',
  'identities:review',
  'identities:admin',
  'audit:read',
  'audit:admin',
  'storage:read',
  'storage:admin',
  'models:read',
  'models:admin',
  'automation:read',
  'automation:write',
]

const WEBHOOK_EVENTS: WebhookEventType[] = [
  '*',
  'asset',
  'delivery',
  'face_replacement',
  'identity',
  'job',
  'media',
  'render',
  'review',
  'revision',
  'speakers',
  'timeline',
  'voice_lab',
  'workflow',
]

const SCOPE_DESCRIPTIONS: Record<ApiTokenScope, string> = {
  'projects:read': 'List and read projects',
  'projects:write': 'Create, rename and delete projects',
  'media:read': 'Read media, segments and assets',
  'media:write': 'Upload and modify media',
  'processing:write': 'Queue processing jobs',
  'rendering:write': 'Queue renders and deliveries',
  'identities:read': 'Read people and appearances',
  'identities:review': 'Confirm or reject identity matches',
  'identities:admin': 'Merge, split and manage people',
  'audit:read': 'Read audit events',
  'audit:admin': 'Manage audit configuration',
  'storage:read': 'Read storage state',
  'storage:admin': 'Manage storage backends',
  'models:read': 'Read provider and routing state',
  'models:admin': 'Manage providers and routing',
  'automation:read': 'Read recipes and schedules',
  'automation:write': 'Create and run recipes and schedules',
}

const WEBHOOK_EVENT_DESCRIPTIONS: Record<WebhookEventType, string> = {
  '*': 'Every event type',
  asset: 'Files and derived assets',
  delivery: 'Webhook delivery results',
  face_replacement: 'Face replacement requests',
  identity: 'People and identity changes',
  job: 'Processing job lifecycle',
  media: 'Media ingest and changes',
  render: 'Render lifecycle',
  review: 'Review tasks and comments',
  revision: 'Editor and transcript revisions',
  speakers: 'Speaker and voice changes',
  timeline: 'Timeline edits',
  voice_lab: 'Voice Lab runs',
  workflow: 'Automation runs',
}

function describeScope(scope: ApiTokenScope): string {
  return SCOPE_DESCRIPTIONS[scope] ?? scope.replace(/[:_]/g, ' ')
}

function describeEventType(eventType: WebhookEventType): string {
  return WEBHOOK_EVENT_DESCRIPTIONS[eventType] ?? eventType.replace(/_/g, ' ')
}

export function DeveloperPage() {
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [serviceAccountId, setServiceAccountId] = useState('')
  const [selectedScopes, setSelectedScopes] = useState<ApiTokenScope[]>([])
  const [revealed, setRevealed] = useState<string | null>(null)
  const [revokeTarget, setRevokeTarget] = useState<ApiTokenOut | null>(null)
  const [deactivateTarget, setDeactivateTarget] = useState<ServiceAccountOut | null>(null)
  const [accountName, setAccountName] = useState('')
  const [accountSlug, setAccountSlug] = useState('')
  const [accountRole, setAccountRole] = useState<'member' | 'admin'>('member')
  const [webhookName, setWebhookName] = useState('')
  const [webhookUrl, setWebhookUrl] = useState('')
  const [webhookEvents, setWebhookEvents] = useState<WebhookEventType[]>([
    'job',
    'media',
    'review',
  ])
  const [webhookSecret, setWebhookSecret] = useState<string | null>(null)
  const origin = window.location.origin
  const tokens = useQuery({
    queryKey: ['api-tokens'],
    queryFn: () => api.get<ApiTokenOut[]>('/developer/tokens'),
  })
  const serviceAccounts = useQuery({
    queryKey: ['service-accounts'],
    queryFn: () => api.get<ServiceAccountOut[]>('/developer/service-accounts'),
  })
  const webhooks = useQuery({
    queryKey: ['webhooks'],
    queryFn: () => api.get<WebhookEndpointOut[]>('/developer/webhooks'),
  })
  const webhookDeliveries = useQuery({
    queryKey: ['webhook-deliveries'],
    queryFn: () => api.get<WebhookDeliveryOut[]>('/developer/webhook-deliveries?limit=50'),
    refetchInterval: 10_000,
  })
  const createAccount = useMutation({
    mutationFn: () => api.post<ServiceAccountOut>('/developer/service-accounts', {
      name: accountName.trim(),
      slug: accountSlug.trim(),
      description: '',
      role: accountRole,
    }),
    onSuccess: (account) => {
      setAccountName('')
      setAccountSlug('')
      setServiceAccountId(account.id)
      void queryClient.invalidateQueries({ queryKey: ['service-accounts'] })
    },
  })
  const updateAccount = useMutation({
    mutationFn: ({ id, is_active }: { id: string; is_active: boolean }) => api.patch<ServiceAccountOut>(
      `/developer/service-accounts/${id}`,
      { is_active },
    ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['service-accounts'] })
      void queryClient.invalidateQueries({ queryKey: ['api-tokens'] })
    },
  })
  const create = useMutation({
    mutationFn: () => api.post<ApiTokenCreated>('/developer/tokens', {
      name: name.trim(),
      scopes: selectedScopes,
      service_account_id: serviceAccountId || null,
    }),
    onSuccess: (token) => {
      setName('')
      setRevealed(token.token)
      void queryClient.invalidateQueries({ queryKey: ['api-tokens'] })
    },
  })
  const revoke = useMutation({
    mutationFn: (id: string) => api.del<void>(`/developer/tokens/${id}`),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['api-tokens'] }),
  })
  const createWebhook = useMutation({
    mutationFn: () => api.post<WebhookEndpointCreated>('/developer/webhooks', {
      name: webhookName.trim(),
      url: webhookUrl.trim(),
      event_types: webhookEvents,
    }),
    onSuccess: (endpoint) => {
      setWebhookName('')
      setWebhookUrl('')
      setWebhookSecret(endpoint.secret)
      void queryClient.invalidateQueries({ queryKey: ['webhooks'] })
    },
  })
  const updateWebhook = useMutation({
    mutationFn: ({ id, is_active }: { id: string; is_active: boolean }) => api.patch<WebhookEndpointOut>(
      `/developer/webhooks/${id}`,
      { is_active },
    ),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['webhooks'] }),
  })
  const rotateWebhook = useMutation({
    mutationFn: (id: string) => api.post<WebhookEndpointCreated>(
      `/developer/webhooks/${id}/rotate-secret`,
      {},
    ),
    onSuccess: (endpoint) => {
      setWebhookSecret(endpoint.secret)
      void queryClient.invalidateQueries({ queryKey: ['webhooks'] })
    },
  })
  const replayWebhook = useMutation({
    mutationFn: (id: string) => api.post<WebhookDeliveryOut>(
      `/developer/webhook-deliveries/${id}/replay`,
      {},
    ),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['webhook-deliveries'] }),
  })

  const copy = (value: string) => void navigator.clipboard.writeText(value)

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader title="Developer & API" sub="API schema, access tokens, and the MCP interface for autonomous project management." />

      <section className="mb-8">
        <SectionTitle>API documentation</SectionTitle>
        <div className="card flex flex-wrap items-center justify-between gap-4 p-4">
          <div>
            <div className="text-sm font-medium text-zinc-200">Studio REST API</div>
            <p className="mt-1 text-xs text-zinc-500">Interactive Swagger documentation and the complete exportable OpenAPI 3 schema.</p>
          </div>
          <div className="flex gap-2">
            <a className="btn" href="/docs" target="_blank" rel="noreferrer">Open API docs</a>
            <a className="btn btn-accent" href="/openapi.json" download="studio-v4-openapi.json">Export schema</a>
          </div>
        </div>
      </section>

      <section className="mb-8">
        <SectionTitle>Service accounts</SectionTitle>
        <div className="card p-4">
          <form
            className="grid gap-2 md:grid-cols-[minmax(0,1fr)_220px_150px_auto]"
            onSubmit={(event) => {
              event.preventDefault()
              if (accountName.trim() && accountSlug.trim()) createAccount.mutate()
            }}
          >
            <input
              className="input"
              aria-label="Automation principal name"
              maxLength={120}
              placeholder="Automation principal name"
              value={accountName}
              onChange={(event) => {
                const value = event.target.value
                setAccountName(value)
                if (!accountSlug) {
                  setAccountSlug(value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, ''))
                }
              }}
            />
            <input className="input" aria-label="Automation principal stable slug" maxLength={80} pattern="[a-z0-9]+(?:-[a-z0-9]+)*" placeholder="stable-slug" value={accountSlug} onChange={(event) => setAccountSlug(event.target.value)} />
            <select className="input" aria-label="Automation principal role" value={accountRole} onChange={(event) => setAccountRole(event.target.value as 'member' | 'admin')}>
              <option value="member">Member role</option>
              <option value="admin">Admin role</option>
            </select>
            <button className="btn btn-accent" disabled={!accountName.trim() || accountSlug.length < 2 || createAccount.isPending} type="submit">Create principal</button>
          </form>
          <p className="mt-2 text-[11px] text-zinc-500">Service accounts cannot sign in interactively. Deactivation immediately revokes every token they own.</p>
          {createAccount.isError ? <div className="mt-3"><ErrorNote error={createAccount.error} /></div> : null}
        </div>
        <div className="mt-3 space-y-2">
          {serviceAccounts.isLoading ? <Loading /> : serviceAccounts.isError ? <ErrorNote error={serviceAccounts.error} /> : (serviceAccounts.data ?? []).map((account) => (
            <div className="card flex flex-wrap items-center justify-between gap-3 px-4 py-3" key={account.id}>
              <div>
                <div className="text-sm font-medium text-zinc-200">{account.name} <code className="ml-2 text-xs text-zinc-500">{account.slug}</code></div>
                <div className="mt-1 text-[11px] text-zinc-500">{account.role} · {account.last_used_at ? `last used ${new Date(account.last_used_at).toLocaleString(currentLocale())}` : 'never used'}</div>
              </div>
              <button
                className={account.is_active ? 'btn btn-danger' : 'btn'}
                disabled={updateAccount.isPending}
                type="button"
                onClick={() => {
                  if (account.is_active) setDeactivateTarget(account)
                  else updateAccount.mutate({ id: account.id, is_active: true })
                }}
              >
                {account.is_active ? 'Deactivate and revoke' : 'Reactivate'}
              </button>
            </div>
          ))}
        </div>
      </section>

      <section className="mb-8">
        <SectionTitle>API tokens</SectionTitle>
        <div className="card p-4">
          <form className="flex flex-wrap gap-2" onSubmit={(event) => { event.preventDefault(); if (name.trim() && selectedScopes.length) create.mutate() }}>
            <input className="input min-w-64 flex-1" aria-label="API token name" value={name} onChange={(event) => setName(event.target.value)} placeholder="Token name, e.g. Project agent" maxLength={120} />
            <select className="input min-w-60" aria-label="API token owner" value={serviceAccountId} onChange={(event) => setServiceAccountId(event.target.value)}>
              <option value="">Personal administrator token</option>
              {(serviceAccounts.data ?? []).filter((account) => account.is_active).map((account) => (
                <option key={account.id} value={account.id}>Service: {account.name}</option>
              ))}
            </select>
            <button className="btn btn-accent" type="submit" disabled={!name.trim() || !selectedScopes.length || create.isPending}>{create.isPending ? 'Creating…' : 'Create token'}</button>
          </form>
          <div className="mt-4 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            {DEFAULT_SCOPES.map((scope) => (
              <label className="flex items-start gap-2 text-xs text-zinc-400" key={scope}>
                <input
                  className="mt-0.5"
                  checked={selectedScopes.includes(scope)}
                  type="checkbox"
                  onChange={(event) => setSelectedScopes((current) => (
                    event.target.checked
                      ? [...current, scope]
                      : current.filter((value) => value !== scope)
                  ))}
                />
                <span className="min-w-0">
                  <code>{scope}</code>
                  <span className="mt-0.5 block text-[11px] leading-snug text-zinc-500">{describeScope(scope)}</span>
                </span>
              </label>
            ))}
          </div>
          <p className="mt-3 text-[11px] text-zinc-500">Select only the scopes this client needs. Tokens cannot manage users, provider keys, service accounts, or other tokens.</p>
          {create.isError ? <div className="mt-3"><ErrorNote error={create.error} /></div> : null}
        </div>

        {revealed ? (
          <div className="mt-3 rounded-lg border border-amber-400/30 bg-amber-400/5 p-4">
            <div className="text-sm font-medium text-amber-200">Copy this token now—it will not be shown again.</div>
            <div className="mt-3 flex gap-2">
              <code className="min-w-0 flex-1 overflow-x-auto rounded-md border border-edge bg-ink px-3 py-2 text-xs text-zinc-300">{revealed}</code>
              <button className="btn" type="button" onClick={() => copy(revealed)}>Copy</button>
              <button className="btn" type="button" onClick={() => setRevealed(null)}>Done</button>
            </div>
          </div>
        ) : null}

        <div className="mt-3 space-y-2">
          {tokens.isLoading ? <Loading /> : tokens.isError ? <ErrorNote error={tokens.error} /> : (tokens.data ?? []).length === 0 ? (
            <div className="card p-4 text-sm text-zinc-500">No API tokens have been created.</div>
          ) : (tokens.data ?? []).map((token) => (
            <div key={token.id} className="card flex flex-wrap items-center justify-between gap-3 px-4 py-3">
              <div>
                <div className="text-sm font-medium text-zinc-200">{token.name} <code className="ml-2 text-xs text-zinc-500">{token.token_prefix}…</code></div>
                <div className="mt-1 text-[10px] uppercase tracking-wide text-violet-300">
                  {token.service_account_id
                    ? `service ${serviceAccounts.data?.find((account) => account.id === token.service_account_id)?.slug ?? token.service_account_id}`
                    : 'personal administrator'}
                </div>
                <div className="mt-1 text-[11px] text-zinc-500">{token.scopes.join(' · ')} · {token.last_used_at ? `last used ${new Date(token.last_used_at).toLocaleString(currentLocale())}` : 'never used'}</div>
              </div>
              {token.revoked_at ? <span className="text-xs text-red-300">Revoked</span> : <button className="btn btn-danger" type="button" disabled={revoke.isPending} onClick={() => setRevokeTarget(token)}>Revoke</button>}
            </div>
          ))}
        </div>
      </section>

      <section className="mb-8">
        <SectionTitle>Signed webhooks</SectionTitle>
        <div className="card p-4">
          <form
            className="grid gap-2 md:grid-cols-[minmax(0,1fr)_minmax(0,2fr)_auto]"
            onSubmit={(event) => {
              event.preventDefault()
              if (webhookName.trim() && webhookUrl.trim() && webhookEvents.length) createWebhook.mutate()
            }}
          >
            <input className="input" aria-label="Webhook endpoint name" maxLength={120} placeholder="Endpoint name" value={webhookName} onChange={(event) => setWebhookName(event.target.value)} />
            <input className="input" aria-label="Webhook endpoint URL" maxLength={2000} placeholder="https://automation.example/webhooks/studio" type="url" value={webhookUrl} onChange={(event) => setWebhookUrl(event.target.value)} />
            <button className="btn btn-accent" disabled={!webhookName.trim() || !webhookUrl.trim() || !webhookEvents.length || createWebhook.isPending} type="submit">Add endpoint</button>
          </form>
          <div className="mt-4 grid gap-2 sm:grid-cols-3 lg:grid-cols-5">
            {WEBHOOK_EVENTS.map((eventType) => (
              <label className="flex items-start gap-2 text-xs text-zinc-400" key={eventType}>
                <input
                  className="mt-0.5"
                  checked={webhookEvents.includes(eventType)}
                  type="checkbox"
                  onChange={(event) => setWebhookEvents((current) => (
                    event.target.checked
                      ? eventType === '*' ? ['*'] : [...current.filter((value) => value !== '*'), eventType]
                      : current.filter((value) => value !== eventType)
                  ))}
                />
                <span className="min-w-0">
                  <code>{eventType}</code>
                  <span className="mt-0.5 block text-[11px] leading-snug text-zinc-500">{describeEventType(eventType)}</span>
                </span>
              </label>
            ))}
          </div>
          <p className="mt-3 text-[11px] text-zinc-500">Deliveries use canonical JSON and an HMAC-SHA256 signature. Production endpoints must be public HTTPS destinations.</p>
          {createWebhook.isError ? <div className="mt-3"><ErrorNote error={createWebhook.error} /></div> : null}
        </div>

        {webhookSecret ? (
          <div className="mt-3 rounded-lg border border-amber-400/30 bg-amber-400/5 p-4">
            <div className="text-sm font-medium text-amber-200">Copy this signing secret now—it will not be shown again.</div>
            <div className="mt-3 flex gap-2">
              <code className="min-w-0 flex-1 overflow-x-auto rounded-md border border-edge bg-ink px-3 py-2 text-xs text-zinc-300">{webhookSecret}</code>
              <button className="btn" type="button" onClick={() => copy(webhookSecret)}>Copy</button>
              <button className="btn" type="button" onClick={() => setWebhookSecret(null)}>Done</button>
            </div>
          </div>
        ) : null}

        <div className="mt-3 space-y-2">
          {webhooks.isLoading ? <Loading /> : webhooks.isError ? <ErrorNote error={webhooks.error} /> : (webhooks.data ?? []).length === 0 ? (
            <div className="card p-4 text-sm text-zinc-500">No webhook endpoints configured.</div>
          ) : (webhooks.data ?? []).map((endpoint) => (
            <div className="card flex flex-wrap items-center justify-between gap-3 px-4 py-3" key={endpoint.id}>
              <div className="min-w-0">
                <div className="text-sm font-medium text-zinc-200">{endpoint.name} <span className={endpoint.is_active ? 'text-emerald-300' : 'text-zinc-500'}>{endpoint.is_active ? 'Active' : 'Inactive'}</span></div>
                <div className="mt-1 truncate text-xs text-zinc-400">{endpoint.url}</div>
                <div className="mt-1 text-[11px] text-zinc-500">{endpoint.event_types.join(' · ')} · secret v{endpoint.secret_version} · {endpoint.last_delivery_at ? `last delivered ${new Date(endpoint.last_delivery_at).toLocaleString(currentLocale())}` : 'no successful deliveries'}</div>
              </div>
              <div className="flex gap-2">
                <button className="btn" disabled={rotateWebhook.isPending} type="button" onClick={() => rotateWebhook.mutate(endpoint.id)}>Rotate secret</button>
                <button className={endpoint.is_active ? 'btn btn-danger' : 'btn'} disabled={updateWebhook.isPending} type="button" onClick={() => updateWebhook.mutate({ id: endpoint.id, is_active: !endpoint.is_active })}>{endpoint.is_active ? 'Disable' : 'Enable'}</button>
              </div>
            </div>
          ))}
        </div>

        <div className="mt-5">
          <div className="mb-2 text-xs font-medium uppercase tracking-wide text-zinc-500">Recent deliveries</div>
          <div className="space-y-2">
            {webhookDeliveries.isLoading ? <Loading /> : webhookDeliveries.isError ? <ErrorNote error={webhookDeliveries.error} /> : (webhookDeliveries.data ?? []).length === 0 ? (
              <div className="card p-4 text-sm text-zinc-500">No webhook events have been queued.</div>
            ) : (webhookDeliveries.data ?? []).map((delivery) => (
              <div className="card flex flex-wrap items-center justify-between gap-3 px-4 py-3" key={delivery.id}>
                <div>
                  <div className="text-sm text-zinc-200"><code>{delivery.event_type}</code> <span className={delivery.status === 'delivered' ? 'text-emerald-300' : delivery.status === 'failed' ? 'text-red-300' : 'text-amber-300'}>{delivery.status}</span></div>
                  <div className="mt-1 text-[11px] text-zinc-500">{new Date(delivery.created_at).toLocaleString(currentLocale())} · {delivery.attempts} attempt{delivery.attempts === 1 ? '' : 's'}{delivery.response_status ? ` · HTTP ${delivery.response_status}` : ''}{delivery.replay_of_id ? ' · replay' : ''}</div>
                  {delivery.error ? <div className="mt-1 max-w-3xl truncate text-[11px] text-red-300">{delivery.error}</div> : null}
                </div>
                <button className="btn" disabled={replayWebhook.isPending || webhooks.data?.find((endpoint) => endpoint.id === delivery.endpoint_id)?.is_active === false} type="button" onClick={() => replayWebhook.mutate(delivery.id)}>Replay</button>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section className="mb-10">
        <SectionTitle>MCP connection</SectionTitle>
        <div className="card p-4">
          <div className="text-sm font-medium text-zinc-200">Streamable HTTP endpoint</div>
          <div className="mt-2 flex gap-2"><code className="min-w-0 flex-1 overflow-x-auto rounded-md border border-edge bg-ink px-3 py-2 text-xs text-zinc-300">{origin}/mcp</code><button className="btn" type="button" onClick={() => copy(`${origin}/mcp`)}>Copy URL</button></div>
          <p className="mt-3 text-xs text-zinc-500">Configure your MCP client with this URL and send the token as <code>Authorization: Bearer &lt;token&gt;</code>. Scoped tools cover projects, ranked search, jobs, processing, and identity evidence/review. Sensitive actions require an exact confirmation phrase and durable idempotency key.</p>
          <pre className="mt-3 overflow-x-auto rounded-md border border-edge bg-ink p-3 text-xs text-zinc-400">{JSON.stringify({ mcpServers: { studio: { url: `${origin}/mcp`, headers: { Authorization: 'Bearer <STUDIO_API_TOKEN>' } } } }, null, 2)}</pre>
        </div>
      </section>

      <ConfirmDialog
        busy={revoke.isPending}
        confirmLabel="Revoke token"
        description={
          revokeTarget
            ? `Clients authenticating with ${revokeTarget.name} (${revokeTarget.token_prefix}…) will lose access immediately. This cannot be undone.`
            : undefined
        }
        open={revokeTarget !== null}
        title="Revoke this token?"
        tone="danger"
        onCancel={() => setRevokeTarget(null)}
        onConfirm={() => {
          if (revokeTarget) revoke.mutate(revokeTarget.id, { onSuccess: () => setRevokeTarget(null) })
        }}
      />
      <ConfirmDialog
        busy={updateAccount.isPending}
        confirmLabel="Deactivate and revoke"
        description={
          deactivateTarget
            ? `${deactivateTarget.name} will stop authenticating and every token it owns will be revoked immediately.`
            : undefined
        }
        open={deactivateTarget !== null}
        title="Deactivate this service account?"
        tone="danger"
        onCancel={() => setDeactivateTarget(null)}
        onConfirm={() => {
          if (deactivateTarget) {
            updateAccount.mutate(
              { id: deactivateTarget.id, is_active: false },
              { onSuccess: () => setDeactivateTarget(null) },
            )
          }
        }}
      />
    </div>
  )
}
