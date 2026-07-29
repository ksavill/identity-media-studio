import { useRef } from 'react'
import type {
  PhotoFaceOut,
  ReviewThreadOut,
} from '../lib/api'
import { msToClock } from '../lib/format'
import { useUiState } from '../lib/uiState'
import type { EdSeg } from './core'
import { clipToViewport } from './reviewTimeline.mjs'
import { useTimelineWheelZoom } from './useTimelineWheelZoom'

export interface SceneEntry {
  index: number
  start_ms: number
  end_ms: number
  cut_score: number | null
}

type LaneKey = 'scenes' | 'faces' | 'transcript' | 'annotations'

type LaneVisibility = Record<LaneKey, boolean>

const DEFAULT_LANE_VISIBILITY: LaneVisibility = {
  scenes: false,
  faces: false,
  transcript: true,
  annotations: true,
}

interface LaneItem {
  id: string
  startMs: number
  endMs: number
  label: string
  title: string
  className: string
  onSelect?: () => void
}

interface LaneProps {
  label: string
  hint: string
  items: LaneItem[]
  viewStartMs: number
  viewEndMs: number
  playheadMs: number
  onSeek(ms: number): void
}

function TimelineLane({
  label,
  hint,
  items,
  viewStartMs,
  viewEndMs,
  playheadMs,
  onSeek,
}: LaneProps) {
  const span = Math.max(1, viewEndMs - viewStartMs)
  const playheadLeft = (playheadMs - viewStartMs) / span * 100
  return (
    <div className="grid grid-cols-[8.5rem_1fr] border-t border-edge first:border-t-0">
      <div className="min-w-0 border-r border-edge px-2 py-2">
        <div className="truncate text-[11px] font-semibold text-zinc-300">{label}</div>
        <div className="truncate text-[9px] text-zinc-600">{hint}</div>
      </div>
      <div
        className="relative min-h-10 cursor-crosshair overflow-hidden bg-ink/35"
        onClick={(event) => {
          const rect = event.currentTarget.getBoundingClientRect()
          if (rect.width <= 0) return
          onSeek(viewStartMs + (event.clientX - rect.left) / rect.width * span)
        }}
      >
        <div className="pointer-events-none absolute inset-y-0 left-1/4 border-l border-zinc-800/70" />
        <div className="pointer-events-none absolute inset-y-0 left-1/2 border-l border-zinc-800/70" />
        <div className="pointer-events-none absolute inset-y-0 left-3/4 border-l border-zinc-800/70" />
        {items.map((item) => {
          const geometry = clipToViewport(
            item.startMs,
            item.endMs,
            viewStartMs,
            viewEndMs,
          )
          if (!geometry) return null
          return (
            <button
              type="button"
              className={`absolute top-1 h-8 overflow-hidden rounded border px-1.5 text-left text-[9px] leading-3 hover:z-20 hover:brightness-125 ${item.className}`}
              key={item.id}
              style={{
                left: `${geometry.left_percent}%`,
                width: `${geometry.width_percent}%`,
                minWidth: '5px',
              }}
              title={item.title}
              onClick={(event) => {
                event.stopPropagation()
                onSeek(item.startMs)
                item.onSelect?.()
              }}
            >
              <span className="block truncate">{item.label}</span>
              <span className="block truncate opacity-70">
                {msToClock(item.startMs)}
                {item.endMs > item.startMs ? `–${msToClock(item.endMs)}` : ''}
              </span>
            </button>
          )
        })}
        {items.length === 0 ? (
          <span className="absolute inset-0 flex items-center px-2 text-[10px] text-zinc-700">
            No current evidence
          </span>
        ) : null}
        {playheadLeft >= 0 && playheadLeft <= 100 ? (
          <div
            className="pointer-events-none absolute inset-y-0 z-30 w-px bg-violet-200 shadow-[0_0_4px_#c4b5fd]"
            style={{ left: `${playheadLeft}%` }}
          />
        ) : null}
      </div>
    </div>
  )
}

