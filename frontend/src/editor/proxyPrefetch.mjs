export function choosePlaybackAsset(assets, quality = 'auto') {
  const byKind = new Map(assets.map((asset) => [asset.kind, asset]))
  const order = {
    auto: ['hls_playlist', 'video_proxy', 'source'],
    adaptive: ['hls_playlist', 'video_proxy', 'source'],
    proxy: ['video_proxy', 'hls_playlist', 'source'],
    original: ['source', 'video_proxy', 'hls_playlist'],
  }[quality]
  if (!order) throw new RangeError(`unknown playback quality ${quality}`)
  return order.map((kind) => byKind.get(kind)).find(Boolean) ?? null
}

export function upcomingMediaIds(clips, playheadFrame, limit = 2) {
  const ordered = [...clips]
    .filter((clip) => clip.enabled !== false)
    .sort((a, b) => (
      (a.timeline_start_frame ?? 0) - (b.timeline_start_frame ?? 0)
      || String(a.id).localeCompare(String(b.id))
    ))
  const currentIndex = ordered.findIndex((clip) => {
    const start = clip.timeline_start_frame ?? 0
    const duration = Math.max(
      0,
      (clip.source_end_frame ?? 0) - (clip.source_start_frame ?? 0),
    )
    return playheadFrame >= start && playheadFrame < start + duration
  })
  const candidates = currentIndex >= 0
    ? ordered.slice(currentIndex + 1)
    : ordered.filter((clip) => (clip.timeline_start_frame ?? 0) >= playheadFrame)
  const ids = []
  for (const clip of candidates) {
    if (!ids.includes(clip.media_file_id)) ids.push(clip.media_file_id)
    if (ids.length >= Math.max(0, limit)) break
  }
  return ids
}

export async function prefetchAssetHead(
  url,
  fetcher,
  { bytes = 2 * 1024 * 1024, signal } = {},
) {
  const response = await fetcher(url, {
    method: 'GET',
    credentials: 'include',
    headers: { Range: `bytes=0-${Math.max(0, bytes - 1)}` },
    signal,
  })
  if (!response.ok) throw new Error(`prefetch failed with HTTP ${response.status}`)
  const reader = response.body?.getReader()
  if (!reader) return 0
  let received = 0
  try {
    while (received < bytes) {
      const chunk = await reader.read()
      if (chunk.done) break
      received += chunk.value.byteLength
    }
  } finally {
    await reader.cancel()
  }
  return Math.min(received, bytes)
}
