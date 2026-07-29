export type CaptionQaKind =
  | 'caption_duration'
  | 'caption_line'
  | 'caption_speed'
  | 'caption_lines'

export interface CaptionQaCue {
  start_ms: number
  end_ms: number
  text: string | null
}

export interface CaptionQaIssue {
  kind: CaptionQaKind
  detail: string
}

export const CAPTION_QA_PROFILE: Readonly<{
  maxCharactersPerLine: number
  maxLines: number
  maxCharactersPerSecond: number
  minDurationMs: number
}>

export function captionIssues(cue: CaptionQaCue): CaptionQaIssue[]
