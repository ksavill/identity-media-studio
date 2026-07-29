export const LOW_TRANSCRIPTION_CONFIDENCE: number

export interface TranscriptionQaSegment {
  start_ms: number
  label: string
  text: string | null
  transcription_confidence: number | null
}

export function lowTranscriptionConfidenceIssue(
  segment: TranscriptionQaSegment,
  threshold?: number,
): {
  kind: 'low_transcription_confidence'
  at_ms: number
  detail: string
} | null