function excerpt(value: string, limit = 44) {
  const normalized = value.replace(/\s+/g, ' ').trim()
  return normalized.length > limit ? `${normalized.slice(0, limit - 1)}…` : normalized
}

function reviewLabel(review: ReviewThreadOut) {
  return excerpt(review.title || review.description || review.subject_type)
}

export function UnifiedReviewTimeline({
  durationMs,
  viewStartMs,
  viewEndMs,
  playheadMs,
  segments,
  faces,
  scenes,
  reviews,
  selectedFaceId,
  onSeek,
  onSelectFace,
  onSelectSegment,
  onViewportChange,
}: {
  durationMs: number
  viewStartMs: number
  viewEndMs: number
  playheadMs: number
  segments: EdSeg[]
  faces: PhotoFaceOut[]
  scenes: SceneEntry[]
  reviews: ReviewThreadOut[]
  selectedFaceId?: string | null
  onSeek(ms: number): void
  onSelectFace?(observationId: string): void
  onSelectSegment(eid: string): void
  onViewportChange(startMs: number, endMs: number): void
}) {
  const timelineRef = useRef<HTMLDivElement>(null)
  const trackRef = useRef<HTMLDivElement>(null)
  const [laneVisibility, setLaneVisibility] = useUiState<LaneVisibility>(
    'editor.lanes.visible',
    DEFAULT_LANE_VISIBILITY,
  )
  const transcriptItems: LaneItem[] = segments
    .filter((segment) => Boolean(segment.text?.trim()))
    .map((segment) => ({
      id: `transcript-${segment.eid}`,
      startMs: segment.start_ms,
      endMs: segment.end_ms,
      label: `${segment.overlap_status === 'none' ? '' : '↔ '}${segment.label}: ${excerpt(segment.text ?? '')}`,
      title: `Transcript · ${segment.label}${segment.overlap_status === 'none' ? '' : ` · overlap ${segment.overlap_status}`} · click to seek and edit`,
      className: 'border-cyan-400/35 bg-cyan-400/15 text-cyan-100',
      onSelect: () => onSelectSegment(segment.eid),
    }))
  const faceItems: LaneItem[] = faces
    .filter((face) => face.observation.start_ms != null)
    .map((face) => ({
      id: `face-${face.observation.id}`,
      startMs: face.observation.start_ms ?? 0,
      endMs: face.observation.end_ms ?? face.observation.start_ms ?? 0,
      label: face.assigned_display_name ?? 'Anonymous face track',
      title: `${face.assigned_display_name ?? 'Anonymous face track'} · ${
        face.observation.quality_score == null
          ? 'quality not scored'
          : `${Math.round(face.observation.quality_score * 100)}% quality`
      }`,
      className: face.assigned_identity_id
        ? `border-fuchsia-400/40 bg-fuchsia-400/15 text-fuchsia-100 ${
          selectedFaceId === face.observation.id ? 'ring-2 ring-fuchsia-200' : ''
        }`
        : `border-zinc-500/50 bg-zinc-500/15 text-zinc-300 ${
          selectedFaceId === face.observation.id ? 'ring-2 ring-zinc-200' : ''
        }`,
      onSelect: () => onSelectFace?.(face.observation.id),
    }))
  const sceneItems: LaneItem[] = scenes.map((scene) => ({
    id: `scene-${scene.index}`,
    startMs: scene.start_ms,
    endMs: scene.end_ms,
    label: `Scene ${scene.index + 1}`,
    title: scene.cut_score == null
      ? `Scene ${scene.index + 1} · program start`
      : `Scene ${scene.index + 1} · cut score ${scene.cut_score.toFixed(3)}`,
    className: scene.index % 2
      ? 'border-blue-400/30 bg-blue-400/10 text-blue-100'
      : 'border-indigo-400/30 bg-indigo-400/10 text-indigo-100',
  }))
  const reviewItems: LaneItem[] = reviews.map((review) => ({
    id: `review-${review.id}`,
    startMs: review.start_ms ?? 0,
    endMs: review.end_ms ?? review.start_ms ?? 0,
    label: reviewLabel(review),
    title: `${review.state.replace('_', ' ')} · ${review.title} · ${review.assigned_to ?? 'unassigned'}`,
    className: review.state === 'reviewed'
      ? 'border-emerald-400/40 bg-emerald-400/15 text-emerald-100'
      : review.state === 'rejected'
        ? 'border-red-400/40 bg-red-400/15 text-red-100'
        : 'border-amber-400/40 bg-amber-400/15 text-amber-100',
  }))
  const lanes: Array<
    Omit<LaneProps, 'viewStartMs' | 'viewEndMs' | 'playheadMs' | 'onSeek'> & { key: LaneKey }
  > = [
    { key: 'scenes', label: 'Scenes', hint: `${sceneItems.length} boundaries`, items: sceneItems },
    { key: 'faces', label: 'Face tracks', hint: `${faceItems.length} visible tracks`, items: faceItems },
    { key: 'transcript', label: 'Transcript', hint: `${transcriptItems.length} spoken spans`, items: transcriptItems },
    { key: 'annotations', label: 'Annotations', hint: `${reviewItems.length} review items`, items: reviewItems },
  ]
  const visibleLanes = lanes.filter((lane) => laneVisibility[lane.key])

  useTimelineWheelZoom({
    targetRef: timelineRef,
    trackRef,
    totalMs: durationMs,
    viewStartMs,
    viewEndMs,
    onViewportChange,
  })

  return (
    <div
      ref={timelineRef}
      className="mt-3 overflow-hidden rounded border border-edge bg-panel2"
      title="Scroll to zoom the review timeline around the cursor"
    >
      <div className="grid grid-cols-[8.5rem_1fr] border-b border-edge bg-panel">
        <div className="border-r border-edge px-2 py-1.5 text-[10px] font-semibold uppercase tracking-wide text-zinc-500">
          Evidence lanes
        </div>
        <div
          ref={trackRef}
          className="flex justify-between px-2 py-1.5 font-mono text-[9px] text-zinc-600"
        >
          <span>{msToClock(viewStartMs)}</span>
          <span>{msToClock(viewStartMs + (viewEndMs - viewStartMs) / 2)}</span>
          <span>{msToClock(viewEndMs)}</span>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-1.5 border-b border-edge bg-panel px-2 py-1.5">
        {lanes.map((lane) => {
          const visible = laneVisibility[lane.key]
          return (
            <button
              key={lane.key}
              type="button"
              aria-pressed={visible}
              className={`rounded-full border px-2 py-0.5 text-[10px] leading-4 transition-colors ${
                visible
                  ? 'border-violet-400/50 bg-violet-400/15 text-violet-200'
                  : 'border-edge text-zinc-500 hover:border-edge2 hover:text-zinc-300'
              }`}
              title={`${visible ? 'Hide' : 'Show'} the ${lane.label} lane`}
              onClick={() => (
                setLaneVisibility({ ...laneVisibility, [lane.key]: !visible })
              )}
            >
              {lane.label}
            </button>
          )
        })}
      </div>
      {visibleLanes.map((lane) => (
        <TimelineLane
          key={lane.key}
          label={lane.label}
          hint={lane.hint}
          items={lane.items}
          viewStartMs={viewStartMs}
          viewEndMs={viewEndMs}
          playheadMs={playheadMs}
          onSeek={onSeek}
        />
      ))}
      {visibleLanes.length === 0 ? (
        <div className="px-3 py-3 text-[10px] text-zinc-600">
          All lanes hidden — toggle a chip above to show evidence.
        </div>
      ) : null}
    </div>
  )
}
