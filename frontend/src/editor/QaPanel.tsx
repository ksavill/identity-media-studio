// QA sidebar: audio-edit and caption delivery issues + revision restore.

import { useState } from 'react'
import type { RevisionOut } from '../lib/api'
import { ConfirmDialog } from '../components/Dialog'
import { formatDate } from '../lib/format'
import type { QaIssue } from './core'

interface Props {
  issues: QaIssue[]
  revisions: RevisionOut[]
  currentRevisionId: string | null
  restoring: boolean
  onJump(issue: QaIssue): void
  onRestore(rev: number): void
}

// Friendly names for every QaIssue kind emitted by core.computeQa.
const KIND_LABELS: Record<QaIssue['kind'], string> = {
  detected_overlap: 'Overlap detected',
  unmarked_overlap: 'Possible unmarked overlap',
  same_speaker_overlap: 'Speaker overlaps themself',
  orphan_overlap: 'Overlap missing its partner',
  short: 'Very short segment',
  caption_duration: 'Caption timing out of range',
  caption_line: 'Caption line too long',
  caption_lines: 'Too many caption lines',
  caption_speed: 'Caption reads too fast',
  low_transcription_confidence: 'Low transcription confidence',
}

function kindLabel(kind: QaIssue['kind']): string {
  const known: string | undefined = KIND_LABELS[kind]
  if (known) return known
  const words = kind.replaceAll('_', ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export function QaPanel({ issues, revisions, currentRevisionId, restoring, onJump, onRestore }: Props) {
  const [confirmRev, setConfirmRev] = useState<number | null>(null)
  return (
    <div className="flex h-full flex-col gap-3 text-sm">
      <div className="min-h-0 flex-1">
        <div className="mb-1 flex items-center gap-2 text-xs font-semibold tracking-wide text-zinc-400 uppercase">
          QA
          {issues.length > 0 ? (
            <span className="rounded bg-amber-400/15 px-1.5 text-[11px] font-medium text-amber-300">
              {issues.length}
            </span>
          ) : (
            <span className="rounded bg-emerald-400/15 px-1.5 text-[11px] font-medium text-emerald-300">
              clean
            </span>
          )}
        </div>
        <div className="max-h-40 space-y-1 overflow-y-auto pr-1">
          {issues.length === 0 && (
            <div className="text-xs text-zinc-600">
              No unresolved speaker overlap, duration, caption-layout, reading-speed, or
              low-ASR-confidence issues.
            </div>
          )}
          {issues.map((issue) => (
            <button
              key={`${issue.kind}-${issue.at_ms}-${issue.eids.join('-')}`}
              onClick={() => onJump(issue)}
              className="block w-full rounded border border-edge bg-panel2 px-2 py-1 text-left text-xs hover:border-zinc-600"
            >
              <span
                className={`mr-1.5 rounded px-1 text-[10px] font-semibold ${
                  issue.kind.includes('overlap')
                    ? 'bg-amber-400/20 text-amber-300'
                    : issue.kind === 'low_transcription_confidence'
                      ? 'bg-orange-400/20 text-orange-300'
                    : issue.kind.startsWith('caption_')
                      ? 'bg-fuchsia-400/20 text-fuchsia-300'
                      : 'bg-sky-400/20 text-sky-300'
                }`}
              >
                {kindLabel(issue.kind)}
              </span>
              <span className="text-zinc-400">{issue.detail}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="min-h-0 flex-1 border-t border-edge pt-2">
        <div className="mb-1 text-xs font-semibold tracking-wide text-zinc-400 uppercase">Revisions</div>
        <div className="max-h-44 space-y-1 overflow-y-auto pr-1">
          {revisions.map((r) => {
            const isCurrent = r.id === currentRevisionId
            return (
              <div
                key={r.id}
                className={`flex items-center gap-2 rounded border px-2 py-1 text-xs ${
                  isCurrent ? 'border-violet-400/40 bg-violet-400/5' : 'border-edge bg-panel2'
                }`}
              >
                <span className="font-mono text-zinc-300">r{r.rev}</span>
                <span className="truncate text-zinc-500" title={r.note ?? ''}>
                  {r.note || r.author}
                </span>
                <span className="ml-auto shrink-0 text-zinc-600">{formatDate(r.created_at)}</span>
                {isCurrent ? (
                  <span className="shrink-0 text-violet-300">current</span>
                ) : (
                  <button
                    className="shrink-0 text-zinc-400 hover:text-zinc-100 disabled:opacity-40"
                    disabled={restoring}
                    onClick={() => setConfirmRev(r.rev)}
                  >
                    restore
                  </button>
                )}
              </div>
            )
          })}
        </div>
      </div>
      <ConfirmDialog
        open={confirmRev !== null}
        title="Restore this revision?"
        description={confirmRev !== null
          ? `Segments will revert to revision r${confirmRev}. Any local unsaved edits will be replaced.`
          : undefined}
        confirmLabel="Restore revision"
        tone="danger"
        onCancel={() => setConfirmRev(null)}
        onConfirm={() => {
          if (confirmRev === null) return
          onRestore(confirmRev)
          setConfirmRev(null)
        }}
      />
    </div>
  )
}
