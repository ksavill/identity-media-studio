import type { ReactNode } from 'react'

export function PageHeader({
  title,
  sub,
  actions,
}: {
  title: ReactNode
  sub?: ReactNode
  actions?: ReactNode
}) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 className="truncate text-2xl font-semibold tracking-tight text-zinc-100">{title}</h1>
        {sub ? <div className="mt-1 text-sm text-zinc-500">{sub}</div> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  )
}

export function SectionTitle({ children, right }: { children: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
      <h2 className="text-[11px] font-semibold tracking-[0.14em] text-zinc-400 uppercase">{children}</h2>
      {right ? <div className="flex items-center gap-2">{right}</div> : null}
    </div>
  )
}

export function Empty({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="card px-4 py-6 text-center text-sm text-zinc-500">
      {children}
      {action ? <div className="mt-3 flex justify-center gap-2">{action}</div> : null}
    </div>
  )
}

export function Loading() {
  return (
    <div className="flex items-center gap-2 px-1 py-4 text-sm text-zinc-500" role="status" aria-live="polite">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-edge2 border-t-violet-400" aria-hidden="true" />
      <span>Loading…</span>
    </div>
  )
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null
  const msg = error instanceof Error ? error.message : String(error)
  return (
    <div
      className="rounded-md border border-red-400/25 bg-red-400/10 px-3 py-2 text-xs text-red-300"
      role="alert"
    >
      {msg}
    </div>
  )
}
