import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { ApiTokenCreated, ApiTokenOut } from '../lib/api'
import { ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'

const DEFAULT_SCOPES = ['projects:read', 'projects:write', 'processing:write']

export function DeveloperPage() {
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [revealed, setRevealed] = useState<string | null>(null)
  const origin = window.location.origin
  const tokens = useQuery({
    queryKey: ['api-tokens'],
    queryFn: () => api.get<ApiTokenOut[]>('/developer/tokens'),
  })
  const create = useMutation({
    mutationFn: () => api.post<ApiTokenCreated>('/developer/tokens', { name: name.trim(), scopes: DEFAULT_SCOPES }),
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
        <SectionTitle>API tokens</SectionTitle>
        <div className="card p-4">
          <form className="flex flex-wrap gap-2" onSubmit={(event) => { event.preventDefault(); if (name.trim()) create.mutate() }}>
            <input className="input min-w-64 flex-1" value={name} onChange={(event) => setName(event.target.value)} placeholder="Token name, e.g. Project agent" maxLength={120} />
            <button className="btn btn-accent" type="submit" disabled={!name.trim() || create.isPending}>{create.isPending ? 'Creating…' : 'Create token'}</button>
          </form>
          <p className="mt-2 text-[11px] text-zinc-500">New tokens can read and manage projects and start processing. They cannot manage users, provider keys, or other tokens.</p>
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
                <div className="mt-1 text-[11px] text-zinc-500">{token.scopes.join(' · ')} · {token.last_used_at ? `last used ${new Date(token.last_used_at).toLocaleString()}` : 'never used'}</div>
              </div>
              {token.revoked_at ? <span className="text-xs text-red-300">Revoked</span> : <button className="btn btn-danger" type="button" disabled={revoke.isPending} onClick={() => revoke.mutate(token.id)}>Revoke</button>}
            </div>
          ))}
        </div>
      </section>

      <section className="mb-10">
        <SectionTitle>MCP connection</SectionTitle>
        <div className="card p-4">
          <div className="text-sm font-medium text-zinc-200">Streamable HTTP endpoint</div>
          <div className="mt-2 flex gap-2"><code className="min-w-0 flex-1 overflow-x-auto rounded-md border border-edge bg-ink px-3 py-2 text-xs text-zinc-300">{origin}/mcp</code><button className="btn" type="button" onClick={() => copy(`${origin}/mcp`)}>Copy URL</button></div>
          <p className="mt-3 text-xs text-zinc-500">Configure your MCP client with this URL and send the token as <code>Authorization: Bearer &lt;token&gt;</code>. Available tools list, read, create, update, and confirmed-delete projects.</p>
          <pre className="mt-3 overflow-x-auto rounded-md border border-edge bg-ink p-3 text-xs text-zinc-400">{JSON.stringify({ mcpServers: { studio: { url: `${origin}/mcp`, headers: { Authorization: 'Bearer <STUDIO_API_TOKEN>' } } } }, null, 2)}</pre>
        </div>
      </section>
    </div>
  )
}
