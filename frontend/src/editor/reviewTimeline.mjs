export function clipToViewport(startMs, endMs, viewStartMs, viewEndMs) {
  if (viewEndMs <= viewStartMs || endMs < viewStartMs || startMs > viewEndMs) return null
  const span = viewEndMs - viewStartMs
  const start = Math.max(startMs, viewStartMs)
  const end = Math.min(Math.max(endMs, startMs + Math.max(1, span * 0.002)), viewEndMs)
  return {
    left_percent: (start - viewStartMs) / span * 100,
    width_percent: Math.max((end - start) / span * 100, 0.35),
  }
}
