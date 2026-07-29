function clamp(value, minimum, maximum) {
  return Math.min(Math.max(value, minimum), maximum)
}

/**
 * Normalize a wheel gesture for editor time surfaces.
 *
 * Modifier keys are deliberately irrelevant: hovering the timeline owns the
 * wheel gesture, while scrolling anywhere outside it remains normal page
 * navigation.
 */
export function timelineWheelDelta({ deltaX = 0, deltaY = 0 }) {
  const vertical = Number.isFinite(deltaY) ? deltaY : 0
  const horizontal = Number.isFinite(deltaX) ? deltaX : 0
  return vertical || horizontal
}

/**
 * Return a cursor-anchored timeline viewport for a wheel gesture.
 *
 * Positive deltas zoom out and negative deltas zoom in. The anchor ratio is
 * clamped to the visible track so wheel input over a timeline label column
 * still produces a predictable edge-anchored zoom.
 */
export function zoomTimelineViewport({
  totalMs,
  viewStartMs,
  viewEndMs,
  anchorRatio,
  delta,
  minimumViewMs = 500,
  zoomFactor = 1.3,
}) {
  const safeTotal = Math.max(1, Number.isFinite(totalMs) ? totalMs : 1)
  const start = clamp(
    Number.isFinite(viewStartMs) ? viewStartMs : 0,
    0,
    safeTotal,
  )
  const end = clamp(
    Number.isFinite(viewEndMs) ? viewEndMs : safeTotal,
    start,
    safeTotal,
  )
  const currentSpan = Math.max(1, end - start)

  if (!Number.isFinite(delta) || delta === 0) {
    return {
      start_ms: Math.round(start),
      end_ms: Math.round(Math.max(end, Math.min(safeTotal, start + 1))),
    }
  }

  const factor = Number.isFinite(zoomFactor) && zoomFactor > 1 ? zoomFactor : 1.3
  const minimumSpan = Math.min(
    safeTotal,
    Math.max(1, Number.isFinite(minimumViewMs) ? minimumViewMs : 500),
  )
  const nextSpan = clamp(
    currentSpan * (delta > 0 ? factor : 1 / factor),
    minimumSpan,
    safeTotal,
  )
  const ratio = clamp(Number.isFinite(anchorRatio) ? anchorRatio : 0.5, 0, 1)
  const anchorMs = start + currentSpan * ratio
  const nextStart = clamp(anchorMs - nextSpan * ratio, 0, safeTotal - nextSpan)

  return {
    start_ms: Math.round(nextStart),
    end_ms: Math.round(nextStart + nextSpan),
  }
}
