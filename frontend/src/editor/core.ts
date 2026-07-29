// Editor state core: pure segment operations + an undo/redo history hook.
// All times in ms. Segments are kept sorted by start.

import { useCallback, useReducer, useRef, useState } from 'react'
import type { SegmentOut } from '../lib/api'
import { captionIssues } from './captionQa.mjs'
import {
  duplicateAsOverlap,
  overlapQaIssues,
  setOverlapGroupStatus,
} from './overlapQa.mjs'
import { lowTranscriptionConfidenceIssue } from './transcriptionQa.mjs'

export interface EdSeg {
  eid: string
  start_ms: number
  end_ms: number
  label: string
  text: string | null
  confidence: number | null
  transcription_confidence: number | null
  overlap_status: 'none' | 'detected' | 'confirmed'
  overlap_confidence: number | null
  channel_index: number | null
  channel_label: string | null
}

export const MIN_SEGMENT_MS = 60
export const SHORT_SEGMENT_MS = 1000

// Same palette the backend assigns (services/segments.py) — labels stay color-stable.
export const PALETTE = [
  '#FF5252', '#4CAF50', '#2196F3', '#FFC107', '#9C27B0', '#00BCD4', '#FF9800',
  '#3F51B5', '#8BC34A', '#E91E63', '#009688', '#673AB7', '#FFEB3B', '#03A9F4',
  '#FF5722', '#607D8B',
]

let eidCounter = 0
export function newEid(): string {
  eidCounter += 1
  return `e${Date.now().toString(36)}${eidCounter}`
}

export function fromServer(segments: SegmentOut[]): EdSeg[] {
  return sort(
    segments.map((s) => ({
      eid: newEid(),
      start_ms: s.start_ms,
      end_ms: s.end_ms,
      label: s.speaker_label ?? 'SPEAKER_00',
      text: s.text,
      confidence: s.confidence,
      transcription_confidence: s.transcription_confidence,
      overlap_status: s.overlap_status,
      overlap_confidence: s.overlap_confidence,
      channel_index: s.channel_index,
      channel_label: s.channel_label,
    })),
  )
}

function sort(segs: EdSeg[]): EdSeg[] {
  return [...segs].sort((a, b) => a.start_ms - b.start_ms || a.end_ms - b.end_ms)
}

export function updateSpan(segs: EdSeg[], eid: string, start: number, end: number, total: number): EdSeg[] {
  start = Math.max(0, Math.round(start))
  end = Math.min(total, Math.round(end))
  if (end - start < MIN_SEGMENT_MS) return segs
  return sort(segs.map((s) => (s.eid === eid ? { ...s, start_ms: start, end_ms: end } : s)))
}

export function nudge(
  segs: EdSeg[], eid: string, edge: 'start' | 'end', delta: number, total: number,
): EdSeg[] {
  const s = segs.find((x) => x.eid === eid)
  if (!s) return segs
  return edge === 'start'
    ? updateSpan(segs, eid, s.start_ms + delta, s.end_ms, total)
    : updateSpan(segs, eid, s.start_ms, s.end_ms + delta, total)
}

export function setLabel(segs: EdSeg[], eid: string, label: string): EdSeg[] {
  return segs.map((s) => (s.eid === eid ? { ...s, label } : s))
}

export function renameLabel(segs: EdSeg[], from: string, to: string): EdSeg[] {
  return segs.map((s) => (s.label === from ? { ...s, label: to } : s))
}

export function setText(segs: EdSeg[], eid: string, text: string): EdSeg[] {
  return segs.map((s) => (
    s.eid === eid
      ? { ...s, text: text || null, transcription_confidence: null }
      : s
  ))
}

export function remove(segs: EdSeg[], eid: string): EdSeg[] {
  return segs.filter((s) => s.eid !== eid)
}

export function addAt(segs: EdSeg[], t: number, label: string, total: number): EdSeg[] {
  const start = Math.max(0, Math.min(Math.round(t), total - MIN_SEGMENT_MS))
  const end = Math.min(start + 2000, total)
  return sort([
    ...segs,
    {
      eid: newEid(),
      start_ms: start,
      end_ms: end,
      label,
      text: null,
      confidence: null,
      transcription_confidence: null,
      overlap_status: 'none',
      overlap_confidence: null,
      channel_index: null,
      channel_label: null,
    },
  ])
}

export function setOverlapStatus(
  segs: EdSeg[],
  eid: string,
  status: 'none' | 'confirmed',
): EdSeg[] {
  return setOverlapGroupStatus(segs, eid, status)
}

export function addOverlappingSpeaker(
  segs: EdSeg[],
  eid: string,
  label: string,
): EdSeg[] {
  return duplicateAsOverlap(segs, eid, label, newEid())
}

/** Split the segment containing (or given as) eid at time t. Text stays on the left half. */
export function splitAt(segs: EdSeg[], eid: string, t: number): { segs: EdSeg[]; right: string } | null {
  const s = segs.find((x) => x.eid === eid)
  if (!s) return null
  const cut = Math.round(t)
  if (cut - s.start_ms < MIN_SEGMENT_MS || s.end_ms - cut < MIN_SEGMENT_MS) return null
  const right: EdSeg = {
    ...s,
    eid: newEid(),
    start_ms: cut,
    text: null,
    transcription_confidence: null,
  }
  const left: EdSeg = { ...s, end_ms: cut }
  return {
    segs: sort(segs.flatMap((x) => (x.eid === eid ? [left, right] : [x]))),
    right: right.eid,
  }
}

