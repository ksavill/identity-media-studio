export const CAPTION_QA_PROFILE = Object.freeze({
  maxCharactersPerLine: 42,
  maxLines: 2,
  maxCharactersPerSecond: 20,
  minDurationMs: 1000,
})

export function captionIssues(cue) {
  const text = (cue.text ?? '').trim()
  if (!text) return []
  const durationMs = Math.max(1, cue.end_ms - cue.start_ms)
  const lines = text.replaceAll('\r\n', '\n').split('\n').map((line) => line.trim())
  const maximumLineLength = Math.max(0, ...lines.map((line) => line.length))
  const visibleCharacters = text.replaceAll('\n', '').replaceAll('\r', '').length
  const charactersPerSecond = visibleCharacters / (durationMs / 1000)
  const issues = []
  if (durationMs < CAPTION_QA_PROFILE.minDurationMs) {
    issues.push({
      kind: 'caption_duration',
      detail: `Caption is ${durationMs}ms; minimum is ${CAPTION_QA_PROFILE.minDurationMs}ms`,
    })
  }
  if (maximumLineLength > CAPTION_QA_PROFILE.maxCharactersPerLine) {
    issues.push({
      kind: 'caption_line',
      detail: `Caption line has ${maximumLineLength} characters; maximum is ${CAPTION_QA_PROFILE.maxCharactersPerLine}`,
    })
  }
  if (charactersPerSecond > CAPTION_QA_PROFILE.maxCharactersPerSecond) {
    issues.push({
      kind: 'caption_speed',
      detail: `Caption reads at ${charactersPerSecond.toFixed(1)} characters/second; maximum is ${CAPTION_QA_PROFILE.maxCharactersPerSecond}`,
    })
  }
  if (lines.length > CAPTION_QA_PROFILE.maxLines) {
    issues.push({
      kind: 'caption_lines',
      detail: `Caption uses ${lines.length} lines; maximum is ${CAPTION_QA_PROFILE.maxLines}`,
    })
  }
  return issues
}
