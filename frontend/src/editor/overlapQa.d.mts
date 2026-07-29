export type OverlapStatus = 'none' | 'detected' | 'confirmed'

export interface OverlapSegment {
  eid: string
  start_ms: number
  end_ms: number
  label: string
  text: string | null
  confidence: number | null
  transcription_confidence: number | null
  overlap_status: OverlapStatus
  overlap_confidence: number | null
  channel_index: number | null
  channel_label: string | null
}

export interface OverlapQaIssue {
  kind:
    | 'detected_overlap'
    | 'unmarked_overlap'
    | 'same_speaker_overlap'
    | 'orphan_overlap'
  eids: string[]
  at_ms: number
  detail: string
}

export function overlapQaIssues(
  segments: OverlapSegment[],
): OverlapQaIssue[]

export function setOverlapGroupStatus(
  segments: OverlapSegment[],
  eid: string,
  status: 'none' | 'confirmed',
): OverlapSegment[]

export function duplicateAsOverlap(
  segments: OverlapSegment[],
  eid: string,
  label: string,
  newEid: string,
): OverlapSegment[]
