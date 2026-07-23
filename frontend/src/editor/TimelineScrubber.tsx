import { useMemo, useRef, useState } from 'react'
import type {
  KeyboardEvent as ReactKeyboardEvent,
  PointerEvent as ReactPointerEvent,
  WheelEvent as ReactWheelEvent,
} from 'react'
import { msToClock } from '../lib/format'

interface Props {
  totalMs: number
  currentMs: number
  /** Visible window — the ruler shows and seeks within this range. */
  viewStartMs: number
  viewEndMs: number
  onSeek(ms: number): void
  onViewportChange(startMs: number, endMs: number): void
}

const TICK_STEPS_MS = [
  100, 250, 500,
  1_000, 2_000, 5_000, 10_000, 15_000, 30_000,
  60_000, 120_000, 300_000, 600_000, 900_000, 1_800_000, 3_600_000,
]

const MIN_VIEW_MS = 500

function tickStep(spanMs: number): number {
  const ideal = spanMs / 8
  return TICK_STEPS_MS.find((step) => step >= ideal) ?? 7_200_000
}

/** A Premiere-style time ruler over the current viewport: drag to seek,
 * scroll to pan, Ctrl+scroll to zoom. */
export function TimelineScrubber({
  totalMs, currentMs, viewStartMs, viewEndMs, onSeek, onViewportChange,
}: Props) {
  const trackRef = useRef<HTMLDivElement>(null)
  const draggingRef = useRef(false)
  const [dragging, setDragging] = useState(false)
  const safeTotal = Math.max(totalMs, 1)
  const span = Math.max(viewEndMs - viewStartMs, 1)
  const clampedCurrent = Math.min(Math.max(currentMs, 0), safeTotal)
  const progress = ((clampedCurrent - viewStartMs) / span) * 100

  const { ticks, fineTicks } = useMemo(() => {
    const step = tickStep(span)
    const values: number[] = []
    for (let value = Math.ceil(viewStartMs / step) * step; value <= viewEndMs; value += step) {
      values.push(value)
    }
    return { ticks: values, fineTicks: step < 1000 }
  }, [span, viewStartMs, viewEndMs])

  const seekFromClientX = (clientX: number) => {
    const rect = trackRef.current?.getBoundingClientRect()
    if (!rect || rect.width <= 0) return
    const ratio = Math.min(Math.max((clientX - rect.left) / rect.width, 0), 1)
    onSeek(viewStartMs + ratio * span)
  }

  const beginDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return
    event.preventDefault()
    event.currentTarget.focus()
    event.currentTarget.setPointerCapture(event.pointerId)
    draggingRef.current = true
    setDragging(true)
    seekFromClientX(event.clientX)
  }

  const drag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!draggingRef.current) return
    seekFromClientX(event.clientX)
  }

  const endDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!draggingRef.current) return
    seekFromClientX(event.clientX)
    draggingRef.current = false
    setDragging(false)
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
  }

  const cancelDrag = () => {
    draggingRef.current = false
    setDragging(false)
  }

  const handleWheel = (event: ReactWheelEvent<HTMLDivElement>) => {
    const rect = trackRef.current?.getBoundingClientRect()
    if (!rect || rect.width <= 0) return
    if (event.ctrlKey) {
      // zoom around the cursor
      const centerMs = viewStartMs + ((event.clientX - rect.left) / rect.width) * span
      const factor = event.deltaY > 0 ? 1.3 : 1 / 1.3
      const nextSpan = Math.min(Math.max(span * factor, MIN_VIEW_MS), safeTotal)
      const ratio = (centerMs - viewStartMs) / span
      const start = Math.max(0, Math.min(centerMs - nextSpan * ratio, safeTotal - nextSpan))
      onViewportChange(Math.round(start), Math.round(start + nextSpan))
    } else {
      // pan by a tenth of the window per notch
      const delta = Math.sign(event.deltaY || event.deltaX) * span * 0.1
      const start = Math.max(0, Math.min(viewStartMs + delta, safeTotal - span))
      onViewportChange(Math.round(start), Math.round(start + span))
    }
  }

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? 10_000 : 1_000
    let next: number | null = null
    if (event.key === 'ArrowLeft' || event.key === 'ArrowDown') next = clampedCurrent - step
    if (event.key === 'ArrowRight' || event.key === 'ArrowUp') next = clampedCurrent + step
    if (event.key === 'Home') next = 0
    if (event.key === 'End') next = safeTotal
    if (next === null) return
    event.preventDefault()
    onSeek(Math.min(Math.max(next, 0), safeTotal))
  }

  return (
    <div className="mb-2 flex items-stretch gap-2">
      <div className="flex w-40 shrink-0 flex-col justify-center px-2">
        <span className="text-[10px] font-semibold uppercase tracking-wider text-zinc-500">Time ruler</span>
        <span className="font-mono text-[9px] text-zinc-600">
          {msToClock(viewStartMs)} – {msToClock(viewEndMs)}
        </span>
      </div>
      <div
        ref={trackRef}
        role="slider"
        tabIndex={0}
        aria-label="Timeline playhead"
        aria-valuemin={0}
        aria-valuemax={Math.round(safeTotal)}
        aria-valuenow={Math.round(clampedCurrent)}
        aria-valuetext={`${msToClock(clampedCurrent, true)} of ${msToClock(safeTotal, true)}`}
        className={`relative h-10 flex-1 touch-none select-none overflow-hidden rounded border bg-panel2 outline-none focus-visible:ring-2 focus-visible:ring-violet-400/70 ${
          dragging ? 'cursor-grabbing border-violet-400/60' : 'cursor-ew-resize border-edge hover:border-edge2'
        }`}
        title="Click or drag to move the playhead · scroll to pan · Ctrl+scroll to zoom"
        onPointerDown={beginDrag}
        onPointerMove={drag}
        onPointerUp={endDrag}
        onPointerCancel={cancelDrag}
        onLostPointerCapture={cancelDrag}
        onKeyDown={handleKeyDown}
        onWheel={handleWheel}
      >
        <div className="pointer-events-none absolute inset-0 bg-gradient-to-b from-white/[0.04] to-transparent" />
        {ticks.map((value) => (
          <div
            key={value}
            className="pointer-events-none absolute inset-y-0 border-l border-zinc-600/60"
            style={{ left: `${((value - viewStartMs) / span) * 100}%` }}
          >
            <span className="absolute left-1 top-1 font-mono text-[9px] text-zinc-500">
              {msToClock(value, fineTicks)}
            </span>
          </div>
        ))}
        {progress >= 0 && progress <= 100 ? (
          <div
            className="pointer-events-none absolute inset-y-0 z-10 w-px bg-violet-300 shadow-[0_0_6px_rgba(196,181,253,0.85)]"
            style={{ left: `${progress}%` }}
          >
            <div className="absolute -left-1.5 top-0 h-2.5 w-3 rounded-b-sm bg-violet-300" />
          </div>
        ) : null}
      </div>
    </div>
  )
}
