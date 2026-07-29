export interface ClippedLaneItem {
  left_percent: number
  width_percent: number
}

export function clipToViewport(
  startMs: number,
  endMs: number,
  viewStartMs: number,
  viewEndMs: number,
): ClippedLaneItem | null
