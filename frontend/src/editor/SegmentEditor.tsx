// The segment editor (PLAN.md §6.1), embeddable in the media page shell.
// One shared viewport drives the rails, the time ruler and the overview
// bracket; the top waveform is a fixed full-file overview with speaker masks.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { API_BASE, api } from '../lib/api'
import type {
  MediaDetailOut,
  PeaksData,
  PhotoFaceOut,
  RevisionOut,
  ReviewThreadOut,
  SegmentsResponse,
  SpeakerOut,
} from '../lib/api'
import { msToClock } from '../lib/format'
import { showToast } from '../lib/toast'
import { useUiState } from '../lib/uiState'
import { Loading, ErrorNote } from '../components/bits'
import { StatusChip } from '../components/StatusChip'
import { TextPromptDialog } from '../components/Dialog'
import { Waveform } from './Waveform'
import type { WaveformHandle } from './Waveform'
import { SpeakerLanes } from './SpeakerLanes'
import { TimelineScrubber } from './TimelineScrubber'
import { SegmentPanel } from './SegmentPanel'
import { QaPanel } from './QaPanel'
import { UnifiedReviewTimeline } from './UnifiedReviewTimeline'
import type { SceneEntry } from './UnifiedReviewTimeline'
import { useEditorKeys, KEY_HELP } from './useEditorKeys'
import * as core from './core'
import type { EdSeg } from './core'

const MIN_VIEW_MS = 500

interface SceneIndex {
  schema: 'identity-media-studio.video-scenes.v1'
  duration_ms: number
  entries: SceneEntry[]
}

