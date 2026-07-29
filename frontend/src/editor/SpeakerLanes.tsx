// Per-speaker rails: one row per label, blocks positioned within the shared
// viewport. This is the precision editing surface — click to select, drag a
// block onto another rail to reassign, drag block edges to retime (with
// snapping), double-click to seek, and scroll to zoom around the cursor.

import { useRef, useState } from 'react'
import type {
  DragEvent as ReactDragEvent,
  PointerEvent as ReactPointerEvent,
} from 'react'
import { hexToRgba, MIN_SEGMENT_MS } from './core'
import type { EdSeg } from './core'
import { useTimelineWheelZoom } from './useTimelineWheelZoom'

interface Props {
  segments: EdSeg[]
  labels: string[]
  totalMs: number
  selected: string | null
  colorOf(label: string): string
  solo: Set<string>
  playheadMs: number
  viewStartMs: number
  viewEndMs: number
  onSelect(eid: string): void
  onAddSegment(label: string): void
  onMoveSegment(eid: string, label: string): void
  onSeek(ms: number): void
  onToggleSolo(label: string): void
  onRenameLabel(from: string): void
  onSpanChange(eid: string, startMs: number, endMs: number): void
  onViewportChange(startMs: number, endMs: number): void
}

interface ResizeState {
  eid: string
  edge: 'start' | 'end'
  start_ms: number
  end_ms: number
}

