// Wavesurfer v7 wrapper: a fixed, full-duration overview with per-speaker color
// masks and a draggable viewport bracket. It never zooms — precision editing
// happens in the rails below, which share the same viewport state.

import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useRef,
} from 'react'
import type { PointerEvent as ReactPointerEvent, WheelEvent as ReactWheelEvent } from 'react'
import WaveSurfer from 'wavesurfer.js'
import RegionsPlugin from 'wavesurfer.js/dist/plugins/regions.js'
import { audioUrl } from '../lib/api'
import type { PeaksData } from '../lib/api'
import { hexToRgba } from './core'
import type { EdSeg } from './core'
import { timelineWheelDelta } from './timelineViewport.mjs'

type Region = ReturnType<InstanceType<typeof RegionsPlugin>['addRegion']>

export interface WaveformHandle {
  play(): void
  pause(): void
  isPlaying(): boolean
  setTime(seconds: number): void
  getTime(): number
}

interface Props {
  mediaId: string
  peaks: PeaksData
  segments: EdSeg[]
  selected: string | null
  colorOf(label: string): string
  onSelect(eid: string): void
  onTime(seconds: number): void
  onPlayState(playing: boolean): void
  /** Seek here once the waveform is ready (deep links with ?t=). */
  initialTimeS?: number
  viewStartMs: number
  viewEndMs: number
  totalMs: number
  onViewportChange(startMs: number, endMs: number): void
}

const MIN_VIEW_MS = 500

type BracketDrag = {
  pointerId: number
  mode: 'move' | 'left' | 'right'
  originX: number
  originStart: number
  originEnd: number
}

