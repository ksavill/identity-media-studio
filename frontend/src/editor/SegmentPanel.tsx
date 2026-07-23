// Selected-segment details: speaker, precise times, transcript text, actions.

import { useEffect, useState } from 'react'
import { msToClock } from '../lib/format'
import type { EdSeg } from './core'

interface Props {
  segment: EdSeg | null
  labels: string[]
  colorOf(label: string): string
  onSetLabel(eid: string, label: string): void
  onNewLabel(eid: string): void
  onSetSpan(eid: string, startMs: number, endMs: number): void
  onSetText(eid: string, text: string): void
  onAudition(eid: string): void
  onSplitAtPlayhead(eid: string): void
  onMergeNext(eid: string): void
  onDelete(eid: string): void
}

function readableTextColor(background: string): string {
  const hex = background.replace('#', '')
  if (!/^[\da-f]{6}$/i.test(hex)) return '#ffffff'
  const [red, green, blue] = [0, 2, 4].map((offset) => parseInt(hex.slice(offset, offset + 2), 16))
  const luminance = (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255
  return luminance > 0.58 ? '#111318' : '#ffffff'
}

export function SegmentPanel({
  segment, labels, colorOf,
  onSetLabel, onNewLabel, onSetSpan, onSetText, onAudition,
  onSplitAtPlayhead, onMergeNext, onDelete,
}: Props) {
  const [text, setText] = useState('')
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')

  useEffect(() => {
    setText(segment?.text ?? '')
    setStart(segment ? (segment.start_ms / 1000).toFixed(3) : '')
    setEnd(segment ? (segment.end_ms / 1000).toFixed(3) : '')
  }, [segment])

  if (!segment) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-zinc-600">
        Select a segment (click a region or a lane block)
      </div>
    )
  }

  const commitTimes = () => {
    const s = Math.round(parseFloat(start) * 1000)
    const e = Math.round(parseFloat(end) * 1000)
    if (Number.isFinite(s) && Number.isFinite(e) && e > s) onSetSpan(segment.eid, s, e)
  }

  return (
    <div className="flex h-full flex-col gap-2.5 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span
          className="rounded px-2 py-0.5 text-xs font-medium"
          style={{
            backgroundColor: colorOf(segment.label),
            color: readableTextColor(colorOf(segment.label)),
          }}
        >
          {segment.label}
        </span>
        <span className="font-mono text-xs text-zinc-500">
          {msToClock(segment.start_ms)} – {msToClock(segment.end_ms)}
          {' · '}
          {((segment.end_ms - segment.start_ms) / 1000).toFixed(2)}s
        </span>
        {segment.confidence != null && (
          <span className="text-[11px] text-zinc-600">conf {(segment.confidence * 100).toFixed(0)}%</span>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        <label className="text-xs text-zinc-500">Speaker</label>
        <select
          className="input w-40"
          value={segment.label}
          onChange={(e) =>
            e.target.value === '__new__' ? onNewLabel(segment.eid) : onSetLabel(segment.eid, e.target.value)
          }
        >
          {labels.map((l) => (
            <option key={l} value={l}>
              {l}
            </option>
          ))}
          <option value="__new__">+ new speaker…</option>
        </select>
        <label className="ml-2 text-xs text-zinc-500">Start</label>
        <input
          className="input w-24 font-mono"
          value={start}
          onChange={(e) => setStart(e.target.value)}
          onBlur={commitTimes}
          onKeyDown={(e) => e.key === 'Enter' && commitTimes()}
        />
        <label className="text-xs text-zinc-500">End</label>
        <input
          className="input w-24 font-mono"
          value={end}
          onChange={(e) => setEnd(e.target.value)}
          onBlur={commitTimes}
          onKeyDown={(e) => e.key === 'Enter' && commitTimes()}
        />
      </div>

      <textarea
        className="input min-h-16 flex-1 resize-none text-sm"
        placeholder="Transcript text for this segment…"
        value={text}
        onChange={(e) => setText(e.target.value)}
        onBlur={() => text !== (segment.text ?? '') && onSetText(segment.eid, text)}
      />

      <div className="flex flex-wrap gap-1.5">
        <button className="btn" onClick={() => onAudition(segment.eid)} title="Play just this segment (E)">
          ▶ Audition
        </button>
        <button className="btn" onClick={() => onSplitAtPlayhead(segment.eid)} title="Split at playhead (S)">
          Split
        </button>
        <button className="btn" onClick={() => onMergeNext(segment.eid)} title="Merge with next same-speaker segment (M)">
          Merge next
        </button>
        <button className="btn text-red-400 hover:text-red-300" onClick={() => onDelete(segment.eid)} title="Delete (Del)">
          Delete
        </button>
      </div>
    </div>
  )
}
