export const EXTRACTED_AUDIO_BITRATE = 96_000
const WEBM_CONTAINER_OVERHEAD_RATIO = 0.03
const WEBM_CONTAINER_BASE_BYTES = 4_096

export function estimateExtractedAudioBytes(durationSeconds) {
  if (!Number.isFinite(durationSeconds) || durationSeconds <= 0) return null
  const encodedAudio = durationSeconds * EXTRACTED_AUDIO_BITRATE / 8
  return Math.ceil(encodedAudio * (1 + WEBM_CONTAINER_OVERHEAD_RATIO) + WEBM_CONTAINER_BASE_BYTES)
}

export function uploadStorageEstimate(items) {
  let originalBytes = 0
  let nonVideoBytes = 0
  let estimatedAudioBytes = 0
  let pendingVideoCount = 0
  let unavailableVideoCount = 0

  for (const item of items) {
    originalBytes += item.size
    if (!item.isVideo) {
      nonVideoBytes += item.size
      continue
    }
    if (item.durationSeconds === undefined) {
      pendingVideoCount += 1
      continue
    }
    const estimate = estimateExtractedAudioBytes(item.durationSeconds)
    if (estimate === null) {
      unavailableVideoCount += 1
      continue
    }
    estimatedAudioBytes += estimate
  }

  const audioOnlyBytes = pendingVideoCount === 0 && unavailableVideoCount === 0
    ? nonVideoBytes + estimatedAudioBytes
    : null
  return {
    originalBytes,
    audioOnlyBytes,
    savingsBytes: audioOnlyBytes === null ? null : Math.max(0, originalBytes - audioOnlyBytes),
    pendingVideoCount,
    unavailableVideoCount,
  }
}