export const Waveform = forwardRef<WaveformHandle, Props>(function Waveform(
  {
    mediaId, peaks, segments, selected, colorOf, onSelect, onTime, onPlayState,
    initialTimeS, viewStartMs, viewEndMs, totalMs, onViewportChange,
  },
  ref,
) {
  const wrapperRef = useRef<HTMLDivElement>(null)
  const containerRef = useRef<HTMLDivElement>(null)
  const wsRef = useRef<WaveSurfer | null>(null)
  const regionsRef = useRef<InstanceType<typeof RegionsPlugin> | null>(null)
  const dragRef = useRef<BracketDrag | null>(null)

  // Latest callbacks/values without re-creating wavesurfer.
  const cbs = useRef({ onSelect, onTime, onPlayState, onViewportChange, initialTimeS })
  cbs.current = { onSelect, onTime, onPlayState, onViewportChange, initialTimeS }
  const viewRef = useRef({ start: viewStartMs, end: viewEndMs, total: totalMs })
  viewRef.current = { start: viewStartMs, end: viewEndMs, total: totalMs }

  useEffect(() => {
    if (!containerRef.current) return
    const finest = peaks.levels[0]
    const data = new Float32Array(finest.max.length)
    for (let i = 0; i < finest.max.length; i++) data[i] = finest.max[i] / 127
    const duration = peaks.duration_ms / 1000

    const regions = RegionsPlugin.create()
    const ws = WaveSurfer.create({
      container: containerRef.current,
      url: audioUrl(mediaId, 'proxy_wav'),
      peaks: [data],
      duration,
      height: 112,
      waveColor: '#52525b',
      progressColor: '#8b5cf6',
      cursorColor: '#e4e4e7',
      cursorWidth: 1,
      normalize: false,
      autoScroll: false,
      autoCenter: false,
      minPxPerSec: 0,
      plugins: [regions],
    })
    wsRef.current = ws
    regionsRef.current = regions

    ws.on('ready', () => {
      const t = cbs.current.initialTimeS
      if (t != null && t > 0) {
        ws.setTime(t)
        cbs.current.onTime(t)
      }
    })
    ws.on('timeupdate', (t: number) => cbs.current.onTime(t))
    ws.on('interaction', (t: number) => cbs.current.onTime(t))
    ws.on('play', () => cbs.current.onPlayState(true))
    ws.on('pause', () => cbs.current.onPlayState(false))
    ws.on('finish', () => cbs.current.onPlayState(false))

    regions.on('region-clicked', (region: Region, e: MouseEvent) => {
      e.stopPropagation()
      cbs.current.onSelect(region.id)
    })

    return () => {
      ws.destroy()
      wsRef.current = null
      regionsRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mediaId, peaks])

  // Reconcile the color masks to editor state (read-only at overview scale).
  useEffect(() => {
    const regions = regionsRef.current
    if (!regions) return
    const existing = new Map<string, Region>()
    for (const r of regions.getRegions()) existing.set(r.id, r)
    const wanted = new Set(segments.map((s) => s.eid))

    for (const [id, r] of existing) {
      if (!wanted.has(id)) r.remove()
    }
    for (const s of segments) {
      const color = hexToRgba(
        colorOf(s.label),
        s.eid === selected ? 0.45 : s.overlap_status === 'none' ? 0.2 : 0.34,
      )
      const start = s.start_ms / 1000
      const end = s.end_ms / 1000
      const r = existing.get(s.eid)
      if (r) {
        if (
          Math.abs(r.start - start) > 0.0005 ||
          Math.abs(r.end - end) > 0.0005 ||
          r.color !== color
        ) {
          r.setOptions({ start, end, color })
        }
      } else {
        regions.addRegion({ id: s.eid, start, end, color, drag: false, resize: false })
      }
    }
  }, [segments, selected, colorOf])

  useImperativeHandle(ref, (): WaveformHandle => ({
    play: () => void wsRef.current?.play(),
    pause: () => wsRef.current?.pause(),
    isPlaying: () => wsRef.current?.isPlaying() ?? false,
    setTime: (s: number) => wsRef.current?.setTime(s),
    getTime: () => wsRef.current?.getCurrentTime() ?? 0,
  }))

  // ---------- viewport bracket ----------

  const clampViewport = (start: number, end: number): [number, number] => {
    const total = viewRef.current.total
    const span = Math.min(Math.max(end - start, MIN_VIEW_MS), total)
    const s = Math.max(0, Math.min(start, total - span))
    return [Math.round(s), Math.round(s + span)]
  }

  const beginDrag = (mode: BracketDrag['mode']) => (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return
    event.preventDefault()
    event.stopPropagation()
    event.currentTarget.setPointerCapture(event.pointerId)
    dragRef.current = {
      pointerId: event.pointerId,
      mode,
      originX: event.clientX,
      originStart: viewRef.current.start,
      originEnd: viewRef.current.end,
    }
  }

  const moveDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current
    const rect = wrapperRef.current?.getBoundingClientRect()
    if (!drag || !rect || rect.width <= 0) return
    const { total } = viewRef.current
    const deltaMs = ((event.clientX - drag.originX) / rect.width) * total
    if (drag.mode === 'move') {
      const span = drag.originEnd - drag.originStart
      const start = Math.max(0, Math.min(drag.originStart + deltaMs, total - span))
      cbs.current.onViewportChange(Math.round(start), Math.round(start + span))
    } else if (drag.mode === 'left') {
      const start = Math.min(drag.originStart + deltaMs, drag.originEnd - MIN_VIEW_MS)
      cbs.current.onViewportChange(...clampViewport(Math.max(0, start), drag.originEnd))
    } else {
      const end = Math.max(drag.originEnd + deltaMs, drag.originStart + MIN_VIEW_MS)
      cbs.current.onViewportChange(...clampViewport(drag.originStart, Math.min(total, end)))
    }
  }

  const endDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (dragRef.current?.pointerId === event.pointerId) dragRef.current = null
  }

  const onWheel = (event: ReactWheelEvent<HTMLDivElement>) => {
    const rect = wrapperRef.current?.getBoundingClientRect()
    if (!rect || rect.width <= 0) return
    const delta = timelineWheelDelta(event)
    if (!delta) return
    event.preventDefault()
    const { total } = viewRef.current
    const centerMs = ((event.clientX - rect.left) / rect.width) * total
    const factor = delta > 0 ? 1.3 : 1 / 1.3
    const span = (viewRef.current.end - viewRef.current.start) * factor
    const ratio = (centerMs - viewRef.current.start) / (viewRef.current.end - viewRef.current.start)
    cbs.current.onViewportChange(...clampViewport(centerMs - span * ratio, centerMs - span * ratio + span))
  }

  const zoomed = totalMs > 0 && viewEndMs - viewStartMs < totalMs - 1
  const leftPct = totalMs > 0 ? (viewStartMs / totalMs) * 100 : 0
  const widthPct = totalMs > 0 ? ((viewEndMs - viewStartMs) / totalMs) * 100 : 100

  return (
    <div ref={wrapperRef} className="relative" onWheel={onWheel}>
      <div ref={containerRef} className="w-full" />
      {zoomed ? (
        <>
          <div
            className="pointer-events-none absolute inset-y-0 left-0 bg-black/45"
            style={{ width: `${leftPct}%` }}
          />
          <div
            className="pointer-events-none absolute inset-y-0 right-0 bg-black/45"
            style={{ width: `${Math.max(0, 100 - leftPct - widthPct)}%` }}
          />
          <div
            className="absolute inset-y-0 z-10 cursor-grab rounded-sm border-2 border-violet-300/80 active:cursor-grabbing"
            style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
            title="Drag to pan the rails · drag an edge to zoom · scroll to zoom"
            onPointerDown={beginDrag('move')}
            onPointerMove={moveDrag}
            onPointerUp={endDrag}
            onPointerCancel={endDrag}
          >
            <div
              className="absolute inset-y-0 -left-1 w-2 cursor-ew-resize rounded-sm bg-violet-300/70"
              onPointerDown={beginDrag('left')}
              onPointerMove={moveDrag}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
            />
            <div
              className="absolute inset-y-0 -right-1 w-2 cursor-ew-resize rounded-sm bg-violet-300/70"
              onPointerDown={beginDrag('right')}
              onPointerMove={moveDrag}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
            />
          </div>
        </>
      ) : null}
    </div>
  )
})
