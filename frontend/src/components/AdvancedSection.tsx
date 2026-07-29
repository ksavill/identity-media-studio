import type { ReactNode } from 'react'
import { readUiState, useUiState } from '../lib/uiState'

/**
 * Shared progressive-disclosure container: Simple mode shows the essentials,
 * everything else folds into one of these. Collapsed state persists per `id`.
 * When collapsed, pass `summary` chips for any contained control that holds a
 * non-default value so hidden state is never invisible state.
 */
export function AdvancedSection({
  id,
  label = 'Advanced',
  count,
  summary,
  defaultOpen = false,
  children,
}: {
  /** Stable persistence key, e.g. "library.processing" */
  id: string
  label?: string
  /** Number of controls inside, shown as "· N more controls" when collapsed */
  count?: number
  /** Chips describing non-default values inside, visible while collapsed */
  summary?: ReactNode
  defaultOpen?: boolean
  children: ReactNode
}) {
  const [open, setOpen] = useUiState<boolean>(
    `advanced.${id}`,
    defaultOpen || readUiState<'simple' | 'advanced'>('mode', 'simple') === 'advanced',
  )
  const regionId = `advanced-${id.replace(/[^a-zA-Z0-9_-]/g, '-')}`
  return (
    <section className="rounded-xl border border-edge bg-panel/60">
      <button
        type="button"
        className="flex w-full flex-wrap items-center gap-2 rounded-xl px-4 py-2.5 text-left text-xs font-semibold tracking-wide text-zinc-400 uppercase hover:text-zinc-200"
        aria-expanded={open}
        aria-controls={regionId}
        onClick={() => setOpen(!open)}
      >
        <span
          aria-hidden="true"
          className={`inline-block text-[10px] text-zinc-500 transition-transform ${open ? 'rotate-90' : ''}`}
        >
          ▶
        </span>
        <span>{label}</span>
        {!open && typeof count === 'number' && count > 0 ? (
          <span className="font-normal normal-case tracking-normal text-zinc-600">· {count} more controls</span>
        ) : null}
        {!open && summary ? (
          <span className="flex flex-wrap items-center gap-1.5 font-normal normal-case tracking-normal">{summary}</span>
        ) : null}
      </button>
      {open ? (
        <div id={regionId} className="border-t border-edge px-4 py-4">
          {children}
        </div>
      ) : (
        <div id={regionId} hidden />
      )}
    </section>
  )
}

/** Small chip used in AdvancedSection `summary` to surface a non-default hidden value. */
export function AdvancedSummaryChip({ children }: { children: ReactNode }) {
  return (
    <span className="rounded-full border border-violet-400/30 bg-violet-400/10 px-2 py-0.5 text-[11px] text-violet-300">
      {children}
    </span>
  )
}
