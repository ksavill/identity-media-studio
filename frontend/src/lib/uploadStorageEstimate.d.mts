export interface UploadStorageEstimateItem {
  size: number
  isVideo: boolean
  durationSeconds?: number | null
}

export interface UploadStorageEstimate {
  originalBytes: number
  audioOnlyBytes: number | null
  savingsBytes: number | null
  pendingVideoCount: number
  unavailableVideoCount: number
}

export const EXTRACTED_AUDIO_BITRATE: number

export function estimateExtractedAudioBytes(durationSeconds: number): number | null
export function uploadStorageEstimate(
  items: UploadStorageEstimateItem[],
): UploadStorageEstimate
