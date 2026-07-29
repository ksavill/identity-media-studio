// Dismissible "Getting started" checklist shown on ProjectsPage while the
// workspace is young. Reuses data ProjectsPage already fetches (workspace
// overview) — no extra queries here.

import { Link } from 'react-router-dom'
import type { WorkspaceOverviewOut, WorkspaceProjectOverview } from '../lib/api'
import { useUiState } from '../lib/uiState'

interface ChecklistItem {
  label: string
  done: boolean
  to?: string
  hint?: string
}

export function GettingStartedChecklist({
  projects,
  attention,
}: {
  projects: WorkspaceProjectOverview[]
  attention: WorkspaceOverviewOut['attention'] | undefined
}) {
  const [, setDismissed] = useUiState('onboarding.checklist.dismissed', false)

  const firstProject = projects[0]
  const items: ChecklistItem[] = [
    {
      label: 'Create a project',
      done: projects.length > 0,
      to: '/',
    },
    {
      label: 'Add a recording',
      done: projects.some((p) => p.media_count > 0),
      to: firstProject ? `/projects/${firstProject.id}` : undefined,
      hint: 'Drop an audio or video file on the Media page',
    },
    {
      // No transcript/segment count exists on the overview payload, so this
      // stays a link-only item rather than guessing from other fields.
      label: 'Get a transcript',
      done: false,
      to: firstProject ? `/projects/${firstProject.id}` : undefined,
      hint: 'Press Process on a file in Media',
    },
    {
      label: 'Name a speaker',
      done: (attention?.global_speakers ?? 0) > 0,
      to: '/speakers',
      hint: 'Speaker registry — link detected speakers to real people',
    },
    {
      label: 'Export something',
      done: false,
      to: firstProject ? `/projects/${firstProject.id}` : undefined,
      hint: 'Open a file → Overview → export SRT or TXT',
    },
  ]
  const doneCount = items.filter((item) => item.done).length

  return (
    <div className="card mb-6 px-4 py-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-baseline gap-2">
          <h2 className="text-sm font-semibold text-zinc-100">Getting started</h2>
          <span className="text-xs text-zinc-500 tabular-nums">{doneCount} of 5 done</span>
        </div>
        <button
          type="button"
          className="text-xs text-zinc-500 hover:text-zinc-300"
          onClick={() => setDismissed(true)}
        >
          Hide checklist
        </button>
      </div>
      <ul className="flex flex-col gap-1.5">
        {items.map((item) => (
          <li key={item.label} className="flex items-baseline gap-2 text-sm">
            {item.done ? (
              <>
                <span className="text-emerald-400" aria-hidden="true">✓</span>
                <span className="text-zinc-400">{item.label}</span>
              </>
            ) : (
              <>
                <span className="text-violet-300" aria-hidden="true">→</span>
                {item.to ? (
                  <Link to={item.to} className="text-zinc-200 hover:text-violet-300">
                    {item.label}
                  </Link>
                ) : (
                  <span className="text-zinc-200">{item.label}</span>
                )}
                {item.hint ? <span className="text-xs text-zinc-500">{item.hint}</span> : null}
              </>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