export function SegmentEditor({ mediaId, initialTimeMs }: { mediaId: string; initialTimeMs?: number }) {
  const id = mediaId
  const qc = useQueryClient()

  const media = useQuery({
    queryKey: ['media', id],
    queryFn: () => api.get<MediaDetailOut>(`/media/${id}`),
  })
  const peaks = useQuery({
    queryKey: ['peaks', id],
    queryFn: () => api.get<PeaksData>(`/media/${id}/audio?kind=peaks`),
    staleTime: Infinity,
  })
  const segmentsQuery = useQuery({
    queryKey: ['segments', id],
    queryFn: () => api.get<SegmentsResponse>(`/media/${id}/segments`),
  })
  const revisions = useQuery({
    queryKey: ['revisions', id],
    queryFn: () => api.get<RevisionOut[]>(`/media/${id}/revisions`),
  })
  const projectSpeakers = useQuery({
    queryKey: ['speakers', media.data?.project_id],
    queryFn: () => api.get<SpeakerOut[]>(`/projects/${media.data!.project_id}/speakers`),
    enabled: !!media.data?.project_id,
  })
  const localSpeakers = useMemo(
    () => (projectSpeakers.data ?? []).filter((speaker) => speaker.media_file_id === id),
    [id, projectSpeakers.data],
  )
  const isVideo = media.data?.kind === 'video' || media.data?.kind === 'compound'
  const sceneIndexAsset = media.data?.assets.find((asset) => asset.kind === 'scene_index')
  const videoAsset = media.data?.assets.find((asset) => asset.kind === 'video_proxy')
    ?? media.data?.assets.find((asset) => asset.kind === 'source')
  const posterAsset = media.data?.assets.find((asset) => asset.kind === 'poster_frame')
  const scenes = useQuery({
    queryKey: ['scene-index', sceneIndexAsset?.id],
    queryFn: () => api.get<SceneIndex>(
      `/assets/${sceneIndexAsset?.id}/download?inline=true`,
    ),
    enabled: isVideo && !!sceneIndexAsset?.id,
    staleTime: Infinity,
  })
  const faceTracks = useQuery({
    queryKey: ['photo-faces', id],
    queryFn: () => api.get<PhotoFaceOut[]>(`/media/${id}/faces`),
    enabled: isVideo,
    refetchInterval: 5000,
  })
  const reviews = useQuery({
    queryKey: ['media-reviews', id],
    queryFn: () => api.get<ReviewThreadOut[]>(`/reviews?media_file_id=${id}&limit=500`),
  })
  // Peaks appear when ingest finishes — retry once the media flips to ready.
  useEffect(() => {
    if (media.data?.status === 'ready' && peaks.isError) void peaks.refetch()
  }, [media.data?.status, peaks.isError, peaks])

  const history = core.useEditorHistory()
  const { segments, dirty, commit } = history
  const [selected, setSelected] = useState<string | null>(null)
  const [selectedFaceId, setSelectedFaceId] = useState<string | null>(null)
  const [playing, setPlaying] = useState(false)
  const [timeMs, setTimeMs] = useState(initialTimeMs ?? 0)
  const [solo, setSolo] = useState<Set<string>>(new Set())
  const [showHelp, setShowHelp] = useState(false)
  const [serverMoved, setServerMoved] = useState(false)
  const [newSpeakerLabel, setNewSpeakerLabel] = useState('')
  const [speakerPrompt, setSpeakerPrompt] = useState<
    { mode: 'rename'; from: string } | { mode: 'new'; eid: string } | null
  >(null)
  const [showSaveDialog, setShowSaveDialog] = useState(false)
  const [hintDismissed, setHintDismissed] = useUiState('hint.segmentEditor', false)

  const waveRef = useRef<WaveformHandle>(null)
  const videoRef = useRef<HTMLVideoElement>(null)
  const auditionEnd = useRef<number | null>(null)
  const baselineRev = useRef<string | null>(null)
  const lastTimePaint = useRef(0)

  const totalMs = peaks.data?.duration_ms ?? media.data?.duration_ms ?? 0
  const selectedFace = (faceTracks.data ?? []).find(
    (face) => face.observation.id === selectedFaceId,
  )
  const selectedFaceSamples = selectedFace
    && Array.isArray(selectedFace.observation.meta.sampled_observations)
    ? selectedFace.observation.meta.sampled_observations.length
    : 0

  // ---------- shared viewport (null = whole file) ----------

  const [view, setView] = useState<{ start: number; end: number } | null>(null)
  const totalRef = useRef(totalMs)
  totalRef.current = totalMs
  const viewRef = useRef(view)
  viewRef.current = view
  const viewStart = view?.start ?? 0
  const viewEnd = view?.end ?? Math.max(totalMs, 1)

  const setViewport = useCallback((start: number, end: number) => {
    const total = totalRef.current
    if (total <= 0) return
    const span = Math.min(Math.max(end - start, MIN_VIEW_MS), total)
    const s = Math.max(0, Math.min(start, total - span))
    if (s <= 0 && s + span >= total) setView(null)
    else setView({ start: Math.round(s), end: Math.round(s + span) })
  }, [])

  const zoomBy = useCallback((factor: number, centerMs?: number) => {
    const total = totalRef.current
    if (total <= 0) return
    const v = viewRef.current ?? { start: 0, end: total }
    const span = v.end - v.start
    const center = centerMs ?? Math.min(Math.max(0, timeMs), total)
    const inWindow = center >= v.start && center <= v.end
    const anchor = inWindow ? center : (v.start + v.end) / 2
    const ratio = (anchor - v.start) / span
    const nextSpan = span * factor
    setViewport(anchor - nextSpan * ratio, anchor - nextSpan * ratio + nextSpan)
  }, [setViewport, timeMs])

  // ---------- transport callbacks ----------

  const soloRef = useRef(solo)
  soloRef.current = solo
  const segsRef = useRef<EdSeg[]>(segments)
  segsRef.current = segments

  const onTime = useCallback((seconds: number) => {
    const t = seconds * 1000
    const video = videoRef.current
    if (video && Math.abs(video.currentTime - seconds) > 0.2) {
      video.currentTime = seconds
    }
    const now = performance.now()
    if (now - lastTimePaint.current > 100) {
      lastTimePaint.current = now
      setTimeMs(t)
      // Keep the playhead inside a zoomed window (follow mode).
      const v = viewRef.current
      if (v && (t > v.end || t < v.start)) {
        const span = v.end - v.start
        const total = totalRef.current
        const start = Math.max(0, Math.min(t - span * 0.1, total - span))
        setView({ start: Math.round(start), end: Math.round(start + span) })
      }
    }
    if (auditionEnd.current !== null && t >= auditionEnd.current) {
      auditionEnd.current = null
      waveRef.current?.pause()
    }
    const soloSet = soloRef.current
    if (soloSet.size > 0 && waveRef.current?.isPlaying()) {
      const inSolo = segsRef.current.some(
        (s) => soloSet.has(s.label) && s.start_ms <= t && t < s.end_ms,
      )
      if (!inSolo) {
        const next = segsRef.current
          .filter((s) => soloSet.has(s.label) && s.start_ms > t)
          .sort((a, b) => a.start_ms - b.start_ms)[0]
        if (next) waveRef.current?.setTime(next.start_ms / 1000)
        else waveRef.current?.pause()
      }
    }
  }, [])

  const seekToMs = useCallback((ms: number) => {
    const clamped = Math.min(Math.max(ms, 0), totalRef.current)
    waveRef.current?.setTime(clamped / 1000)
    if (videoRef.current) videoRef.current.currentTime = clamped / 1000
    setTimeMs(clamped)
  }, [])

  const onTransportState = useCallback((nextPlaying: boolean) => {
    setPlaying(nextPlaying)
    const video = videoRef.current
    if (!video) return
    if (nextPlaying) {
      video.currentTime = waveRef.current?.getTime() ?? video.currentTime
      void video.play().catch(() => undefined)
    } else {
      video.pause()
    }
  }, [])

  // Deep links (?t=) can arrive while the editor is already mounted.
  const appliedSeek = useRef(initialTimeMs)
  useEffect(() => {
    if (initialTimeMs != null && initialTimeMs !== appliedSeek.current) {
      appliedSeek.current = initialTimeMs
      seekToMs(initialTimeMs)
    }
  }, [initialTimeMs, seekToMs])

  // Adopt server segments when we have no local edits; flag divergence otherwise.
  useEffect(() => {
    const data = segmentsQuery.data
    if (!data) return
    const revId = data.revision?.id ?? 'none'
    if (revId === baselineRev.current) return
    if (!dirty) {
      baselineRev.current = revId
      history.loadBaseline(core.fromServer(data.segments))
      setSelected(null)
      setServerMoved(false)
    } else {
      setServerMoved(true)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [segmentsQuery.data, dirty])

  useEffect(() => {
    const handler = (e: BeforeUnloadEvent) => {
      if (dirty) e.preventDefault()
    }
    window.addEventListener('beforeunload', handler)
    return () => window.removeEventListener('beforeunload', handler)
  }, [dirty])

  const serverColors = useMemo(() => {
    const map = new Map<string, string>()
    for (const s of localSpeakers) if (s.color) map.set(s.label, s.color)
    return map
  }, [localSpeakers])
  const colorMap = useMemo(() => core.buildColorMap(segments, serverColors), [segments, serverColors])
  const colorOf = useCallback(
    (label: string) => colorMap.get(label) ?? serverColors.get(label) ?? core.PALETTE[0],
    [colorMap, serverColors],
  )
  const labels = useMemo(() => {
    const all = new Set(localSpeakers.map((speaker) => speaker.label))
    for (const segment of segments) all.add(segment.label)
    return [...all].sort()
  }, [localSpeakers, segments])
  const selectedSeg = segments.find((s) => s.eid === selected) ?? null
  const issues = useMemo(() => core.computeQa(segments), [segments])

  // ---------- mutations ----------

  const createSpeaker = useMutation({
    mutationFn: (label: string) => {
      const projectId = media.data?.project_id
      if (!projectId) throw new Error('This media file is not attached to a project.')
      return api.post<SpeakerOut>(`/projects/${projectId}/speakers`, { label, media_file_id: id })
    },
    onSuccess: (speaker) => {
      qc.setQueryData<SpeakerOut[]>(['speakers', speaker.project_id], (current = []) =>
        [...current.filter((item) => item.id !== speaker.id), speaker]
          .sort((a, b) => a.label.localeCompare(b.label)),
      )
      setNewSpeakerLabel('')
    },
  })

  const renameSpeaker = useMutation({
    mutationFn: ({ id: speakerId, label }: { id: string; label: string }) =>
      api.patch<SpeakerOut>(`/speakers/${speakerId}`, { label }),
    onSuccess: (speaker) => {
      qc.setQueryData<SpeakerOut[]>(['speakers', speaker.project_id], (current = []) =>
        current.map((item) => item.id === speaker.id ? speaker : item)
          .sort((a, b) => a.label.localeCompare(b.label)),
      )
    },
  })

  const save = useMutation({
    mutationFn: (revisionNote?: string) =>
      api.post<SegmentsResponse>(`/media/${id}/segments`, {
        segments: segments.map((s) => ({
          start_ms: s.start_ms,
          end_ms: s.end_ms,
          speaker_label: s.label,
          text: s.text ?? undefined,
          confidence: s.confidence ?? undefined,
          overlap_status: s.overlap_status,
          overlap_confidence: s.overlap_confidence ?? undefined,
          channel_index: s.channel_index,
          channel_label: s.channel_label,
        })),
        note: revisionNote?.trim() || 'editor save',
      }),
    onSuccess: (data) => {
      baselineRev.current = data.revision?.id ?? 'none'
      history.loadBaseline(core.fromServer(data.segments))
      setServerMoved(false)
      qc.invalidateQueries({ queryKey: ['revisions', id] })
      qc.invalidateQueries({ queryKey: ['media', id] })
      qc.invalidateQueries({ queryKey: ['speakers'] })
    },
  })

  const restore = useMutation({
    mutationFn: (rev: number) => api.post<RevisionOut>(`/media/${id}/revisions/${rev}/restore`),
    onSuccess: () => {
      baselineRev.current = null
      qc.invalidateQueries({ queryKey: ['segments', id] })
      qc.invalidateQueries({ queryKey: ['revisions', id] })
    },
  })

  // ---------- edit handlers ----------

  const doSplit = useCallback(
    (eid?: string) => {
      const t = (waveRef.current?.getTime() ?? 0) * 1000
      const target = eid ?? selected ?? core.segmentAt(segsRef.current, t)?.eid
      if (!target) return
      // Pre-check so a rejected split surfaces feedback instead of silently no-oping.
      if (!core.splitAt(segsRef.current, target, t)) {
        showToast('info', "Can't split here — each side must be at least 60 ms.")
        return
      }
      commit((prev) => {
        const result = core.splitAt(prev, target, t)
        if (result) setSelected(result.right)
        return result?.segs ?? null
      })
    },
    [commit, selected],
  )

  const doMergeNext = useCallback(
    (eid?: string) => {
      const target = eid ?? selected
      if (!target) return
      // Pre-check so a rejected merge surfaces feedback instead of silently no-oping.
      if (!core.mergeWithNext(segsRef.current, target)) {
        showToast('info', 'No following segment from the same speaker to merge with.')
        return
      }
      commit((prev) => core.mergeWithNext(prev, target))
    },
    [commit, selected],
  )

  const promptRename = useCallback((from: string) => {
    setSpeakerPrompt({ mode: 'rename', from })
  }, [])

  const promptNewLabel = useCallback((eid: string) => {
    setSpeakerPrompt({ mode: 'new', eid })
  }, [])

  const audition = useCallback((eid?: string) => {
    const seg = segsRef.current.find((s) => s.eid === (eid ?? selected))
    if (!seg) return
    auditionEnd.current = seg.end_ms
    waveRef.current?.setTime(seg.start_ms / 1000)
    waveRef.current?.play()
  }, [selected])

  const addSegmentAtPlayhead = useCallback((speakerLabel?: string) => {
    const label = speakerLabel ?? selectedSeg?.label ?? labels[0]
    if (!label) return
    const t = (waveRef.current?.getTime() ?? 0) * 1000
    commit((prev) => core.addAt(prev, t, label, totalMs))
  }, [commit, labels, selectedSeg?.label, totalMs])

  useEditorKeys({
    togglePlay: () => (waveRef.current?.isPlaying() ? waveRef.current.pause() : waveRef.current?.play()),
    undo: history.undo,
    redo: history.redo,
    save: () => !save.isPending && dirty && save.mutate('editor save'),
    split: () => doSplit(),
    mergeNext: () => doMergeNext(),
    addAtPlayhead: () => addSegmentAtPlayhead(),
    audition: () => audition(),
    deleteSelected: () => {
      if (!selected) return
      commit((prev) => core.remove(prev, selected))
      setSelected(null)
    },
    nudge: (edge, delta) => selected && commit((prev) => core.nudge(prev, selected, edge, delta, totalMs)),
    assignLabelIndex: (i) => selected && labels[i] && commit((prev) => core.setLabel(prev, selected, labels[i])),
    clearSelection: () => setSelected(null),
    zoomIn: () => zoomBy(1 / 1.6),
    zoomOut: () => zoomBy(1.6),
    zoomFit: () => setView(null),
  })

  if (media.isLoading || peaks.isLoading || segmentsQuery.isLoading) return <Loading />
  if (media.error) return <ErrorNote error={media.error} />
  if (peaks.error || !peaks.data) {
    const status = media.data?.status
    if (status && status !== 'ready') {
      return (
        <div className="card flex items-center gap-3 px-4 py-6 text-sm text-zinc-400">
          <StatusChip status={status} />
          <span>
            Waveform not ready yet — the editor unlocks automatically once this file finishes
            ingesting.
          </span>
        </div>
      )
    }
    return <ErrorNote error={new Error('No waveform peaks — re-run ingest for this file.')} />
  }
  if (!media.data) return null

  const spanMs = viewEnd - viewStart
  const zoomed = view !== null

  return (
    <div className="flex flex-col gap-3">
      {/* toolbar */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="text-[11px] text-zinc-500">
          {segmentsQuery.data?.revision
            ? `rev ${segmentsQuery.data.revision.rev} · ${segmentsQuery.data.revision.author}`
            : 'no revision yet'}
          {dirty && <span className="ml-2 text-amber-300">● unsaved changes</span>}
        </div>
        <div className="ml-auto flex items-center gap-2">
          {serverMoved && (
            <button
              className="btn border-amber-400/40 text-amber-300"
              onClick={() => {
                baselineRev.current = null
                history.loadBaseline([])
                qc.invalidateQueries({ queryKey: ['segments', id] })
              }}
              title="A newer revision exists on the server (e.g. a job finished). Discard local edits and load it."
            >
              server changed — reload
            </button>
          )}
          <button className="btn" onClick={history.undo} disabled={!history.canUndo} title="Ctrl+Z">
            ↩ undo
          </button>
          <button className="btn" onClick={history.redo} disabled={!history.canRedo} title="Ctrl+Y">
            redo ↪
          </button>
          <button
            className="btn btn-accent"
            disabled={!dirty || save.isPending}
            onClick={() => setShowSaveDialog(true)}
            title="Ctrl+S"
          >
            {save.isPending ? 'Saving…' : 'Save revision'}
          </button>
          <button className="btn" onClick={() => setShowHelp((v) => !v)} title="Keyboard shortcuts">
            ?
          </button>
        </div>
      </div>

      {!hintDismissed && (
        <div className="rounded-lg border border-sky-400/30 bg-sky-400/10 px-3 py-2 text-xs text-sky-200">
          <div className="flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <div className="font-semibold">New here? Three things to know</div>
              <div className="mt-1 space-y-0.5 text-sky-200/80">
                <div>① Click a block in the speaker rails to select it — edit its text and speaker below.</div>
                <div>② Drag a block's edges to fix timing; drag the whole block to another rail to change who said it.</div>
                <div>③ Press ? for every keyboard shortcut. Ctrl+S saves a revision.</div>
              </div>
            </div>
            <button
              type="button"
              className="btn shrink-0 border-sky-400/40 text-sky-200"
              onClick={() => setHintDismissed(true)}
            >
              Got it
            </button>
          </div>
        </div>
      )}

      {save.error && <ErrorNote error={save.error} />}
      {showHelp && (
        <div className="grid grid-cols-2 gap-x-6 gap-y-1 rounded-md border border-edge bg-panel px-4 py-3 text-xs sm:grid-cols-5">
          {KEY_HELP.map(([k, v]) => (
            <div key={k}>
              <span className="font-mono text-zinc-200">{k}</span>{' '}
              <span className="text-zinc-500">{v}</span>
            </div>
          ))}
        </div>
      )}

      {isVideo && videoAsset ? (
        <div className="overflow-hidden rounded-md border border-edge bg-black">
          <div className="grid gap-0 lg:grid-cols-[minmax(0,1fr)_16rem]">
            <button
              type="button"
              className="group relative min-h-52 bg-black"
              title={playing ? 'Pause synchronized playback' : 'Play synchronized video and audio'}
              onClick={() => (
                waveRef.current?.isPlaying()
                  ? waveRef.current.pause()
                  : waveRef.current?.play()
              )}
            >
              <video
                ref={videoRef}
                className="mx-auto max-h-[48vh] w-full object-contain"
                src={`${API_BASE}/assets/${videoAsset.id}/download?inline=true`}
                poster={posterAsset
                  ? `${API_BASE}/assets/${posterAsset.id}/download?inline=true`
                  : undefined}
                muted
                playsInline
                preload="metadata"
                onLoadedMetadata={(event) => {
                  event.currentTarget.currentTime = waveRef.current?.getTime() ?? timeMs / 1000
                }}
              />
              <span className="pointer-events-none absolute bottom-3 left-3 rounded bg-black/70 px-2 py-1 text-[10px] text-zinc-300 opacity-80 group-hover:opacity-100">
                {playing ? 'Click to pause' : 'Click to play'} · audio follows the waveform master
              </span>
            </button>
            <div className="border-t border-edge bg-panel px-4 py-4 text-xs text-zinc-500 lg:border-l lg:border-t-0">
              <div className="font-semibold text-zinc-200">Synchronized source monitor</div>
              <p className="mt-2 leading-relaxed">
                Video, waveform, speaker rails, transcript/caption cues, identity tracks,
                scenes and annotations share this playhead and viewport.
              </p>
              <div className="mt-3 font-mono text-zinc-300">
                {msToClock(timeMs)} / {msToClock(totalMs)}
              </div>
            </div>
          </div>
        </div>
      ) : null}

      {/* overview waveform + transport */}
      <div className="rounded-md border border-edge bg-panel p-3">
        <div className="mb-2">
          <div className="text-xs font-semibold text-zinc-200">Unified review timeline</div>
          <div className="text-[10px] text-zinc-600">
            Every lane follows the same source-media clock; select a transcript cue to edit it below.
          </div>
        </div>
        <Waveform
          ref={waveRef}
          mediaId={id}
          peaks={peaks.data}
          segments={segments}
          selected={selected}
          colorOf={colorOf}
          onSelect={setSelected}
          onTime={onTime}
          onPlayState={onTransportState}
          initialTimeS={initialTimeMs != null ? initialTimeMs / 1000 : undefined}
          viewStartMs={viewStart}
          viewEndMs={viewEnd}
          totalMs={Math.max(totalMs, 1)}
          onViewportChange={setViewport}
        />
        <UnifiedReviewTimeline
          durationMs={Math.max(totalMs, 1)}
          viewStartMs={viewStart}
          viewEndMs={viewEnd}
          playheadMs={timeMs}
          segments={segments}
          faces={faceTracks.data ?? []}
          scenes={scenes.data?.entries ?? []}
          reviews={reviews.data ?? []}
          selectedFaceId={selectedFaceId}
          onSeek={seekToMs}
          onSelectFace={(observationId) => setSelectedFaceId(observationId)}
          onSelectSegment={setSelected}
          onViewportChange={setViewport}
        />
        {selectedFace ? (
          <div className="mt-2 flex items-center gap-3 rounded border border-fuchsia-400/20 bg-fuchsia-400/5 p-2.5">
            {selectedFace.crop_asset_id ? (
              <img
                className="h-14 w-14 rounded bg-black object-contain"
                src={`${API_BASE}/assets/${selectedFace.crop_asset_id}/download?inline=true`}
                alt=""
              />
            ) : null}
            <div className="min-w-0 flex-1">
              <div className="truncate text-xs font-semibold text-fuchsia-100">
                {selectedFace.assigned_display_name ?? 'Anonymous face track'}
              </div>
              <div className="mt-0.5 text-[10px] text-zinc-500">
                {msToClock(selectedFace.observation.start_ms ?? 0)}
                {' – '}
                {msToClock(selectedFace.observation.end_ms ?? selectedFace.observation.start_ms ?? 0)}
                {' · '}
                {selectedFaceSamples} sampled region{selectedFaceSamples === 1 ? '' : 's'}
                {' · '}
                {selectedFace.observation.quality_score == null
                  ? 'quality not scored'
                  : `${Math.round(selectedFace.observation.quality_score * 100)}% quality`}
              </div>
              <div className="mt-0.5 truncate font-mono text-[9px] text-zinc-600">
                {selectedFace.observation.engine_id ?? 'unknown engine'}
                {selectedFace.observation.engine_version
                  ? ` @ ${selectedFace.observation.engine_version}`
                  : ''}
                {' · '}
                {selectedFace.observation.id}
              </div>
            </div>
            <button
              className="btn"
              type="button"
              onClick={() => setSelectedFaceId(null)}
            >
              Close
            </button>
          </div>
        ) : null}
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <button
            className="btn btn-accent w-20"
            onClick={() => (playing ? waveRef.current?.pause() : waveRef.current?.play())}
          >
            {playing ? '❚❚ pause' : '▶ play'}
          </button>
          <span className="font-mono text-xs text-zinc-400">
            {msToClock(timeMs)} / {msToClock(totalMs)}
          </span>
          <span className="ml-4 flex items-center gap-1.5 text-xs text-zinc-500">
            zoom
            <button className="btn px-2" onClick={() => zoomBy(1.6)} title="Zoom out (−)">−</button>
            <button className="btn px-2" onClick={() => zoomBy(1 / 1.6)} title="Zoom in (+)">+</button>
            <button className="btn px-2" onClick={() => setView(null)} disabled={!zoomed} title="Fit whole file (0)">
              fit
            </button>
            {zoomed ? (
              <span className="font-mono text-[10px] text-zinc-600">
                {msToClock(spanMs)} window
              </span>
            ) : null}
          </span>
          <span className="ml-auto text-[11px] text-zinc-600">
            drag rail edges to retime · scroll over rails or review lanes to zoom · drag the bracket above to pan
          </span>
        </div>
      </div>

      {/* rails */}
      <div className="rounded-md border border-edge bg-panel p-3">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <div className="mr-auto">
            <div className="text-xs font-semibold text-zinc-200">Speaker rails</div>
            <div className="text-[10px] text-zinc-600">
              Drag a block onto another rail to reassign it. Drag its edges to retime.
            </div>
          </div>
          <form
            className="flex items-center gap-1.5"
            onSubmit={(event) => {
              event.preventDefault()
              const label = newSpeakerLabel.trim()
              if (label) createSpeaker.mutate(label)
            }}
          >
            <input
              className="input h-8 w-44"
              aria-label="New speaker label"
              maxLength={200}
              placeholder="New speaker name"
              value={newSpeakerLabel}
              onChange={(event) => setNewSpeakerLabel(event.target.value)}
            />
            <button
              type="submit"
              className="btn btn-accent"
              disabled={!newSpeakerLabel.trim() || createSpeaker.isPending}
            >
              {createSpeaker.isPending ? 'Adding…' : '+ Add speaker'}
            </button>
          </form>
          <button
            type="button"
            className="btn"
            disabled={labels.length === 0}
            onClick={() => addSegmentAtPlayhead()}
            title={labels.length === 0 ? 'Add a speaker first' : 'Create a two-second segment at the playhead (A)'}
          >
            + Segment at playhead
          </button>
        </div>
        {(createSpeaker.error || renameSpeaker.error) && (
          <div className="mb-3"><ErrorNote error={createSpeaker.error ?? renameSpeaker.error} /></div>
        )}
        <TimelineScrubber
          totalMs={totalMs}
          currentMs={timeMs}
          viewStartMs={viewStart}
          viewEndMs={viewEnd}
          onSeek={seekToMs}
          onViewportChange={setViewport}
        />
        <SpeakerLanes
          segments={segments}
          labels={labels}
          totalMs={Math.max(totalMs, 1)}
          selected={selected}
          colorOf={colorOf}
          solo={solo}
          playheadMs={timeMs}
          viewStartMs={viewStart}
          viewEndMs={viewEnd}
          onSelect={setSelected}
          onAddSegment={addSegmentAtPlayhead}
          onMoveSegment={(eid, label) => {
            commit((previous) => core.setLabel(previous, eid, label))
            setSelected(eid)
          }}
          onSeek={seekToMs}
          onToggleSolo={(label) =>
            setSolo((prev) => {
              const next = new Set(prev)
              if (next.has(label)) next.delete(label)
              else next.add(label)
              return next
            })
          }
          onRenameLabel={promptRename}
          onSpanChange={(eid, s, e) => commit((prev) => core.updateSpan(prev, eid, s, e, totalMs))}
          onViewportChange={setViewport}
        />
      </div>

      {/* bottom panels */}
      <div className="grid min-h-44 grid-cols-1 gap-3 lg:grid-cols-[1fr_20rem]">
        <div className="rounded-md border border-edge bg-panel p-3">
          <SegmentPanel
            segment={selectedSeg}
            labels={labels}
            colorOf={colorOf}
            onSetLabel={(eid, label) => commit((prev) => core.setLabel(prev, eid, label))}
            onNewLabel={promptNewLabel}
            onSetSpan={(eid, s, e) => commit((prev) => core.updateSpan(prev, eid, s, e, totalMs))}
            onSetText={(eid, text) => commit((prev) => core.setText(prev, eid, text))}
            onSetOverlapStatus={(eid, status) => (
              commit((prev) => core.setOverlapStatus(prev, eid, status))
            )}
            onAddOverlap={(eid, label) => (
              commit((prev) => core.addOverlappingSpeaker(prev, eid, label))
            )}
            onAudition={audition}
            onSplitAtPlayhead={doSplit}
            onMergeNext={doMergeNext}
            onDelete={(eid) => {
              commit((prev) => core.remove(prev, eid))
              setSelected(null)
            }}
          />
        </div>
        <div className="rounded-md border border-edge bg-panel p-3">
          <QaPanel
            issues={issues}
            revisions={revisions.data ?? []}
            currentRevisionId={segmentsQuery.data?.revision?.id ?? null}
            restoring={restore.isPending}
            onJump={(issue) => {
              setSelected(issue.eids[0])
              waveRef.current?.setTime(issue.at_ms / 1000)
            }}
            onRestore={(rev) => restore.mutate(rev)}
          />
        </div>
      </div>
      <TextPromptDialog
        open={!!speakerPrompt}
        title={speakerPrompt?.mode === 'rename' ? 'Rename speaker' : 'Create speaker label'}
        description={speakerPrompt?.mode === 'rename' ? `Rename every segment currently labeled "${speakerPrompt.from}".` : 'Assign a new speaker label to this segment.'}
        label="Speaker name"
        initialValue={speakerPrompt?.mode === 'rename' ? speakerPrompt.from : 'SPEAKER_NEW'}
        confirmLabel={speakerPrompt?.mode === 'rename' ? 'Rename speaker' : 'Create label'}
        onCancel={() => setSpeakerPrompt(null)}
        onConfirm={(value) => {
          if (!speakerPrompt) return
          if (speakerPrompt.mode === 'rename') {
            if (value === speakerPrompt.from) {
              setSpeakerPrompt(null)
              return
            }
            const source = localSpeakers.find((speaker) => speaker.label === speakerPrompt.from)
            const applyRename = () => {
              commit((previous) => core.renameLabel(previous, speakerPrompt.from, value))
              setSpeakerPrompt(null)
            }
            if (source) {
              renameSpeaker.mutate({ id: source.id, label: value }, { onSuccess: applyRename })
              return
            }
            applyRename()
          } else {
            commit((previous) => core.setLabel(previous, speakerPrompt.eid, value))
            setSpeakerPrompt(null)
          }
        }}
      />
      <TextPromptDialog
        open={showSaveDialog}
        title="Save revision"
        description="Add a short note so this version is easy to identify in revision history."
        label="Revision note"
        initialValue="editor save"
        confirmLabel="Save revision"
        onCancel={() => setShowSaveDialog(false)}
        onConfirm={(value) => {
          save.mutate(value, { onSuccess: () => setShowSaveDialog(false) })
        }}
      />
    </div>
  )
}