/** Merge with the nearest FOLLOWING segment of the same label. */
export function mergeWithNext(segs: EdSeg[], eid: string): EdSeg[] | null {
  const ordered = sort(segs)
  const idx = ordered.findIndex((s) => s.eid === eid)
  if (idx < 0) return null
  const me = ordered[idx]
  const next = ordered.slice(idx + 1).find((s) => s.label === me.label)
  if (!next) return null
  const merged: EdSeg = {
    ...me,
    end_ms: Math.max(me.end_ms, next.end_ms),
    text: [me.text, next.text].filter(Boolean).join(' ') || null,
    overlap_status: 'none',
    overlap_confidence: null,
    transcription_confidence: (
      me.transcription_confidence == null
        ? next.transcription_confidence
        : next.transcription_confidence == null
          ? me.transcription_confidence
          : (
              me.transcription_confidence * (me.end_ms - me.start_ms)
              + next.transcription_confidence * (next.end_ms - next.start_ms)
            ) / (
              me.end_ms - me.start_ms
              + next.end_ms - next.start_ms
            )
    ),
  }
  return sort(ordered.filter((s) => s.eid !== next.eid).map((s) => (s.eid === eid ? merged : s)))
}

export function segmentAt(segs: EdSeg[], t: number): EdSeg | undefined {
  return segs.find((s) => s.start_ms <= t && t < s.end_ms)
}

// ---------- QA ----------

export interface QaIssue {
  kind:
    | 'detected_overlap'
    | 'unmarked_overlap'
    | 'same_speaker_overlap'
    | 'orphan_overlap'
    | 'short'
    | 'caption_duration'
    | 'caption_line'
    | 'caption_speed'
    | 'caption_lines'
    | 'low_transcription_confidence'
  eids: string[]
  at_ms: number
  detail: string
}

export function computeQa(segs: EdSeg[]): QaIssue[] {
  const issues: QaIssue[] = [...overlapQaIssues(segs)]
  const ordered = sort(segs)
  for (let i = 0; i < ordered.length; i++) {
    const a = ordered[i]
    if (a.end_ms - a.start_ms < SHORT_SEGMENT_MS) {
      issues.push({
        kind: 'short',
        eids: [a.eid],
        at_ms: a.start_ms,
        detail: `${a.label}: ${a.end_ms - a.start_ms}ms segment (may be too short to use)`,
      })
    }
    for (const issue of captionIssues(a)) {
      issues.push({
        kind: issue.kind,
        eids: [a.eid],
        at_ms: a.start_ms,
        detail: `${a.label}: ${issue.detail}`,
      })
    }
    const transcriptionIssue = lowTranscriptionConfidenceIssue(a)
    if (transcriptionIssue) {
      issues.push({
        ...transcriptionIssue,
        eids: [a.eid],
      })
    }
  }
  return issues.sort((x, y) => x.at_ms - y.at_ms)
}

// ---------- History hook ----------

export function useEditorHistory() {
  const [segments, setSegmentsRaw] = useState<EdSeg[]>([])
  const past = useRef<EdSeg[][]>([])
  const future = useRef<EdSeg[][]>([])
  // Undo depth (past length) at which segments match the saved baseline, so
  // undoing back to it clears dirty. Negative once that state is unreachable.
  const savedDepth = useRef(0)
  const [, bump] = useReducer((x: number) => x + 1, 0)
  const [dirty, setDirty] = useState(false)

  const loadBaseline = useCallback((segs: EdSeg[]) => {
    past.current = []
    future.current = []
    savedDepth.current = 0
    setSegmentsRaw(segs)
    setDirty(false)
    bump()
  }, [])

  const commit = useCallback(
    (next: EdSeg[] | ((prev: EdSeg[]) => EdSeg[] | null)) => {
      setSegmentsRaw((prev) => {
        const resolved = typeof next === 'function' ? next(prev) : next
        if (resolved === null || resolved === prev) return prev
        // The saved state becomes unreachable if it lived in the redo stack.
        if (savedDepth.current > past.current.length) savedDepth.current = -1
        past.current.push(prev)
        if (past.current.length > 200) {
          past.current.shift()
          savedDepth.current -= 1
        }
        future.current = []
        setDirty(true)
        bump()
        return resolved
      })
    },
    [],
  )

  const undo = useCallback(() => {
    setSegmentsRaw((prev) => {
      const last = past.current.pop()
      if (!last) return prev
      future.current.push(prev)
      setDirty(past.current.length !== savedDepth.current)
      bump()
      return last
    })
  }, [])

  const redo = useCallback(() => {
    setSegmentsRaw((prev) => {
      const next = future.current.pop()
      if (!next) return prev
      past.current.push(prev)
      setDirty(past.current.length !== savedDepth.current)
      bump()
      return next
    })
  }, [])

  return {
    segments,
    dirty,
    canUndo: past.current.length > 0,
    canRedo: future.current.length > 0,
    loadBaseline,
    commit,
    undo,
    redo,
  }
}

// ---------- Colors ----------

export function buildColorMap(
  segs: EdSeg[], serverColors: Map<string, string>,
): Map<string, string> {
  const map = new Map<string, string>()
  let next = 0
  for (const s of segs) {
    if (map.has(s.label)) continue
    const server = serverColors.get(s.label)
    if (server) {
      map.set(s.label, server)
    } else {
      map.set(s.label, PALETTE[(serverColors.size + next) % PALETTE.length])
      next += 1
    }
  }
  return map
}

export function hexToRgba(hex: string, alpha: number): string {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex)
  if (!m) return hex
  return `rgba(${parseInt(m[1], 16)}, ${parseInt(m[2], 16)}, ${parseInt(m[3], 16)}, ${alpha})`
}
