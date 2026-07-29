export interface TimelineViewport {
  start_ms: number
  end_ms: number
}

export interface TimelineWheelZoomInput {
  totalMs: number
  viewStartMs: number
  viewEndMs: number
  anchorRatio: number
  delta: number
  minimumViewMs?: number
  zoomFactor?: number
}

export interface TimelineWheelGesture {
  deltaX?: number
  deltaY?: number
}

export function timelineWheelDelta(input: TimelineWheelGesture): number
export function zoomTimelineViewport(input: TimelineWheelZoomInput): TimelineViewport
