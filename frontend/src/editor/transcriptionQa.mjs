export const LOW_TRANSCRIPTION_CONFIDENCE = 0.6

export function lowTranscriptionConfidenceIssue(
  segment,
  threshold = LOW_TRANSCRIPTION_CONFIDENCE,
) {
  if (
    !segment.text?.trim()
    || segment.transcription_confidence == null
    || segment.transcription_confidence >= threshold
  ) {
    return null
  }
  return {
    kind: 'low_transcription_confidence',
    at_ms: segment.start_ms,
    detail: `${segment.label}: ASR confidence ${Math.round(
      segment.transcription_confidence * 100,
    )}% (review below ${Math.round(threshold * 100)}%)`,
  }
}
