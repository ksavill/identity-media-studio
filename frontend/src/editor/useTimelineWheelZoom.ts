import { useEffect } from 'react'
import type { RefObject } from 'react'
import { timelineWheelDelta, zoomTimelineViewport } from './timelineViewport.mjs'

interface TimelineWheelZoomOptions {
  targetRef: RefObject<HTMLElement | null>
  trackRef?: RefObject<HTMLElement | null>
  totalMs: number
  viewStartMs: number
  viewEndMs: number
  onViewportChange(startMs: number, endMs: number): void
}

/**
 * Bind wheel zoom as a non-passive listener so scrolling over a hovered editor
 * timeline zooms around the cursor. The listener is attached only to the time
 * surface, so wheel gestures elsewhere still scroll the document normally.
 */
export function useTimelineWheelZoom({
  targetRef,
  trackRef = targetRef,
  totalMs,
  viewStartMs,
  viewEndMs,
  onViewportChange,
}: TimelineWheelZoomOptions) {
  useEffect(() => {
    const target = targetRef.current
    if (!target) return

    const handleWheel = (event: WheelEvent) => {
      const rect = trackRef.current?.getBoundingClientRect()
      if (!rect || rect.width <= 0) return
      const delta = timelineWheelDelta(event)
      if (!delta) return
      event.preventDefault()
      const next = zoomTimelineViewport({
        totalMs,
        viewStartMs,
        viewEndMs,
        anchorRatio: (event.clientX - rect.left) / rect.width,
        delta,
      })
      onViewportChange(next.start_ms, next.end_ms)
    }

    target.addEventListener('wheel', handleWheel, { passive: false })
    return () => target.removeEventListener('wheel', handleWheel)
  }, [
    onViewportChange,
    targetRef,
    totalMs,
    trackRef,
    viewEndMs,
    viewStartMs,
  ])
}