export function SpeakerLanes({
  segments, labels, totalMs, selected, colorOf, solo, playheadMs,
  viewStartMs, viewEndMs,
  onSelect, onAddSegment, onMoveSegment, onSeek, onToggleSolo, onRenameLabel,
  onSpanChange, onViewportChange,
}: Props) {
  const [draggedEid, setDraggedEid] = useState<string | null>(null)
  const [dropLabel, setDropLabel] = useState<string | null>(null)
  const [resize, setResize] = useState<ResizeState | null>(null)
  const resizeRef = useRef<{ rect: DOMRect; state: ResizeState } | null>(null)
  const trackRef = useRef<HTMLDivElement>(null)

  const span = Math.max(viewEndMs - viewStartMs, 1)
  const toMs = (clientX: number, rect: DOMRect) =>
    viewStartMs + ((clientX - rect.left) / rect.width) * span

  const leaveLane = (event: ReactDragEvent<HTMLDivElement>, label: string) => {
    if (event.currentTarget.contains(event.relatedTarget as Node | null)) return
    if (dropLabel === label) setDropLabel(null)
  }

  const beginResize = (seg: EdSeg, edge: 'start' | 'end') =>
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (event.button !== 0) return
      event.preventDefault()
      event.stopPropagation()
      const lane = (event.currentTarget as HTMLElement).closest('[data-lane]')
      if (!lane) return
      event.currentTarget.setPointerCapture(event.pointerId)
      const state: ResizeState = {
        eid: seg.eid, edge, start_ms: seg.start_ms, end_ms: seg.end_ms,
      }
      resizeRef.current = { rect: lane.getBoundingClientRect(), state }
      setResize(state)
    }

  const moveResize = (seg: EdSeg) => (event: ReactPointerEvent<HTMLDivElement>) => {
    const active = resizeRef.current
    if (!active || active.state.eid !== seg.eid) return
    let t = toMs(event.clientX, active.rect)
    // Snap to neighboring boundaries in the same rail and to the playhead.
    const snapThreshold = span * 0.008
    const snapPoints = [
      playheadMs,
      ...segments
        .filter((s) => s.label === seg.label && s.eid !== seg.eid)
        .flatMap((s) => [s.start_ms, s.end_ms]),
    ]
    for (const p of snapPoints) {
      if (Math.abs(t - p) <= snapThreshold) { t = p; break }
    }
    t = Math.max(0, Math.min(Math.round(t), totalMs))
    const next: ResizeState =
      active.state.edge === 'start'
        ? { ...active.state, start_ms: Math.min(t, active.state.end_ms - MIN_SEGMENT_MS) }
        : { ...active.state, end_ms: Math.max(t, active.state.start_ms + MIN_SEGMENT_MS) }
    resizeRef.current = { ...active, state: next }
    setResize(next)
  }

  const endResize = (seg: EdSeg) => (event: ReactPointerEvent<HTMLDivElement>) => {
    const active = resizeRef.current
    if (!active || active.state.eid !== seg.eid) return
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
    const { state } = active
    resizeRef.current = null
    setResize(null)
    if (state.start_ms !== seg.start_ms || state.end_ms !== seg.end_ms) {
      onSpanChange(state.eid, state.start_ms, state.end_ms)
    }
  }

  const cancelResize = () => {
    resizeRef.current = null
    setResize(null)
  }

  useTimelineWheelZoom({
    targetRef: trackRef,
    totalMs,
    viewStartMs,
    viewEndMs,
    onViewportChange,
  })

  if (labels.length === 0) {
    return <div className="px-3 py-4 text-xs text-zinc-600">No speaker rails yet — add a speaker above to begin annotating.</div>
  }

  const playheadPct = ((playheadMs - viewStartMs) / span) * 100

  return (
    <div className="flex gap-2">
      {/* label column */}
      <div className="w-40 shrink-0 space-y-1">
        {labels.map((label) => {
          const color = colorOf(label)
          const soloed = solo.has(label)
          return (
            <div
              key={label}
              className="group flex h-7 items-center gap-1.5 truncate rounded px-2 text-xs"
              style={{ backgroundColor: hexToRgba(color, 0.15), color }}
              title={label}
            >
              <button
                type="button"
                onClick={() => onToggleSolo(label)}
                className={`rounded border px-1 text-[10px] leading-4 ${
                  soloed
                    ? 'border-current font-bold'
                    : 'border-transparent text-zinc-500 hover:border-zinc-600'
                }`}
                title="Solo this speaker during playback"
                aria-label={`${soloed ? 'Stop soloing' : 'Solo'} ${label} during playback`}
                aria-pressed={soloed}
              >
                S
              </button>
              <span className="min-w-0 flex-1 truncate font-medium">{label}</span>
              <button
                type="button"
                onClick={() => onAddSegment(label)}
                className="rounded px-1 text-sm leading-4 text-zinc-500 hover:bg-white/10 hover:text-zinc-100"
                title={`Add a segment for ${label} at the playhead`}
                aria-label={`Add a segment for ${label} at the playhead`}
              >
                +
              </button>
              <button
                type="button"
                onClick={() => onRenameLabel(label)}
                className="hidden text-zinc-500 hover:text-zinc-200 group-hover:block"
                title="Rename speaker (all segments)"
                aria-label={`Rename ${label}`}
              >
                ✎
              </button>
            </div>
          )
        })}
      </div>

      {/* track column — every time-positioned element lives in this box */}
      <div
        ref={trackRef}
        className="relative min-w-0 flex-1 space-y-1"
        title="Scroll to zoom the timeline around the cursor"
      >
        {labels.map((label) => {
          const dimmed = solo.size > 0 && !solo.has(label)
          return (
            <div
              key={label}
              data-lane={label}
              className={`relative h-7 overflow-hidden rounded border transition-colors ${
                dropLabel === label
                  ? 'border-violet-300 bg-violet-400/15'
                  : 'border-transparent bg-panel2'
              } ${dimmed ? 'opacity-40' : ''}`}
              onDragEnter={(event) => {
                if (!draggedEid) return
                event.preventDefault()
                setDropLabel(label)
              }}
              onDragOver={(event) => {
                if (!draggedEid) return
                event.preventDefault()
                event.dataTransfer.dropEffect = 'move'
              }}
              onDragLeave={(event) => leaveLane(event, label)}
              onDrop={(event) => {
                event.preventDefault()
                const eid = event.dataTransfer.getData('application/x-studio-segment') || draggedEid
                if (eid) onMoveSegment(eid, label)
                setDraggedEid(null)
                setDropLabel(null)
              }}
              onDoubleClick={(e) => {
                onSeek(toMs(e.clientX, e.currentTarget.getBoundingClientRect()))
              }}
            >
              {segments
                .filter((s) => s.label === label)
                .filter((s) => s.end_ms >= viewStartMs && s.start_ms <= viewEndMs)
                .map((s) => {
                  const live = resize?.eid === s.eid ? resize : s
                  const color = colorOf(label)
                  const resizing = resize?.eid === s.eid
                  return (
                    <button
                      type="button"
                      key={s.eid}
                      onClick={() => onSelect(s.eid)}
                      onDoubleClick={(e) => {
                        e.stopPropagation()
                        onSeek(live.start_ms)
                      }}
                      draggable={resize === null}
                      onDragStart={(event) => {
                        event.dataTransfer.effectAllowed = 'move'
                        event.dataTransfer.setData('application/x-studio-segment', s.eid)
                        event.dataTransfer.setData('text/plain', s.eid)
                        setDraggedEid(s.eid)
                        setDropLabel(null)
                      }}
                      onDragEnd={() => {
                        setDraggedEid(null)
                        setDropLabel(null)
                      }}
                      className={`group/seg absolute top-0.5 bottom-0.5 cursor-grab rounded-sm transition-all active:cursor-grabbing ${
                        s.eid === draggedEid
                          ? 'opacity-45'
                          : s.eid === selected || resizing
                            ? 'ring-2 ring-white/80'
                            : 'hover:ring-1 hover:ring-white/40'
                      }`}
                      style={{
                        left: `${((live.start_ms - viewStartMs) / span) * 100}%`,
                        width: `${Math.max(((live.end_ms - live.start_ms) / span) * 100, 0.25)}%`,
                        backgroundColor: color,
                        backgroundImage: s.overlap_status === 'none'
                          ? undefined
                          : 'repeating-linear-gradient(135deg, transparent 0 5px, rgba(255,255,255,0.32) 5px 7px)',
                      }}
                      title={`${label}${s.channel_label ? ` · ${s.channel_label}` : ''} · ${(live.start_ms / 1000).toFixed(2)}–${(live.end_ms / 1000).toFixed(2)}s · drag to another rail, drag edges to retime${s.text ? `\n${s.text}` : ''}`}
                      aria-label={`${label}${s.channel_label ? `, ${s.channel_label}` : ''}, ${(live.start_ms / 1000).toFixed(2)} to ${(live.end_ms / 1000).toFixed(2)} seconds${s.text ? `, ${s.text}` : ''}`}
                      aria-pressed={s.eid === selected}
                    >
                      {s.overlap_status !== 'none' ? (
                        <span className="pointer-events-none absolute inset-0 flex items-center justify-center overflow-hidden text-[8px] font-black tracking-wide text-white/90">
                          OV <span className="sr-only">{s.overlap_status}</span>
                        </span>
                      ) : null}
                      <div
                        className="absolute inset-y-0 left-0 w-1.5 cursor-ew-resize rounded-l-sm opacity-0 transition-opacity group-hover/seg:opacity-100 group-hover/seg:bg-white/50"
                        onPointerDown={beginResize(s, 'start')}
                        onPointerMove={moveResize(s)}
                        onPointerUp={endResize(s)}
                        onPointerCancel={cancelResize}
                        onDragStart={(e) => { e.preventDefault(); e.stopPropagation() }}
                      />
                      <div
                        className="absolute inset-y-0 right-0 w-1.5 cursor-ew-resize rounded-r-sm opacity-0 transition-opacity group-hover/seg:opacity-100 group-hover/seg:bg-white/50"
                        onPointerDown={beginResize(s, 'end')}
                        onPointerMove={moveResize(s)}
                        onPointerUp={endResize(s)}
                        onPointerCancel={cancelResize}
                        onDragStart={(e) => { e.preventDefault(); e.stopPropagation() }}
                      />
                    </button>
                  )
                })}
            </div>
          )
        })}
        {playheadPct >= 0 && playheadPct <= 100 ? (
          <div
            className="pointer-events-none absolute inset-y-0 z-10 w-px bg-zinc-200/70"
            style={{ left: `${playheadPct}%` }}
          />
        ) : null}
      </div>
    </div>
  )
}
