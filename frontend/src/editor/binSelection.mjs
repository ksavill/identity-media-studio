export function searchHitSourceRange(hit, durationMs) {
  const duration = Math.max(0, Math.round(Number(durationMs) || 0))
  if (!duration) return null
  if (hit.start_ms == null) {
    return { startMs: 0, endMs: duration }
  }
  const requestedStart = Math.round(Number(hit.start_ms))
  const startMs = Math.min(duration - 1, Math.max(0, requestedStart))
  const requestedEnd = hit.end_ms == null
    ? startMs + 8000
    : Math.round(Number(hit.end_ms))
  const endMs = Math.min(duration, Math.max(startMs + 1, requestedEnd))
  return { startMs, endMs }
}

export function editorCollectionMedia(allMedia, collectionMedia, collectionId) {
  const rows = collectionId ? collectionMedia : allMedia
  return rows.filter((media) => media.kind === 'video' || media.kind === 'compound')
}
