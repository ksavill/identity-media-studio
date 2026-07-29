import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { API_BASE, api } from '../lib/api'
import type {
  AssetOut,
  EditProjectDetailOut,
  JobOut,
  MediaCollectionOut,
  MediaDetailOut,
  MediaOut,
  ReviewThreadOut,
  SequenceRenderPresetOut,
  TimelineCaption,
  TimelineChapter,
  TimelineClip,
  TimelineEffect,
  TimelineRevisionComparisonOut,
  TimelineRevisionOut,
  TimelineSnapshot,
} from '../lib/api'
import { bytesToMB, formatDate, msToClock } from '../lib/format'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { AdvancedSection } from '../components/AdvancedSection'
import { ProjectPresence } from '../components/ProjectPresence'
import { showToast } from '../lib/toast'
import { useUiState } from '../lib/uiState'
import { FrameAccurateVideoMonitor } from '../editor/FrameAccurateVideoMonitor'
import { formatFrameTimecode } from '../editor/frameTime'
import {
  editorCollectionMedia,
  searchHitSourceRange,
} from '../editor/binSelection.mjs'
import {
  choosePlaybackAsset,
  prefetchAssetHead,
  upcomingMediaIds,
} from '../editor/proxyPrefetch.mjs'
import type { PlaybackQuality } from '../editor/proxyPrefetch.mjs'
import {
  DEFAULT_EDITOR_SHORTCUTS,
  EDITOR_SHORTCUT_COMMANDS,
  eventShortcut,
  isTextEntryTarget,
  normalizedShortcuts,
  remapShortcut,
  resolveShortcut,
} from '../editor/keyboardShortcuts.mjs'
import type { EditorShortcuts } from '../editor/keyboardShortcuts.mjs'
import {
  bladeClip,
  moveClip as moveTimelineClip,
  muteSpeechRange,
  removeRange,
  rippleDeleteClip,
  rippleTrimOut,
  rollBoundary,
  slideClip,
  slipClip,
} from '../editor/editOperations.mjs'

function blankTransition() {
  return { type: 'cut' as const, duration_ms: 0 }
}

function millisecondsToFrames(milliseconds: number, frameRateNum: number, frameRateDen: number) {
  return Math.round(milliseconds * frameRateNum / (1000 * frameRateDen))
}

function framesToMilliseconds(frames: number, frameRateNum: number, frameRateDen: number) {
  return Math.round(frames * 1000 * frameRateDen / frameRateNum)
}

type RenderableEffectType =
  | 'transform'
  | 'crop'
  | 'opacity'
  | 'blur'
  | 'pixelate'
  | 'title'
  | 'volume'
  | 'pan'
  | 'fade'

interface EditorSearchHit {
  kind: 'media' | 'transcript' | 'appearance'
  entity_id: string
  title: string
  snippet: string
  media_file_id?: string
  media_name?: string
  start_ms?: number | null
  end_ms?: number | null
  identity_name?: string
  modality?: string
}

interface EditorSearchResponse {
  items: EditorSearchHit[]
  next_cursor: string | null
}

interface RenderScopeRequest {
  scope_type: 'full' | 'clip' | 'chapter'
  scope_id?: string
}

function effectNumber(
  effect: TimelineEffect | undefined,
  name: string,
  fallback: number,
) {
  const value = effect?.parameters[name]
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}

function effectString(
  effect: TimelineEffect | undefined,
  name: string,
  fallback: string,
) {
  const value = effect?.parameters[name]
  return typeof value === 'string' ? value : fallback
}

function changeValue(value: unknown) {
  if (value == null) return '—'
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  const serialized = JSON.stringify(value)
  return serialized.length > 160 ? `${serialized.slice(0, 157)}…` : serialized
}

function objectValue(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function renderValidation(asset: AssetOut | undefined) {
  const validation = objectValue(asset?.meta.technical_validation)
  const report = objectValue(validation?.post_credentials)
  if (!validation || !report) return null
  return {
    passed: validation.passed === true && report.passed === true,
    expected: objectValue(report.expected) ?? {},
    observed: objectValue(report.observed) ?? {},
    issues: Array.isArray(report.issues)
      ? report.issues.map(objectValue).filter((issue) => issue !== null)
      : [],
  }
}

function renderSpec(values: Record<string, unknown>) {
  const video = typeof values.video_codec === 'string'
    ? `${values.video_codec} ${values.width}x${values.height}`
    : 'audio only'
  const audio = typeof values.audio_codec === 'string'
    ? `${values.audio_codec} ${values.audio_sample_rate} Hz`
    : 'no audio'
  const duration = typeof values.duration_ms === 'number'
    ? msToClock(values.duration_ms)
    : 'unknown duration'
  return `${video} | ${audio} | ${duration}`
}

function normalizeSnapshot(
  value: TimelineSnapshot,
  frameRateNum: number,
  frameRateDen: number,
): TimelineSnapshot {
  const next = structuredClone(value)
  next.schema_version = 2
  next.frame_rate_num = frameRateNum
  next.frame_rate_den = frameRateDen
  next.chapters ??= []
  next.tracks.forEach((track) => {
    track.clips.forEach((clip) => {
      if (
        clip.source_start_frame == null
        || clip.source_end_frame == null
        || clip.timeline_start_frame == null
      ) {
        clip.source_start_frame = millisecondsToFrames(
          clip.source_start_ms ?? 0,
          frameRateNum,
          frameRateDen,
        )
        clip.source_end_frame = millisecondsToFrames(
          clip.source_end_ms ?? 0,
          frameRateNum,
          frameRateDen,
        )
        clip.timeline_start_frame = millisecondsToFrames(
          clip.timeline_start_ms ?? 0,
          frameRateNum,
          frameRateDen,
        )
      }
      delete clip.source_start_ms
      delete clip.source_end_ms
      delete clip.timeline_start_ms
    })
  })
  return next
}

export function VideoEditorPage() {
  const { id: projectId = '', editProjectId = '' } = useParams()
  const queryClient = useQueryClient()
  const [snapshot, setSnapshot] = useState<TimelineSnapshot | null>(null)
  const [selectedMediaId, setSelectedMediaId] = useState<string | null>(null)
  const [selectedClipId, setSelectedClipId] = useState<string | null>(null)
  const [dirty, setDirty] = useState(false)
  const [undoStack, setUndoStack] = useState<TimelineSnapshot[]>([])
  const [redoStack, setRedoStack] = useState<TimelineSnapshot[]>([])
  const [reviewTitle, setReviewTitle] = useState('')
  const [reviewDescription, setReviewDescription] = useState('')
  const [reviewAssignee, setReviewAssignee] = useState('')
  const [reviewStartSeconds, setReviewStartSeconds] = useState('0')
  const [reviewEndSeconds, setReviewEndSeconds] = useState('')
  const [playheadFrame, setPlayheadFrame] = useState(0)
  const [snapEnabled, setSnapEnabled] = useState(true)
  const [snapToleranceFrames, setSnapToleranceFrames] = useState(5)
  const [rangeInFrame, setRangeInFrame] = useState<number | null>(null)
  const [rangeOutFrame, setRangeOutFrame] = useState<number | null>(null)
  const [editAmountFrames, setEditAmountFrames] = useState(1)
  const [editOperationError, setEditOperationError] = useState<string | null>(null)
  const [comparisonBase, setComparisonBase] = useState<number | null>(null)
  const [comparisonTarget, setComparisonTarget] = useState<number | null>(null)
  const [renderPreset, setRenderPreset] = useState('source_size')
  const [renderCaptionMode, setRenderCaptionMode] = useState<'none' | 'sidecar' | 'burn_in'>(
    'sidecar',
  )
  const [renderCompareLeft, setRenderCompareLeft] = useState<string | null>(null)
  const [renderCompareRight, setRenderCompareRight] = useState<string | null>(null)
  const [selectedCollectionId, setSelectedCollectionId] = useState('')
  const [editorSearch, setEditorSearch] = useState('')
  const [sourceQuality, setSourceQuality] = useState<PlaybackQuality>('auto')
  const [prefetchEnabled, setPrefetchEnabled] = useState(true)
  const [shortcutsOpen, setShortcutsOpen] = useState(false)
  const [recordingShortcut, setRecordingShortcut] = useState<string | null>(null)
  const [hintDismissed, setHintDismissed] = useUiState('hint.videoEditor', false)
  const [shortcuts, setShortcuts] = useState<EditorShortcuts>(() => {
    try {
      return normalizedShortcuts(
        JSON.parse(localStorage.getItem('studio.editor.shortcuts.v1') ?? 'null'),
      )
    } catch {
      return normalizedShortcuts()
    }
  })
  const renderCompareLeftRef = useRef<HTMLMediaElement | null>(null)
  const renderCompareRightRef = useRef<HTMLMediaElement | null>(null)
  const editorSearchRef = useRef<HTMLInputElement | null>(null)
  const detail = useQuery({
    queryKey: ['edit-project', editProjectId],
    queryFn: () => api.get<EditProjectDetailOut>(`/edit-projects/${editProjectId}`),
    enabled: !!editProjectId,
    refetchInterval: 5000,
  })
  const media = useQuery({
    queryKey: ['project-media', projectId],
    queryFn: () => api.get<MediaOut[]>(`/projects/${projectId}/media`),
    enabled: !!projectId,
  })
  const collections = useQuery({
    queryKey: ['media-collections', projectId],
    queryFn: () => api.get<MediaCollectionOut[]>(
      `/media-collections?project_id=${projectId}`,
    ),
    enabled: !!projectId,
  })
  const collectionMedia = useQuery({
    queryKey: ['media-collection-items', selectedCollectionId],
    queryFn: () => api.get<MediaOut[]>(
      `/media-collections/${selectedCollectionId}/items`,
    ),
    enabled: !!selectedCollectionId,
  })
  const editorSearchResults = useQuery({
    queryKey: ['editor-search', projectId, editorSearch.trim()],
    queryFn: () => {
      const query = new URLSearchParams({
        q: editorSearch.trim(),
        project_id: projectId,
        kinds: 'media,transcript,appearance',
        media_kind: 'video',
        limit: '50',
      })
      return api.get<EditorSearchResponse>(`/search/v2?${query}`)
    },
    enabled: !!projectId && editorSearch.trim().length >= 2,
  })
  const renderPresets = useQuery({
    queryKey: ['edit-render-presets'],
    queryFn: () => api.get<SequenceRenderPresetOut[]>('/edit-render-presets'),
    staleTime: Infinity,
  })
  const selectedMedia = useQuery({
    queryKey: ['media', selectedMediaId],
    queryFn: () => api.get<MediaDetailOut>(`/media/${selectedMediaId}`),
    enabled: !!selectedMediaId,
  })
  const sequence = detail.data?.sequences[0]
  const currentRevision = sequence ? detail.data?.current_revisions[sequence.id] ?? null : null
  const latestRender = sequence ? detail.data?.latest_render_assets[sequence.id] ?? null : null
  const currentProgramRender = (
    latestRender
    && currentRevision
    && latestRender.meta.revision_id === currentRevision.id
  ) ? latestRender : null
  const programRender = currentProgramRender
  const renderHistory = useQuery({
    queryKey: ['sequence-renders', sequence?.id],
    queryFn: () => api.get<AssetOut[]>(`/edit-sequences/${sequence?.id}/renders?limit=50`),
    enabled: !!sequence?.id,
    refetchInterval: 5000,
  })
  const timelineReviews = useQuery({
    queryKey: ['sequence-reviews', sequence?.id],
    queryFn: () => api.get<ReviewThreadOut[]>(`/reviews?sequence_id=${sequence?.id}&limit=500`),
    enabled: !!sequence?.id,
  })
  const revisions = useQuery({
    queryKey: ['timeline-revisions', sequence?.id],
    queryFn: () => api.get<TimelineRevisionOut[]>(
      `/edit-sequences/${sequence?.id}/revisions?limit=100`,
    ),
    enabled: !!sequence?.id,
  })
  const revisionComparison = useQuery({
    queryKey: [
      'timeline-revision-comparison',
      sequence?.id,
      comparisonBase,
      comparisonTarget,
    ],
    queryFn: () => api.get<TimelineRevisionComparisonOut>(
      `/edit-sequences/${sequence?.id}/revision-comparison?base_revision=${comparisonBase}&target_revision=${comparisonTarget}`,
    ),
    enabled: !!sequence?.id && comparisonBase != null && comparisonTarget != null,
  })

  useEffect(() => {
    const ids = (renderHistory.data ?? []).map((asset) => asset.id)
    if (!ids.length) {
      if (renderCompareLeft !== null) setRenderCompareLeft(null)
      if (renderCompareRight !== null) setRenderCompareRight(null)
      return
    }
    if (!renderCompareLeft || !ids.includes(renderCompareLeft)) {
      setRenderCompareLeft(ids[1] ?? ids[0])
    }
    if (!renderCompareRight || !ids.includes(renderCompareRight)) {
      setRenderCompareRight(ids[0])
    }
  }, [renderCompareLeft, renderCompareRight, renderHistory.data])

  useEffect(() => {
    if (!revisions.data?.length || comparisonBase != null || comparisonTarget != null) {
      return
    }
    const target = revisions.data[0]
    const base = revisions.data[1] ?? target
    setComparisonBase(base.revision)
    setComparisonTarget(target.revision)
  }, [comparisonBase, comparisonTarget, revisions.data])

  useEffect(() => {
    if (!currentRevision || dirty) return
    const key = `studio.timeline-draft.${currentRevision.sequence_id}`
    try {
      const draft = JSON.parse(sessionStorage.getItem(key) ?? 'null') as {
        base_revision?: number
        snapshot?: TimelineSnapshot
      } | null
      if (draft?.base_revision === currentRevision.revision && draft.snapshot) {
        setSnapshot(normalizeSnapshot(
          draft.snapshot,
          sequence?.frame_rate_num ?? 30000,
          sequence?.frame_rate_den ?? 1001,
        ))
        setDirty(true)
        setUndoStack([])
        setRedoStack([])
        return
      }
    } catch {
      sessionStorage.removeItem(key)
    }
    setSnapshot(normalizeSnapshot(
      currentRevision.snapshot,
      sequence?.frame_rate_num ?? 30000,
      sequence?.frame_rate_den ?? 1001,
    ))
    setUndoStack([])
    setRedoStack([])
  }, [currentRevision, dirty, sequence?.frame_rate_den, sequence?.frame_rate_num])

  const save = useMutation({
    mutationFn: () => api.post<TimelineRevisionOut>(`/edit-sequences/${sequence?.id}/revisions`, {
      expected_revision: currentRevision?.revision,
      snapshot,
      note: 'Browser editor save',
    }),
    onSuccess: (savedRevision) => {
      if (sequence) sessionStorage.removeItem(`studio.timeline-draft.${sequence.id}`)
      setDirty(false)
      setComparisonBase(currentRevision?.revision ?? null)
      setComparisonTarget(savedRevision.revision)
      showToast('ok', 'Timeline revision saved')
      void queryClient.invalidateQueries({ queryKey: ['edit-project', editProjectId] })
      void queryClient.invalidateQueries({ queryKey: ['timeline-revisions', sequence?.id] })
    },
  })
  const restore = useMutation({
    mutationFn: (revision: number) => api.post<TimelineRevisionOut>(`/edit-sequences/${sequence?.id}/restore`, {
      revision,
      note: `Restore revision ${revision}`,
    }),
    onSuccess: (restoredRevision, restoredFrom) => {
      setDirty(false)
      setComparisonBase(restoredFrom)
      setComparisonTarget(restoredRevision.revision)
      void queryClient.invalidateQueries({ queryKey: ['edit-project', editProjectId] })
      void queryClient.invalidateQueries({ queryKey: ['timeline-revisions', sequence?.id] })
    },
  })
  const render = useMutation({
    mutationFn: (scope?: RenderScopeRequest) => api.post<JobOut>(`/edit-sequences/${sequence?.id}/render`, {
      revision_id: currentRevision?.id,
      preset: renderPreset,
      caption_mode: renderCaptionMode,
      scope_type: scope?.scope_type ?? 'full',
      scope_id: scope?.scope_id,
      reason: 'Browser editor review render',
    }),
    onSuccess: (_job, scope) => {
      showToast(
        'info',
        scope?.scope_type === 'clip'
          ? 'Clip export queued'
          : scope?.scope_type === 'chapter'
            ? 'Chapter export queued'
            : 'Sequence render queued',
      )
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['sequence-renders', sequence?.id] })
    },
  })
  const createTimelineReview = useMutation({
    mutationFn: () => {
      const startMs = Math.max(0, Math.round(Number(reviewStartSeconds) * 1000))
      const requestedEnd = reviewEndSeconds.trim()
      return api.post<ReviewThreadOut>('/reviews', {
        project_id: projectId,
        sequence_id: sequence?.id,
        subject_type: requestedEnd ? 'timeline_range' : 'timeline_marker',
        title: reviewTitle.trim(),
        description: reviewDescription.trim(),
        state: 'needs_review',
        assigned_to: reviewAssignee.trim() || null,
        start_ms: startMs,
        end_ms: requestedEnd ? Math.round(Number(requestedEnd) * 1000) : null,
        meta: {
          timeline_revision_id: currentRevision?.id,
          timeline_revision: currentRevision?.revision,
        },
      })
    },
    onSuccess: () => {
      setReviewTitle('')
      setReviewDescription('')
      setReviewAssignee('')
      setReviewEndSeconds('')
      showToast('ok', 'Timeline review annotation created')
      void queryClient.invalidateQueries({ queryKey: ['sequence-reviews', sequence?.id] })
      void queryClient.invalidateQueries({ queryKey: ['reviews'] })
    },
  })
  const importEdl = useMutation({
    mutationFn: (edl: string) => api.post<TimelineRevisionOut>(
      `/edit-sequences/${sequence?.id}/interchange/cmx3600`,
      {
        expected_revision: currentRevision?.revision,
        edl,
        note: 'Browser CMX 3600 EDL import',
      },
    ),
    onSuccess: (importedRevision) => {
      setDirty(false)
      setComparisonBase(currentRevision?.revision ?? null)
      setComparisonTarget(importedRevision.revision)
      showToast('ok', 'CMX 3600 EDL imported as a new revision')
      void queryClient.invalidateQueries({ queryKey: ['edit-project', editProjectId] })
      void queryClient.invalidateQueries({ queryKey: ['timeline-revisions', sequence?.id] })
    },
  })
  const importFcpxml = useMutation({
    mutationFn: (fcpxml: string) => api.post<TimelineRevisionOut>(
      `/edit-sequences/${sequence?.id}/interchange/fcpxml`,
      {
        expected_revision: currentRevision?.revision,
        fcpxml,
        source_map: {},
        note: 'Browser FCPXML import',
      },
    ),
    onSuccess: (importedRevision) => {
      setDirty(false)
      setComparisonBase(currentRevision?.revision ?? null)
      setComparisonTarget(importedRevision.revision)
      showToast('ok', 'FCPXML imported as a new revision')
      void queryClient.invalidateQueries({ queryKey: ['edit-project', editProjectId] })
      void queryClient.invalidateQueries({ queryKey: ['timeline-revisions', sequence?.id] })
    },
  })

  useEffect(() => {
    localStorage.setItem('studio.editor.shortcuts.v1', JSON.stringify(shortcuts))
  }, [shortcuts])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const command = resolveShortcut(event, shortcuts)
      if (!command) return
      if (isTextEntryTarget(event.target) && command !== 'save') return
      const repeatable = new Set([
        'frame_back',
        'frame_forward',
        'previous_edit',
        'next_edit',
        'previous_clip',
        'next_clip',
        'ripple_trim_back',
        'ripple_trim_forward',
        'roll_back',
        'roll_forward',
        'slip_back',
        'slip_forward',
        'slide_back',
        'slide_forward',
      ])
      if (event.repeat && !repeatable.has(command)) return
      event.preventDefault()
      switch (command) {
        case 'save':
          if (dirty && !save.isPending) save.mutate()
          break
        case 'undo':
          undo()
          break
        case 'redo':
          redo()
          break
        case 'render':
          if (!dirty && clips.length && !render.isPending) render.mutate(undefined)
          break
        case 'focus_search':
          editorSearchRef.current?.focus()
          editorSearchRef.current?.select()
          break
        case 'frame_back':
          setPlayheadFrame((frame) => Math.max(0, frame - 1))
          break
        case 'frame_forward':
          setPlayheadFrame((frame) => Math.min(timelineDuration, frame + 1))
          break
        case 'timeline_start':
          setPlayheadFrame(0)
          break
        case 'timeline_end':
          setPlayheadFrame(timelineDuration)
          break
        case 'previous_edit':
          seekAdjacentEdit(-1)
          break
        case 'next_edit':
          seekAdjacentEdit(1)
          break
        case 'previous_clip':
          selectAdjacentClip(-1)
          break
        case 'next_clip':
          selectAdjacentClip(1)
          break
        case 'append_source':
          if (selectedMedia.data) addClip(selectedMedia.data)
          break
        case 'mark_in':
          setRangeInFrame(playheadFrame)
          break
        case 'mark_out':
          setRangeOutFrame(playheadFrame)
          break
        case 'clear_range':
          setRangeInFrame(null)
          setRangeOutFrame(null)
          break
        case 'lift_range':
          performRangeRemoval(false)
          break
        case 'extract_range':
          performRangeRemoval(true)
          break
        case 'blade':
          performBlade()
          break
        case 'delete_clip':
          if (selectedClipId) removeClip(selectedClipId)
          break
        case 'ripple_delete':
          performRippleDelete()
          break
        case 'ripple_trim_back':
          performRippleTrim(-editAmountFrames)
          break
        case 'ripple_trim_forward':
          performRippleTrim(editAmountFrames)
          break
        case 'roll_back':
          performRoll(-editAmountFrames)
          break
        case 'roll_forward':
          performRoll(editAmountFrames)
          break
        case 'slip_back':
          performSlip(-editAmountFrames)
          break
        case 'slip_forward':
          performSlip(editAmountFrames)
          break
        case 'slide_back':
          performSlide(-editAmountFrames)
          break
        case 'slide_forward':
          performSlide(editAmountFrames)
          break
        case 'toggle_snap':
          setSnapEnabled((enabled) => !enabled)
          break
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  })

  useEffect(() => {
    if (!dirty || !snapshot || !sequence || !currentRevision) return
    const key = `studio.timeline-draft.${sequence.id}`
    sessionStorage.setItem(key, JSON.stringify({
      base_revision: currentRevision.revision,
      saved_at: new Date().toISOString(),
      snapshot,
    }))
    const timer = window.setTimeout(() => {
      if (!save.isPending) save.mutate()
    }, 5000)
    return () => window.clearTimeout(timer)
  }, [currentRevision, dirty, save, sequence, snapshot])

  const videoMedia = useMemo(
    () => editorCollectionMedia(
      media.data ?? [],
      collectionMedia.data ?? [],
      selectedCollectionId,
    ),
    [collectionMedia.data, media.data, selectedCollectionId],
  )
  const selectedCollection = (collections.data ?? []).find(
    (collection) => collection.id === selectedCollectionId,
  ) ?? null
  const videoTrack = snapshot?.tracks.find((track) => track.kind === 'video')
  const clips = useMemo(() => videoTrack?.clips ?? [], [videoTrack?.clips])
  const prefetchMediaKey = useMemo(
    () => upcomingMediaIds(clips, playheadFrame, 2).join(','),
    [clips, playheadFrame],
  )
  useEffect(() => {
    if (!prefetchEnabled || !prefetchMediaKey) return
    const controller = new AbortController()
    const mediaIds = prefetchMediaKey.split(',')
    void Promise.allSettled(mediaIds.map(async (mediaId) => {
      const mediaDetail = await queryClient.fetchQuery({
        queryKey: ['media', mediaId],
        queryFn: () => api.get<MediaDetailOut>(`/media/${mediaId}`),
        staleTime: 30_000,
      })
      const asset = choosePlaybackAsset(mediaDetail.assets, 'proxy')
      if (!asset || controller.signal.aborted) return
      await prefetchAssetHead(
        `${API_BASE}/assets/${asset.id}/download?inline=true`,
        window.fetch.bind(window),
        { bytes: 2 * 1024 * 1024, signal: controller.signal },
      )
    }))
    return () => controller.abort()
  }, [prefetchEnabled, prefetchMediaKey, queryClient])
  const clipStart = (clip: TimelineClip) => clip.timeline_start_frame ?? 0
  const clipIn = (clip: TimelineClip) => clip.source_start_frame ?? 0
  const clipOut = (clip: TimelineClip) => clip.source_end_frame ?? 0
  const clipEnd = (clip: TimelineClip) => clipStart(clip) + clipOut(clip) - clipIn(clip)
  const selectAdjacentClip = (direction: -1 | 1) => {
    const ordered = [...clips].sort((left, right) => (
      clipStart(left) - clipStart(right) || left.id.localeCompare(right.id)
    ))
    if (!ordered.length) return
    const currentIndex = ordered.findIndex((clip) => clip.id === selectedClipId)
    const fallback = direction > 0 ? 0 : ordered.length - 1
    const nextIndex = currentIndex < 0
      ? fallback
      : Math.max(0, Math.min(ordered.length - 1, currentIndex + direction))
    const next = ordered[nextIndex]
    setSelectedClipId(next.id)
    setPlayheadFrame(clipStart(next))
  }
  const seekAdjacentEdit = (direction: -1 | 1) => {
    const boundaries = [...new Set(
      clips.flatMap((clip) => [clipStart(clip), clipEnd(clip)]),
    )].sort((left, right) => left - right)
    const next = direction > 0
      ? boundaries.find((frame) => frame > playheadFrame)
      : boundaries.findLast((frame) => frame < playheadFrame)
    if (next == null) return
    setPlayheadFrame(next)
    const adjacent = clips.find((clip) => clipStart(clip) === next)
      ?? clips.find((clip) => next >= clipStart(clip) && next < clipEnd(clip))
    if (adjacent) setSelectedClipId(adjacent.id)
  }
  const commitEdit = (next: TimelineSnapshot) => {
    if (!snapshot) return
    setUndoStack((history) => [...history.slice(-99), structuredClone(snapshot)])
    setRedoStack([])
    setSnapshot(next)
    setDirty(true)
  }
  const undo = () => {
    if (!snapshot || !undoStack.length) return
    const previous = undoStack.at(-1)
    if (!previous) return
    setUndoStack((history) => history.slice(0, -1))
    setRedoStack((history) => [...history.slice(-99), structuredClone(snapshot)])
    setSnapshot(structuredClone(previous))
    setDirty(true)
  }
  const redo = () => {
    if (!snapshot || !redoStack.length) return
    const next = redoStack.at(-1)
    if (!next) return
    setRedoStack((history) => history.slice(0, -1))
    setUndoStack((history) => [...history.slice(-99), structuredClone(snapshot)])
    setSnapshot(structuredClone(next))
    setDirty(true)
  }
  const mutateClip = (clipId: string, values: Partial<TimelineClip>) => {
    if (!snapshot) return
    const next = structuredClone(snapshot)
    const track = next.tracks.find((row) => row.kind === 'video')
    if (!track) return
    const clip = track.clips.find((row) => row.id === clipId)
    if (!clip) return
    Object.assign(clip, values)
    commitEdit(next)
  }
  const setClipEffect = (
    clipId: string,
    type: RenderableEffectType,
    parameters: Record<string, unknown> | null,
  ) => {
    if (!snapshot) return
    const next = structuredClone(snapshot)
    const track = next.tracks.find((row) => row.kind === 'video')
    const clip = track?.clips.find((row) => row.id === clipId)
    if (!clip) return
    const index = clip.effects.findIndex((effect) => effect.type === type)
    if (parameters === null) {
      if (index >= 0) clip.effects.splice(index, 1)
    } else {
      const effect: TimelineEffect = { type, parameters, enabled: true }
      if (index >= 0) clip.effects[index] = effect
      else clip.effects.push(effect)
    }
    commitEdit(next)
  }
  const addClip = (
    source: MediaOut,
    sourceRange?: { startMs: number; endMs: number },
    sourceEvidence?: Record<string, unknown>,
  ) => {
    if (!snapshot || !source.duration_ms) return
    const next = structuredClone(snapshot)
    const track = next.tracks.find((row) => row.kind === 'video')
    if (!track || track.locked) return
    const timelineStart = track.clips.reduce(
      (end, clip) => Math.max(end, clipStart(clip) + clipOut(clip) - clipIn(clip)),
      0,
    )
    const sourceStart = millisecondsToFrames(
      sourceRange?.startMs ?? 0,
      sequence?.frame_rate_num ?? 30000,
      sequence?.frame_rate_den ?? 1001,
    )
    const sourceEnd = millisecondsToFrames(
      sourceRange?.endMs ?? source.duration_ms,
      sequence?.frame_rate_num ?? 30000,
      sequence?.frame_rate_den ?? 1001,
    )
    track.clips.push({
      id: crypto.randomUUID(),
      media_file_id: source.id,
      asset_id: null,
      name: source.display_name,
      source_start_frame: sourceStart,
      source_end_frame: sourceEnd,
      timeline_start_frame: timelineStart,
      enabled: true,
      effects: [],
      transition_in: blankTransition(),
      transition_out: blankTransition(),
      metadata: {
        source_duration_frames: millisecondsToFrames(
          source.duration_ms,
          sequence?.frame_rate_num ?? 30000,
          sequence?.frame_rate_den ?? 1001,
        ),
        ...(sourceEvidence ? { search_to_timeline: sourceEvidence } : {}),
      },
    })
    commitEdit(next)
    setSelectedClipId(track.clips.at(-1)?.id ?? null)
  }
  const appendSearchHit = (hit: EditorSearchHit) => {
    const source = (media.data ?? []).find((row) => row.id === hit.media_file_id)
    if (!source) {
      setEditOperationError('The search result source is no longer available in this project.')
      return
    }
    const range = searchHitSourceRange(hit, source.duration_ms)
    if (!range) {
      setEditOperationError('The search result source does not have a usable duration.')
      return
    }
    addClip(source, range, {
      kind: hit.kind,
      entity_id: hit.entity_id,
      query: editorSearch.trim(),
      start_ms: hit.start_ms ?? null,
      end_ms: hit.end_ms ?? null,
      identity_name: hit.identity_name ?? null,
      modality: hit.modality ?? null,
    })
    setSelectedMediaId(source.id)
    setEditOperationError(null)
  }
  const removeClip = (clipId: string) => {
    if (!snapshot) return
    const next = structuredClone(snapshot)
    const track = next.tracks.find((row) => row.kind === 'video')
    if (!track) return
    track.clips = track.clips.filter((clip) => clip.id !== clipId)
    commitEdit(next)
    setSelectedClipId(null)
  }
  const applyPrimaryClipOperation = (
    operation: (rows: TimelineClip[]) => TimelineClip[],
    nextSelectedId: string | null = selectedClipId,
  ) => {
    if (!snapshot) return
    try {
      const next = structuredClone(snapshot)
      const track = next.tracks.find((row) => row.kind === 'video')
      if (!track) throw new Error('Primary video track is unavailable.')
      if (track.locked) throw new Error('Unlock the primary video track before editing.')
      track.clips = operation(track.clips)
      commitEdit(next)
      setSelectedClipId(
        nextSelectedId && track.clips.some((clip) => clip.id === nextSelectedId)
          ? nextSelectedId
          : null,
      )
      setEditOperationError(null)
    } catch (error) {
      setEditOperationError(
        error instanceof Error ? error.message : 'The edit operation could not be applied.',
      )
    }
  }
  const performBlade = () => {
    if (!selectedClipId) {
      setEditOperationError('Select a clip before using the blade.')
      return
    }
    const rightId = crypto.randomUUID()
    applyPrimaryClipOperation(
      (rows) => bladeClip(rows, selectedClipId, playheadFrame, rightId),
      rightId,
    )
  }
  const performRippleDelete = () => {
    if (!selectedClipId) {
      setEditOperationError('Select a clip before ripple delete.')
      return
    }
    applyPrimaryClipOperation(
      (rows) => rippleDeleteClip(rows, selectedClipId),
      null,
    )
  }
  const performRippleTrim = (deltaFrames: number) => {
    if (!selectedClipId) return
    const clip = clips.find((row) => row.id === selectedClipId)
    if (!clip) return
    applyPrimaryClipOperation(
      (rows) => rippleTrimOut(rows, selectedClipId, clipOut(clip) + deltaFrames),
    )
  }
  const performRoll = (deltaFrames: number) => {
    if (!selectedClipId) return
    applyPrimaryClipOperation(
      (rows) => rollBoundary(rows, selectedClipId, deltaFrames),
    )
  }
  const performSlip = (deltaFrames: number) => {
    if (!selectedClipId) return
    applyPrimaryClipOperation(
      (rows) => slipClip(rows, selectedClipId, deltaFrames),
    )
  }
  const performSlide = (deltaFrames: number) => {
    if (!selectedClipId) return
    applyPrimaryClipOperation(
      (rows) => slideClip(rows, selectedClipId, deltaFrames),
    )
  }
  const performMove = (requestedStart: number) => {
    if (!selectedClipId) return
    applyPrimaryClipOperation(
      (rows) => moveTimelineClip(
        rows,
        selectedClipId,
        requestedStart,
        snapEnabled,
        snapToleranceFrames,
      ),
    )
  }
  const performRangeRemoval = (ripple: boolean) => {
    if (rangeInFrame == null || rangeOutFrame == null) {
      setEditOperationError('Set both range in and range out before removing a range.')
      return
    }
    applyPrimaryClipOperation(
      (rows) => removeRange(
        rows,
        Math.min(rangeInFrame, rangeOutFrame),
        Math.max(rangeInFrame, rangeOutFrame),
        ripple,
        () => crypto.randomUUID(),
      ),
      null,
    )
  }
  const performSpeechMute = () => {
    if (rangeInFrame == null || rangeOutFrame == null) {
      setEditOperationError('Set both range in and range out before muting speech.')
      return
    }
    applyPrimaryClipOperation(
      (rows) => muteSpeechRange(
        rows,
        Math.min(rangeInFrame, rangeOutFrame),
        Math.max(rangeInFrame, rangeOutFrame),
      ),
      selectedClipId,
    )
  }
  const addCaption = () => {
    if (!snapshot) return
    const next = structuredClone(snapshot)
    const previousEnd = next.captions.reduce(
      (end, caption) => Math.max(end, caption.end_frame),
      0,
    )
    const defaultDuration = Math.max(
      1,
      Math.round((sequence?.frame_rate_num ?? 30000) * 2 / (sequence?.frame_rate_den ?? 1001)),
    )
    next.captions.push({
      id: crypto.randomUUID(),
      start_frame: previousEnd,
      end_frame: previousEnd + defaultDuration,
      text: 'New caption',
      language: null,
      speaker_identity_id: null,
      position: 'bottom',
      metadata: {},
    })
    commitEdit(next)
  }
  const mutateCaption = (captionId: string, values: Partial<TimelineCaption>) => {
    if (!snapshot) return
    const next = structuredClone(snapshot)
    const caption = next.captions.find((row) => row.id === captionId)
    if (!caption) return
    Object.assign(caption, values)
    commitEdit(next)
  }
  const removeCaption = (captionId: string) => {
    if (!snapshot) return
    const next = structuredClone(snapshot)
    next.captions = next.captions.filter((caption) => caption.id !== captionId)
    commitEdit(next)
  }
  const addChapter = () => {
    if (!snapshot || selectedRangeStart == null || selectedRangeEnd == null) {
      setEditOperationError('Set a non-empty in/out range before adding a chapter.')
      return
    }
    const next = structuredClone(snapshot)
    next.chapters.push({
      id: crypto.randomUUID(),
      start_frame: selectedRangeStart,
      end_frame: selectedRangeEnd,
      title: `Chapter ${next.chapters.length + 1}`,
      description: '',
      metadata: { authored_in: 'browser_editor' },
    })
    next.chapters.sort((left, right) => (
      left.start_frame - right.start_frame
      || left.end_frame - right.end_frame
      || left.id.localeCompare(right.id)
    ))
    commitEdit(next)
    setEditOperationError(null)
  }
  const mutateChapter = (chapterId: string, values: Partial<TimelineChapter>) => {
    if (!snapshot) return
    const next = structuredClone(snapshot)
    const chapter = next.chapters.find((row) => row.id === chapterId)
    if (!chapter) return
    Object.assign(chapter, values)
    commitEdit(next)
  }
  const removeChapter = (chapterId: string) => {
    if (!snapshot) return
    const next = structuredClone(snapshot)
    next.chapters = next.chapters.filter((chapter) => chapter.id !== chapterId)
    commitEdit(next)
  }

  if (detail.isLoading) return <Loading />
  if (detail.isError) return <ErrorNote error={detail.error} />
  if (!detail.data || !sequence || !currentRevision || !snapshot) return <ErrorNote error="Edit sequence unavailable." />
  const sourcePreview = choosePlaybackAsset(
    selectedMedia.data?.assets ?? [],
    sourceQuality,
  )
  const sourcePoster = selectedMedia.data?.assets.find((asset) => asset.kind === 'poster_frame')
  const sourceVideoStream = selectedMedia.data?.streams.find((stream) => stream.type === 'video')
  const sourceFrameRateNum = sourceVideoStream?.frame_rate_num ?? sequence.frame_rate_num
  const sourceFrameRateDen = sourceVideoStream?.frame_rate_den ?? sequence.frame_rate_den
  const timelineDuration = clips.reduce(
    (end, clip) => Math.max(end, clipStart(clip) + clipOut(clip) - clipIn(clip)),
    0,
  )
  const timelineDurationMs = framesToMilliseconds(
    timelineDuration,
    sequence.frame_rate_num,
    sequence.frame_rate_den,
  )
  const selectedRangeStart = rangeInFrame == null || rangeOutFrame == null
    ? null
    : Math.min(rangeInFrame, rangeOutFrame)
  const selectedRangeEnd = rangeInFrame == null || rangeOutFrame == null
    ? null
    : Math.max(rangeInFrame, rangeOutFrame)
  const selectedRangeWidth = selectedRangeStart == null || selectedRangeEnd == null
    ? 0
    : selectedRangeEnd - selectedRangeStart
  const renderCompareAssets = [
    (renderHistory.data ?? []).find((asset) => asset.id === renderCompareLeft),
    (renderHistory.data ?? []).find((asset) => asset.id === renderCompareRight),
  ]
  const syncRenderComparison = () => {
    const left = renderCompareLeftRef.current
    const right = renderCompareRightRef.current
    if (!left || !right) return
    const sharedTime = Number.isFinite(left.currentTime) ? left.currentTime : right.currentTime
    left.currentTime = sharedTime
    right.currentTime = sharedTime
    void Promise.allSettled([left.play(), right.play()])
  }
  const pauseRenderComparison = () => {
    renderCompareLeftRef.current?.pause()
    renderCompareRightRef.current?.pause()
  }

  return (
    <div className="mx-auto max-w-[1600px]">
      <PageHeader
        title={detail.data.edit_project.name}
        sub={<><Link className="hover:text-violet-300" to={`/projects/${projectId}/editor`}>Nonlinear editor</Link> / {sequence.name} / revision {currentRevision.revision}</>}
      />
      <div className="mb-4">
        <ProjectPresence
          projectId={projectId}
          surface="editor"
          contextId={sequence.id}
          state={dirty ? 'editing' : 'viewing'}
        />
      </div>
      {!hintDismissed && (
        <div className="mb-4 rounded-lg border border-sky-400/30 bg-sky-400/10 px-3 py-2 text-xs text-sky-200">
          <div className="flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <div className="font-semibold">New here? The basic loop</div>
              <div className="mt-1 space-y-0.5 text-sky-200/80">
                <div>① Add clips: pick a file in the bin and press Append to timeline.</div>
                <div>② Cut and trim on the timeline — Blade splits at the playhead, drag clip edges to trim.</div>
                <div>③ Save revision, then Render current revision to preview and download the result.</div>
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
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <button className="btn btn-accent" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? 'Saving…' : 'Save revision'}
        </button>
        <button className="btn" disabled={!undoStack.length} onClick={undo}>Undo</button>
        <button className="btn" disabled={!redoStack.length} onClick={redo}>Redo</button>
        <label className="flex items-center gap-1.5 text-xs text-zinc-500">
          Delivery
          <select
            className="input h-8 min-w-44"
            value={renderPreset}
            onChange={(event) => {
              setRenderPreset(event.target.value)
              const selected = renderPresets.data?.find(
                (preset) => preset.id === event.target.value,
              )
              if (selected?.output_kind === 'audio' && renderCaptionMode === 'burn_in') {
                setRenderCaptionMode('none')
              }
            }}
            title={renderPresets.data?.find((preset) => preset.id === renderPreset)?.description}
          >
            {(renderPresets.data ?? []).map((preset) => (
              <option key={preset.id} value={preset.id}>{preset.label}</option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-1.5 text-xs text-zinc-500">
          Captions
          <select
            className="input h-8 min-w-36"
            value={renderCaptionMode}
            onChange={(event) => setRenderCaptionMode(
              event.target.value as 'none' | 'sidecar' | 'burn_in',
            )}
          >
            <option value="none">None</option>
            <option value="sidecar">WebVTT sidecar</option>
            <option
              disabled={
                renderPresets.data?.find((preset) => preset.id === renderPreset)
                  ?.output_kind === 'audio'
              }
              value="burn_in"
            >
              Burn into video
            </option>
          </select>
        </label>
        <button className="btn" disabled={dirty || !clips.length || render.isPending} onClick={() => render.mutate(undefined)}>
          {render.isPending ? 'Queuing…' : 'Render current revision'}
        </button>
        <button
          aria-controls="editor-keyboard-shortcuts"
          aria-expanded={shortcutsOpen}
          className="btn"
          type="button"
          onClick={() => setShortcutsOpen((open) => !open)}
        >
          Keyboard shortcuts
        </button>
        <span className={`text-xs ${dirty ? 'text-amber-300' : 'text-emerald-300'}`}>{dirty ? 'Unsaved changes' : 'Revision saved'}</span>
        <span className="ml-auto text-xs text-zinc-500">{sequence.width}×{sequence.height} · {sequence.frame_rate_num}/{sequence.frame_rate_den} fps · {timelineDuration} frames · {msToClock(timelineDurationMs)}</span>
      </div>
      <div className="mb-4">
        <AdvancedSection count={12} id="videoeditor.interchange" label="Interchange & QA">
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <a
                className="btn"
                download={`${sequence.name}.edl`}
                href={`${API_BASE}/edit-sequences/${sequence.id}/interchange/cmx3600?revision_id=${currentRevision.id}`}
              >
                Export EDL
              </a>
              <label className={`btn ${dirty || importEdl.isPending ? 'pointer-events-none opacity-50' : ''}`}>
                {importEdl.isPending ? 'Importing…' : 'Import EDL'}
                <input
                  accept=".edl,text/plain"
                  className="hidden"
                  disabled={dirty || importEdl.isPending}
                  type="file"
                  onChange={(event) => {
                    const file = event.target.files?.[0]
                    event.target.value = ''
                    if (file) void file.text().then((edl) => importEdl.mutate(edl))
                  }}
                />
              </label>
              <a
                className="btn"
                download={`${sequence.name}.fcpxml`}
                href={`${API_BASE}/edit-sequences/${sequence.id}/interchange/fcpxml?revision_id=${currentRevision.id}`}
                title="Exports offline relink placeholders; no storage location or media bytes leave Studio."
              >
                Export FCPXML
              </a>
              <label className={`btn ${dirty || importFcpxml.isPending ? 'pointer-events-none opacity-50' : ''}`}>
                {importFcpxml.isPending ? 'Importing…' : 'Import FCPXML'}
                <input
                  accept=".fcpxml,application/xml,text/xml"
                  className="hidden"
                  disabled={dirty || importFcpxml.isPending}
                  type="file"
                  onChange={(event) => {
                    const file = event.target.files?.[0]
                    event.target.value = ''
                    if (file) void file.text().then((fcpxml) => importFcpxml.mutate(fcpxml))
                  }}
                />
              </label>
              <button className="btn" disabled={currentRevision.revision <= 1 || restore.isPending} onClick={() => restore.mutate(currentRevision.revision - 1)}>Undo to previous</button>
            </div>
          <section className="card p-4">
            <SectionTitle
              right={(
                <div className="flex gap-2">
                  <button
                    className="btn"
                    disabled={!renderCompareAssets.every(Boolean)}
                    type="button"
                    onClick={syncRenderComparison}
                  >
                    Sync play
                  </button>
                  <button
                    className="btn"
                    disabled={!renderCompareAssets.every(Boolean)}
                    type="button"
                    onClick={pauseRenderComparison}
                  >
                    Pause both
                  </button>
                </div>
              )}
            >
              Render comparison and technical validation
            </SectionTitle>
            {renderHistory.error ? <ErrorNote error={renderHistory.error} /> : null}
            <div className="grid gap-4 lg:grid-cols-2">
              {renderCompareAssets.map((asset, index) => {
                const validation = renderValidation(asset)
                const side = index === 0 ? 'A' : 'B'
                const selectedId = index === 0 ? renderCompareLeft : renderCompareRight
                const setSelectedId = index === 0
                  ? setRenderCompareLeft
                  : setRenderCompareRight
                return (
                  <article className="min-w-0 rounded border border-edge bg-panel2 p-3" key={side}>
                    <label>
                      <span className="label">Render {side}</span>
                      <select
                        className="input mb-3"
                        disabled={!renderHistory.data?.length}
                        value={selectedId ?? ''}
                        onChange={(event) => setSelectedId(event.target.value)}
                      >
                        {(renderHistory.data ?? []).map((renderAsset) => (
                          <option key={renderAsset.id} value={renderAsset.id}>
                            {String(renderAsset.meta.preset ?? 'custom').replaceAll('_', ' ')}
                            {' | '}{formatDate(renderAsset.created_at)}
                          </option>
                        ))}
                      </select>
                    </label>
                    {asset ? (
                      <>
                        {asset.meta.output_kind === 'audio' ? (
                          <div className="flex aspect-video items-center rounded bg-black p-6">
                            <audio
                              className="w-full"
                              controls
                              preload="metadata"
                              ref={(element) => {
                                if (index === 0) renderCompareLeftRef.current = element
                                else renderCompareRightRef.current = element
                              }}
                              src={`${API_BASE}/assets/${asset.id}/download?inline=true`}
                            />
                          </div>
                        ) : (
                          <video
                            className="aspect-video w-full rounded bg-black"
                            controls
                            preload="metadata"
                            ref={(element) => {
                              if (index === 0) renderCompareLeftRef.current = element
                              else renderCompareRightRef.current = element
                            }}
                            src={`${API_BASE}/assets/${asset.id}/download?inline=true`}
                          />
                        )}
                        <div className="mt-3 rounded border border-edge bg-ink/60 p-3 text-[11px]">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold uppercase tracking-wide text-zinc-400">
                              Technical validation
                            </span>
                            <span className={validation?.passed ? 'text-emerald-300' : 'text-rose-300'}>
                              {validation?.passed ? 'Passed' : 'Unavailable or failed'}
                            </span>
                          </div>
                          {validation ? (
                            <>
                              <div className="mt-2 text-zinc-500">
                                Expected: {renderSpec(validation.expected)}
                              </div>
                              <div className="mt-1 text-zinc-300">
                                Observed: {renderSpec(validation.observed)}
                              </div>
                              {validation.issues.length ? (
                                <ul className="mt-2 list-disc space-y-1 pl-4 text-rose-300">
                                  {validation.issues.map((issue, issueIndex) => (
                                    <li key={`${String(issue.code)}-${issueIndex}`}>
                                      {String(issue.code ?? 'validation issue').replaceAll('_', ' ')}
                                    </li>
                                  ))}
                                </ul>
                              ) : null}
                            </>
                          ) : (
                            <div className="mt-2 text-zinc-600">
                              This older render predates persisted conformance evidence.
                            </div>
                          )}
                        </div>
                      </>
                    ) : (
                      <div className="flex aspect-video items-center justify-center rounded bg-black text-sm text-zinc-600">
                        Render at least one saved revision to compare outputs.
                      </div>
                    )}
                  </article>
                )
              })}
            </div>
            <p className="mt-3 text-[11px] text-zinc-500">
              Sync play aligns both outputs to Render A's current time. Validation is
              repeated before and after Content Credentials embedding and must pass before storage.
            </p>
          </section>
          <section className="card p-4">
            <SectionTitle>Attributed revision comparison</SectionTitle>
            <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)_auto]">
              <label>
                <span className="label">Base revision</span>
                <select
                  className="input"
                  value={comparisonBase ?? ''}
                  onChange={(event) => setComparisonBase(Number(event.target.value))}
                >
                  {(revisions.data ?? []).map((revision) => (
                    <option key={revision.id} value={revision.revision}>
                      r{revision.revision} · {revision.author} · {revision.note || 'No note'}
                    </option>
                  ))}
                </select>
              </label>
              <div className="self-end pb-2 text-zinc-600">→</div>
              <label>
                <span className="label">Target revision</span>
                <select
                  className="input"
                  value={comparisonTarget ?? ''}
                  onChange={(event) => setComparisonTarget(Number(event.target.value))}
                >
                  {(revisions.data ?? []).map((revision) => (
                    <option key={revision.id} value={revision.revision}>
                      r{revision.revision} · {revision.author} · {revision.note || 'No note'}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className="btn self-end"
                type="button"
                disabled={
                  comparisonBase == null
                  || comparisonBase === currentRevision.revision
                  || dirty
                  || restore.isPending
                }
                onClick={() => {
                  if (comparisonBase != null) restore.mutate(comparisonBase)
                }}
              >
                Restore base as new revision
              </button>
            </div>
            {revisions.error ? <div className="mt-3"><ErrorNote error={revisions.error} /></div> : null}
            {revisionComparison.error ? <div className="mt-3"><ErrorNote error={revisionComparison.error} /></div> : null}
            {revisionComparison.isLoading ? <div className="mt-3"><Loading /></div> : null}
            {revisionComparison.data ? (
              <>
                <div className="mt-4 grid gap-2 sm:grid-cols-2">
                  {[revisionComparison.data.base, revisionComparison.data.target].map((revision) => (
                    <div className="rounded border border-edge bg-panel2 p-3 text-xs" key={revision.id}>
                      <div className="font-semibold text-zinc-200">Revision {revision.revision}</div>
                      <div className="mt-1 text-zinc-500">{revision.author} · {formatDate(revision.created_at)}</div>
                      <div className="mt-1 text-zinc-400">{revision.note || 'No revision note.'}</div>
                      <div className="mt-1 truncate font-mono text-[10px] text-zinc-600">{revision.input_hash}</div>
                    </div>
                  ))}
                </div>
                <div className="mt-3 flex flex-wrap gap-2 text-[11px] text-zinc-400">
                  <span className="rounded bg-panel2 px-2 py-1">{revisionComparison.data.change_count} changes</span>
                  <span className="rounded bg-panel2 px-2 py-1 text-emerald-300">{revisionComparison.data.added} added</span>
                  <span className="rounded bg-panel2 px-2 py-1 text-rose-300">{revisionComparison.data.removed} removed</span>
                  <span className="rounded bg-panel2 px-2 py-1 text-amber-300">{revisionComparison.data.modified} modified</span>
                  {Object.entries(revisionComparison.data.categories).map(([category, count]) => (
                    <span className="rounded border border-edge px-2 py-1" key={category}>{category.replaceAll('_', ' ')} {count}</span>
                  ))}
                </div>
                <div className="mt-3 max-h-96 space-y-2 overflow-y-auto">
                  {revisionComparison.data.changes.map((change, index) => (
                    <article className="rounded border border-edge bg-ink/50 p-3" key={`${change.category}-${change.entity_id ?? index}`}>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[10px] uppercase text-violet-300">{change.category}</span>
                        <span className={`text-[10px] uppercase ${
                          change.action === 'added'
                            ? 'text-emerald-300'
                            : change.action === 'removed'
                              ? 'text-rose-300'
                              : 'text-amber-300'
                        }`}>{change.action}</span>
                        <span className="text-xs font-medium text-zinc-200">{change.label}</span>
                        {change.track_name ? <span className="text-[10px] text-zinc-600">on {change.track_name}</span> : null}
                      </div>
                      <div className="mt-2 space-y-1">
                        {Object.entries(change.fields).map(([field, values]) => (
                          <div className="grid gap-1 text-[10px] sm:grid-cols-[120px_minmax(0,1fr)_auto_minmax(0,1fr)]" key={field}>
                            <span className="font-medium text-zinc-500">{field.replaceAll('_', ' ')}</span>
                            <span className="truncate rounded bg-panel2 px-2 py-1 text-rose-200" title={changeValue(values.before)}>{changeValue(values.before)}</span>
                            <span className="self-center text-zinc-700">→</span>
                            <span className="truncate rounded bg-panel2 px-2 py-1 text-emerald-200" title={changeValue(values.after)}>{changeValue(values.after)}</span>
                          </div>
                        ))}
                      </div>
                    </article>
                  ))}
                  {!revisionComparison.data.changes.length ? <Empty>These revisions contain identical edit decisions.</Empty> : null}
                </div>
              </>
            ) : null}
          </section>
          </div>
        </AdvancedSection>
      </div>
      {shortcutsOpen ? (
        <section
          aria-labelledby="editor-keyboard-shortcuts-title"
          className="card mb-4 p-4"
          id="editor-keyboard-shortcuts"
        >
          <div className="mb-3 flex flex-wrap items-start gap-3">
            <div>
              <h2
                className="text-sm font-semibold text-zinc-200"
                id="editor-keyboard-shortcuts-title"
              >
                Keyboard editing
              </h2>
              <p className="mt-1 max-w-3xl text-xs text-zinc-500">
                Focus a shortcut field and press the desired key combination. A collision
                swaps the two bindings so every command remains reachable. Mod means Ctrl
                on Windows/Linux and Command on macOS. Text fields retain native editing
                shortcuts except save.
              </p>
            </div>
            <button
              className="btn ml-auto"
              type="button"
              onClick={() => setShortcuts({ ...DEFAULT_EDITOR_SHORTCUTS })}
            >
              Reset defaults
            </button>
          </div>
          <div
            aria-live="polite"
            className="mb-3 text-xs text-violet-300"
            role="status"
          >
            {recordingShortcut
              ? `Recording ${EDITOR_SHORTCUT_COMMANDS.find((row) => row.id === recordingShortcut)?.label ?? recordingShortcut}.`
              : 'Bindings save in this browser.'}
          </div>
          <div className="grid max-h-80 gap-2 overflow-y-auto sm:grid-cols-2 xl:grid-cols-3">
            {EDITOR_SHORTCUT_COMMANDS.map((command) => (
              <label
                className="flex items-center gap-2 rounded border border-edge bg-panel2 px-2 py-1.5"
                key={command.id}
              >
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs text-zinc-300">
                    {command.label}
                  </span>
                  <span className="block text-[9px] uppercase tracking-wide text-zinc-600">
                    {command.group}
                  </span>
                </span>
                <input
                  aria-label={`${command.label} shortcut`}
                  className="input h-8 w-28 text-center font-mono text-xs"
                  readOnly
                  value={shortcuts[command.id] ?? ''}
                  onBlur={() => setRecordingShortcut(null)}
                  onFocus={() => setRecordingShortcut(command.id)}
                  onKeyDown={(event) => {
                    event.preventDefault()
                    event.stopPropagation()
                    const binding = eventShortcut(event.nativeEvent)
                    if (!binding) return
                    setShortcuts((current) => remapShortcut(
                      current,
                      command.id,
                      binding,
                    ))
                    event.currentTarget.blur()
                  }}
                />
              </label>
            ))}
          </div>
        </section>
      ) : null}
      {save.isError ? <div className="mb-3"><ErrorNote error={save.error} /></div> : null}
      {render.isError ? <div className="mb-3"><ErrorNote error={render.error} /></div> : null}
      {importEdl.isError ? <div className="mb-3"><ErrorNote error={importEdl.error} /></div> : null}
      {importFcpxml.isError ? <div className="mb-3"><ErrorNote error={importFcpxml.error} /></div> : null}

      <div className="grid gap-4 xl:grid-cols-[280px_minmax(0,1fr)]">
        <aside className="card min-h-0 p-3">
          <SectionTitle
            right={(
              <Link className="text-[11px] text-violet-300 hover:underline" to={`/projects/${projectId}`}>
                Manage
              </Link>
            )}
          >
            Media bin
          </SectionTitle>
          <label className="mb-2 block">
            <span className="label">Persistent bin</span>
            <select
              className="input"
              value={selectedCollectionId}
              onChange={(event) => setSelectedCollectionId(event.target.value)}
            >
              <option value="">All project video</option>
              {(collections.data ?? []).map((collection) => (
                <option key={collection.id} value={collection.id}>
                  {collection.name} ({collection.item_count}) [{collection.kind}]
                </option>
              ))}
            </select>
          </label>
          {selectedCollection ? (
            <div className="mb-3 rounded border border-edge bg-panel2 p-2 text-[10px] text-zinc-500">
              <div>{selectedCollection.description || 'Persistent project collection'}</div>
              {typeof selectedCollection.query.identity_id === 'string' ? (
                <div className="mt-1 text-sky-300">
                  Live identity collection | {selectedCollection.query.identity_id}
                </div>
              ) : null}
            </div>
          ) : null}
          <label className="mb-3 block">
            <span className="label">Search to timeline</span>
            <input
              className="input"
              placeholder="Media, transcript, or identity appearance"
              ref={editorSearchRef}
              type="search"
              value={editorSearch}
              onChange={(event) => setEditorSearch(event.target.value)}
            />
          </label>
          <div className="max-h-[68vh] space-y-2 overflow-y-auto">
            {editorSearch.trim().length >= 2 ? (
              <div className="mb-3 space-y-2 border-b border-edge pb-3">
                <div className="text-[10px] font-semibold uppercase tracking-wide text-zinc-500">
                  Search evidence
                </div>
                {editorSearchResults.isLoading ? <Loading /> : null}
                {editorSearchResults.error ? <ErrorNote error={editorSearchResults.error} /> : null}
                {(editorSearchResults.data?.items ?? []).map((hit) => {
                  const source = (media.data ?? []).find(
                    (row) => row.id === hit.media_file_id,
                  )
                  const range = source
                    ? searchHitSourceRange(hit, source.duration_ms)
                    : null
                  return (
                    <article
                      className="rounded border border-sky-400/20 bg-sky-400/5 p-2"
                      key={`${hit.kind}-${hit.entity_id}`}
                    >
                      <div className="flex items-center gap-2">
                        <span className="truncate text-xs font-medium text-zinc-200">
                          {hit.media_name ?? hit.title}
                        </span>
                        <span className="ml-auto text-[9px] uppercase text-sky-300">
                          {hit.kind}
                        </span>
                      </div>
                      <div className="mt-1 line-clamp-2 text-[10px] text-zinc-500">
                        {hit.snippet}
                      </div>
                      {range ? (
                        <div className="mt-1 font-mono text-[9px] text-zinc-600">
                          {msToClock(range.startMs, true)}-{msToClock(range.endMs, true)}
                        </div>
                      ) : null}
                      <button
                        className="btn mt-2"
                        disabled={!source || !range}
                        type="button"
                        onClick={() => appendSearchHit(hit)}
                      >
                        Append hit range
                      </button>
                    </article>
                  )
                })}
                {!editorSearchResults.isLoading
                && editorSearchResults.data
                && !editorSearchResults.data.items.length ? (
                  <Empty>No editable video evidence matched.</Empty>
                  ) : null}
              </div>
            ) : null}
            {videoMedia.map((source) => (
              <div
                className={`w-full rounded border p-2 text-left ${selectedMediaId === source.id ? 'border-violet-400/60 bg-violet-400/10' : 'border-edge bg-panel2 hover:border-violet-400/30'}`}
                key={source.id}
                role="button"
                tabIndex={0}
                onClick={() => setSelectedMediaId(source.id)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') setSelectedMediaId(source.id)
                }}
              >
                <div className="truncate text-sm font-medium text-zinc-200">{source.display_name}</div>
                <div className="mt-1 text-[11px] text-zinc-500">{msToClock(source.duration_ms)} · {bytesToMB(source.size_bytes)}</div>
                <button
                  className="btn mt-2"
                  type="button"
                  onClick={(event) => {
                    event.stopPropagation()
                    addClip(source)
                  }}
                >
                  Append to timeline
                </button>
              </div>
            ))}
            {!videoMedia.length ? (
              <Empty>
                {selectedCollection
                  ? 'This collection has no video or compound media.'
                  : 'Upload video to populate the bin.'}
              </Empty>
            ) : null}
          </div>
        </aside>

        <main className="min-w-0 space-y-4">
          <div className="grid gap-4 lg:grid-cols-2">
            <section className="card overflow-hidden p-3">
              <SectionTitle>Source monitor</SectionTitle>
              {sourcePreview ? (
                <>
                  <div className="mb-2 flex flex-wrap items-center gap-3 rounded border border-edge bg-panel2 p-2">
                    <label className="flex items-center gap-2 text-[10px] text-zinc-500">
                      Playback quality
                      <select
                        className="rounded border border-edge bg-ink px-2 py-1 text-zinc-300"
                        value={sourceQuality}
                        onChange={(event) => setSourceQuality(
                          event.target.value as PlaybackQuality,
                        )}
                      >
                        <option value="auto">Auto / adaptive</option>
                        <option value="adaptive">Adaptive HLS</option>
                        <option value="proxy">MP4 proxy</option>
                        <option value="original">Original</option>
                      </select>
                    </label>
                    <label className="flex items-center gap-2 text-[10px] text-zinc-500">
                      <input
                        checked={prefetchEnabled}
                        type="checkbox"
                        onChange={(event) => setPrefetchEnabled(event.target.checked)}
                      />
                      Prefetch next 2 proxy heads
                    </label>
                    <span className="ml-auto text-[9px] uppercase tracking-wide text-zinc-600">
                      using {sourcePreview.kind.replaceAll('_', ' ')}
                    </span>
                  </div>
                  <FrameAccurateVideoMonitor
                    src={`${API_BASE}/assets/${sourcePreview.id}/download?inline=true`}
                    adaptive={sourcePreview.kind === 'hls_playlist'}
                    poster={sourcePoster ? `${API_BASE}/assets/${sourcePoster.id}/download?inline=true` : undefined}
                    frameRateNum={sourceFrameRateNum}
                    frameRateDen={sourceFrameRateDen}
                    ariaLabel="Source monitor"
                  />
                </>
              ) : <Empty>Select a source clip.</Empty>}
            </section>
            <section className="card overflow-hidden p-3">
              <SectionTitle>Program monitor</SectionTitle>
              {programRender ? (
                <>
                  {programRender.meta.output_kind === 'audio' ? (
                    <div className="flex aspect-video items-center justify-center rounded bg-black p-6">
                      <div className="w-full max-w-xl">
                        <div className="mb-3 text-center text-xs font-semibold uppercase tracking-wide text-zinc-500">
                          Audio-only delivery
                        </div>
                        <audio
                          className="w-full"
                          controls
                          preload="metadata"
                          src={`${API_BASE}/assets/${programRender.id}/download?inline=true`}
                        />
                      </div>
                    </div>
                  ) : (
                    <FrameAccurateVideoMonitor
                      src={`${API_BASE}/assets/${programRender.id}/download?inline=true`}
                      frameRateNum={sequence.frame_rate_num}
                      frameRateDen={sequence.frame_rate_den}
                      frame={playheadFrame}
                      onFrameChange={setPlayheadFrame}
                      ariaLabel="Program monitor"
                    />
                  )}
                  <div className="mt-2 flex justify-between text-[11px] text-zinc-500">
                    <span>
                      Latest render
                      {typeof programRender.meta.preset === 'string'
                        ? ` · ${programRender.meta.preset.replaceAll('_', ' ')}`
                        : ''}
                    </span>
                    <span className="flex gap-3">
                      {typeof programRender.meta.caption_asset_id === 'string' ? (
                        <a className="text-violet-300 hover:underline" href={`${API_BASE}/assets/${programRender.meta.caption_asset_id}/download`} download>WebVTT</a>
                      ) : null}
                      <a className="text-violet-300 hover:underline" href={`${API_BASE}/assets/${programRender.id}/download`} download>Download</a>
                    </span>
                  </div>
                </>
              ) : (
                <div className="flex aspect-video items-center justify-center rounded bg-black px-6 text-center text-sm text-zinc-600">
                  {latestRender
                    ? 'The latest render is stale. Render the current saved revision to preview the program.'
                    : 'Render a saved revision to preview the program.'}
                </div>
              )}
            </section>
          </div>

          <section className="card overflow-x-auto p-3">
            <div className="mb-3 flex items-center justify-between">
              <SectionTitle>Timeline</SectionTitle>
              <span className="text-[11px] text-zinc-600">Every edit stays on the authoritative integer-frame grid.</span>
            </div>
            <div className="mb-3 flex flex-wrap items-end gap-2 rounded border border-edge bg-panel2 p-2">
              <button className="btn" disabled={!selectedClipId} type="button" onClick={performBlade} title="Split the selected clip at the playhead (Blade — B)">
                Split <span className="ml-1 text-[10px] text-zinc-500">B</span>
              </button>
              <button className="btn" disabled={!selectedClipId} type="button" onClick={performRippleDelete} title="Remove selected clip and close its duration (Ripple delete — Shift+Delete)">
                Delete · close gap
              </button>
              <label className="flex min-h-9 items-center gap-2 rounded border border-edge bg-ink px-3 text-xs text-zinc-300">
                <input
                  checked={snapEnabled}
                  type="checkbox"
                  onChange={(event) => setSnapEnabled(event.target.checked)}
                />
                Snap <span className="text-[10px] text-zinc-600">{shortcuts.toggle_snap}</span>
              </label>
              <label className="w-28">
                <span className="label">Tolerance</span>
                <input
                  className="input"
                  min="0"
                  step="1"
                  type="number"
                  value={snapToleranceFrames}
                  onChange={(event) => setSnapToleranceFrames(Math.max(0, Math.round(Number(event.target.value))))}
                />
              </label>
              <div className="h-8 w-px bg-edge" aria-hidden="true" />
              <button className="btn" type="button" onClick={() => setRangeInFrame(playheadFrame)}>
                Set in <span className="ml-1 text-[10px] text-zinc-500">I</span>
              </button>
              <button className="btn" type="button" onClick={() => setRangeOutFrame(playheadFrame)}>
                Set out <span className="ml-1 text-[10px] text-zinc-500">O</span>
              </button>
              <button
                className="btn"
                disabled={selectedRangeStart == null}
                type="button"
                onClick={() => {
                  setRangeInFrame(null)
                  setRangeOutFrame(null)
                  setEditOperationError(null)
                }}
              >
                Clear range
              </button>
              <button className="btn" disabled={!selectedRangeWidth} type="button" onClick={() => performRangeRemoval(false)} title="Remove the marked range and leave a gap (Lift)">
                Remove · keep gap
              </button>
              <button className="btn" disabled={!selectedRangeWidth} type="button" onClick={() => performRangeRemoval(true)} title="Remove the marked range and close the gap (Extract)">
                Remove · close gap
              </button>
              <button className="btn" disabled={!selectedRangeWidth} type="button" onClick={performSpeechMute} title="Non-destructively mute speech inside the selected frame range">
                Mute speech
              </button>
              <button
                className="btn"
                disabled={dirty || !selectedClipId || render.isPending}
                type="button"
                onClick={() => render.mutate({
                  scope_type: 'clip',
                  scope_id: selectedClipId ?? undefined,
                })}
                title="Export only the selected clip with provenance checks"
              >
                Export clip
              </button>
              <div className="ml-auto min-w-44 text-right font-mono text-[10px] text-zinc-500">
                {selectedRangeStart == null || selectedRangeEnd == null ? (
                  'No range selected'
                ) : (
                  <>
                    {selectedRangeStart}–{selectedRangeEnd} · {selectedRangeWidth} frames
                    <br />
                    {formatFrameTimecode(selectedRangeStart, sequence.frame_rate_num, sequence.frame_rate_den)}
                    {'–'}
                    {formatFrameTimecode(selectedRangeEnd, sequence.frame_rate_num, sequence.frame_rate_den)}
                  </>
                )}
              </div>
            </div>
            {editOperationError ? (
              <div className="mb-3 rounded border border-rose-500/30 bg-rose-950/20 px-3 py-2 text-xs text-rose-200">
                {editOperationError}
              </div>
            ) : null}
            <div className="min-w-[760px] space-y-2">
              <div className="grid grid-cols-[110px_minmax(0,1fr)] gap-2">
                <div className="rounded border border-edge bg-panel2 p-2">
                  <div className="text-xs font-semibold text-zinc-300">Playhead</div>
                  <div className="mt-1 font-mono text-[10px] text-violet-300">
                    {formatFrameTimecode(
                      playheadFrame,
                      sequence.frame_rate_num,
                      sequence.frame_rate_den,
                    )}
                  </div>
                </div>
                <div className="flex items-center rounded border border-edge bg-ink/60 px-3">
                  <input
                    className="w-full accent-violet-400"
                    type="range"
                    min={0}
                    max={Math.max(0, timelineDuration)}
                    step={1}
                    value={Math.min(playheadFrame, timelineDuration)}
                    aria-label="Sequence frame playhead"
                    onChange={(event) => setPlayheadFrame(Number(event.target.value))}
                  />
                  <span className="ml-3 min-w-20 text-right font-mono text-[10px] text-zinc-500">
                    frame {playheadFrame}
                  </span>
                </div>
              </div>
              <div className="grid grid-cols-[110px_minmax(0,1fr)] gap-2">
                <div className="rounded border border-edge bg-panel2 p-2">
                  <div className="text-xs font-semibold text-zinc-300">Review</div>
                  <div className="mt-1 text-[10px] uppercase text-zinc-600">markers & ranges</div>
                </div>
                <div className="relative min-h-12 rounded border border-edge bg-ink/60">
                  {timelineDuration && selectedRangeStart != null && selectedRangeEnd != null ? (
                    <div
                      className="pointer-events-none absolute top-0 z-10 h-full border-x border-cyan-300/60 bg-cyan-400/10"
                      style={{
                        left: `${selectedRangeStart / timelineDuration * 100}%`,
                        width: `${selectedRangeWidth / timelineDuration * 100}%`,
                      }}
                      aria-hidden="true"
                    />
                  ) : null}
                  {timelineDuration ? (
                    <div
                      className="pointer-events-none absolute top-0 z-20 h-full w-px bg-red-400"
                      style={{ left: `${playheadFrame / timelineDuration * 100}%` }}
                      aria-hidden="true"
                    />
                  ) : null}
                  {(timelineReviews.data ?? []).map((review) => {
                    const startFrame = millisecondsToFrames(review.start_ms ?? 0, sequence.frame_rate_num, sequence.frame_rate_den)
                    const endFrame = review.end_ms == null
                      ? startFrame
                      : millisecondsToFrames(review.end_ms, sequence.frame_rate_num, sequence.frame_rate_den)
                    const left = timelineDuration ? startFrame / timelineDuration * 100 : 0
                    const width = review.end_ms == null || !timelineDuration ? 0 : (endFrame - startFrame) / timelineDuration * 100
                    return review.end_ms == null ? (
                      <div
                        className="absolute top-0 h-full w-0.5 bg-amber-300"
                        key={review.id}
                        style={{ left: `${Math.min(100, Math.max(0, left))}%` }}
                        title={`${review.title} · ${review.assigned_to ?? 'unassigned'}`}
                      >
                        <span className="absolute top-1 left-1 max-w-40 truncate rounded bg-amber-950/90 px-1 text-[9px] whitespace-nowrap text-amber-100">{review.title}</span>
                      </div>
                    ) : (
                      <div
                        className="absolute top-2 h-7 overflow-hidden rounded border border-cyan-400/40 bg-cyan-400/15 px-1 text-[9px] leading-6 text-cyan-100"
                        key={review.id}
                        style={{
                          left: `${Math.min(100, Math.max(0, left))}%`,
                          width: `${Math.max(1, Math.min(100 - left, width))}%`,
                        }}
                        title={`${review.title} · ${review.assigned_to ?? 'unassigned'}`}
                      >
                        {review.title}
                      </div>
                    )
                  })}
                </div>
              </div>
              {snapshot.tracks.map((track) => (
                <div className="grid grid-cols-[110px_minmax(0,1fr)] gap-2" key={track.id}>
                  <div className="rounded border border-edge bg-panel2 p-2">
                    <div className="text-xs font-semibold text-zinc-300">{track.name}</div>
                    <div className="mt-1 text-[10px] uppercase text-zinc-600">{track.kind}</div>
                  </div>
                  <div className="relative min-h-20 rounded border border-edge bg-ink/60 p-2">
                    {timelineDuration && selectedRangeStart != null && selectedRangeEnd != null ? (
                      <div
                        className="pointer-events-none absolute top-0 z-10 h-full border-x border-cyan-300/60 bg-cyan-400/10"
                        style={{
                          left: `${selectedRangeStart / timelineDuration * 100}%`,
                          width: `${selectedRangeWidth / timelineDuration * 100}%`,
                        }}
                        aria-hidden="true"
                      />
                    ) : null}
                    {timelineDuration ? (
                      <div
                        className="pointer-events-none absolute top-0 z-20 h-full w-px bg-red-400"
                        style={{ left: `${playheadFrame / timelineDuration * 100}%` }}
                        aria-hidden="true"
                      />
                    ) : null}
                    {track.kind === 'video' ? track.clips.map((clip) => {
                      const left = timelineDuration ? clipStart(clip) / timelineDuration * 100 : 0
                      const width = timelineDuration ? (clipOut(clip) - clipIn(clip)) / timelineDuration * 100 : 10
                      return (
                        <button
                          className={`absolute top-2 h-16 overflow-hidden rounded border px-2 text-left ${selectedClipId === clip.id ? 'border-violet-300 bg-violet-400/25' : 'border-violet-400/30 bg-violet-400/10'}`}
                          key={clip.id}
                          style={{ left: `${left}%`, width: `${Math.max(width, 2)}%` }}
                          type="button"
                          onClick={() => setSelectedClipId(clip.id)}
                        >
                          <span className="block truncate text-xs font-medium text-zinc-200">{clip.name}</span>
                          <span className="mt-1 block truncate text-[10px] text-zinc-500">{clipOut(clip) - clipIn(clip)} frames</span>
                          {clip.effects.some((effect) => effect.enabled) ? (
                            <span className="mt-1 block truncate text-[10px] text-violet-200">
                              {clip.effects.filter((effect) => effect.enabled).map((effect) => effect.type).join(' · ')}
                            </span>
                          ) : null}
                        </button>
                      )
                    }) : null}
                  </div>
                </div>
              ))}
            </div>
          </section>

          <section className="card p-4">
            <SectionTitle right={<Link className="btn" to={`/projects/${projectId}/reviews`}>Open review workspace</Link>}>Timeline markers, ranges, and assignments</SectionTitle>
            <form
              className="grid gap-3 md:grid-cols-2 xl:grid-cols-5"
              onSubmit={(event) => {
                event.preventDefault()
                createTimelineReview.mutate()
              }}
            >
              <label><span className="label">Title</span><input className="input" required value={reviewTitle} onChange={(event) => setReviewTitle(event.target.value)} /></label>
              <label><span className="label">Start seconds</span><input className="input" min="0" step="0.001" type="number" required value={reviewStartSeconds} onChange={(event) => setReviewStartSeconds(event.target.value)} /></label>
              <label><span className="label">End seconds (range)</span><input className="input" min="0" step="0.001" type="number" value={reviewEndSeconds} onChange={(event) => setReviewEndSeconds(event.target.value)} /></label>
              <label><span className="label">Assign reviewer</span><input className="input" type="email" value={reviewAssignee} onChange={(event) => setReviewAssignee(event.target.value)} /></label>
              <button className="btn btn-accent self-end" disabled={createTimelineReview.isPending || !reviewTitle.trim()} type="submit">Add marker / range</button>
              <label className="md:col-span-2 xl:col-span-5"><span className="label">Review note</span><textarea className="input min-h-16" value={reviewDescription} onChange={(event) => setReviewDescription(event.target.value)} /></label>
            </form>
            {createTimelineReview.error ? <div className="mt-3"><ErrorNote error={createTimelineReview.error} /></div> : null}
            <div className="mt-4 grid gap-2 md:grid-cols-2">
              {(timelineReviews.data ?? []).map((review) => (
                <article className="rounded border border-edge bg-panel2 p-3" key={review.id}>
                  <div className="flex items-center justify-between gap-2">
                    <div className="truncate text-sm font-medium text-zinc-200">{review.title}</div>
                    <span className="text-[10px] uppercase text-violet-300">{review.state.replaceAll('_', ' ')}</span>
                  </div>
                  <div className="mt-1 text-[11px] text-zinc-500">
                    {msToClock(review.start_ms)}
                    {review.end_ms == null ? ' marker' : `–${msToClock(review.end_ms)}`}
                    {' · '}{review.assigned_to ?? 'unassigned'}
                    {' · '}{review.comment_count} comment{review.comment_count === 1 ? '' : 's'}
                  </div>
                </article>
              ))}
              {!timelineReviews.isLoading && !(timelineReviews.data ?? []).length ? <Empty>No timeline review annotations yet.</Empty> : null}
            </div>
          </section>

          {selectedClipId ? (() => {
            const clip = clips.find((row) => row.id === selectedClipId)
            if (!clip) return null
            const crop = clip.effects.find((effect) => effect.type === 'crop')
            const transform = clip.effects.find((effect) => effect.type === 'transform')
            const opacity = clip.effects.find((effect) => effect.type === 'opacity')
            const blur = clip.effects.find((effect) => effect.type === 'blur')
            const pixelate = clip.effects.find((effect) => effect.type === 'pixelate')
            const title = clip.effects.find((effect) => effect.type === 'title')
            const volume = clip.effects.find((effect) => effect.type === 'volume')
            const pan = clip.effects.find((effect) => effect.type === 'pan')
            const fade = clip.effects.find((effect) => effect.type === 'fade')
            const clipDurationFrames = clipOut(clip) - clipIn(clip)
            const cropParameters = {
              left: effectNumber(crop, 'left', 0.1),
              top: effectNumber(crop, 'top', 0.1),
              width: effectNumber(crop, 'width', 0.8),
              height: effectNumber(crop, 'height', 0.8),
            }
            const transformParameters = {
              position_x: effectNumber(transform, 'position_x', 0),
              position_y: effectNumber(transform, 'position_y', 0),
              scale: effectNumber(transform, 'scale', 1),
              rotation_degrees: effectNumber(transform, 'rotation_degrees', 0),
            }
            const titleParameters = {
              text: effectString(title, 'text', 'Title'),
              layout: effectString(title, 'layout', 'lower_third'),
              size: effectNumber(title, 'size', 0.06),
              font_color: effectString(title, 'font_color', '#FFFFFF'),
              background_color: effectString(title, 'background_color', '#18181B'),
              background_opacity: effectNumber(title, 'background_opacity', 0.7),
            }
            const fadeParameters = {
              in_frames: effectNumber(
                fade,
                'in_frames',
                Math.floor(clipDurationFrames / 4),
              ),
              out_frames: effectNumber(
                fade,
                'out_frames',
                Math.floor(clipDurationFrames / 4),
              ),
            }
            return (
              <section className="card p-4">
                <SectionTitle>Clip inspector</SectionTitle>
                <div className="grid gap-3 sm:grid-cols-3">
                  <label><span className="label">Timeline start (frame)</span><input className="input" type="number" min="0" step="1" value={clipStart(clip)} onChange={(event) => performMove(Math.round(Number(event.target.value)))} /></label>
                  <label><span className="label">Source in (frame)</span><input className="input" type="number" min="0" step="1" max={clipOut(clip) - 1} value={clipIn(clip)} onChange={(event) => mutateClip(clip.id, { source_start_frame: Number(event.target.value) })} /></label>
                  <label><span className="label">Source out (frame)</span><input className="input" type="number" min={clipIn(clip) + 1} step="1" value={clipOut(clip)} onChange={(event) => mutateClip(clip.id, { source_end_frame: Number(event.target.value) })} /></label>
                </div>
                <div className="mt-2 text-xs text-zinc-500">
                  Program {msToClock(framesToMilliseconds(clipStart(clip), sequence.frame_rate_num, sequence.frame_rate_den))}
                  {' · '}duration {msToClock(framesToMilliseconds(clipOut(clip) - clipIn(clip), sequence.frame_rate_num, sequence.frame_rate_den))}
                </div>
                <div className="mt-4 rounded border border-edge bg-panel2 p-3">
                  <p className="mb-2 text-[11px] text-zinc-500">
                    Ripple moves everything after the cut · Roll shifts the boundary between
                    neighbors · Slip changes which part of the source plays · Slide moves the
                    clip between its neighbors.
                  </p>
                  <div className="flex flex-wrap items-end gap-2">
                    <label className="w-28">
                      <span className="label">Edit frames</span>
                      <input
                        className="input"
                        min="1"
                        step="1"
                        type="number"
                        value={editAmountFrames}
                        onChange={(event) => setEditAmountFrames(Math.max(1, Math.round(Number(event.target.value))))}
                      />
                    </label>
                    <button className="btn" type="button" onClick={() => performRippleTrim(-editAmountFrames)} title="Shorten this clip's end and pull everything after it earlier.">Ripple trim −</button>
                    <button className="btn" type="button" onClick={() => performRippleTrim(editAmountFrames)} title="Extend this clip's end and push everything after it later.">Ripple trim +</button>
                    <button className="btn" type="button" onClick={() => performRoll(-editAmountFrames)} title="Move the cut between this clip and its neighbor earlier without changing the sequence length.">Roll −</button>
                    <button className="btn" type="button" onClick={() => performRoll(editAmountFrames)} title="Move the cut between this clip and its neighbor later without changing the sequence length.">Roll +</button>
                    <button className="btn" type="button" onClick={() => performSlip(-editAmountFrames)} title="Play an earlier part of the source without moving the clip on the timeline.">Slip −</button>
                    <button className="btn" type="button" onClick={() => performSlip(editAmountFrames)} title="Play a later part of the source without moving the clip on the timeline.">Slip +</button>
                    <button className="btn" type="button" onClick={() => performSlide(-editAmountFrames)} title="Move this clip earlier while trimming its neighbors to keep the sequence length.">Slide −</button>
                    <button className="btn" type="button" onClick={() => performSlide(editAmountFrames)} title="Move this clip later while trimming its neighbors to keep the sequence length.">Slide +</button>
                  </div>
                  <p className="mt-2 text-[11px] text-zinc-500">
                    Roll and slide require contiguous neighbors. Slip and trims are bounded by the known source duration.
                  </p>
                </div>
                <div className="mt-4 border-t border-edge pt-4">
                  <div className="mb-3 text-sm font-semibold text-zinc-300">Rendered audio treatment</div>
                  <div className="grid gap-3 lg:grid-cols-2">
                    <div className="rounded border border-edge bg-panel2 p-3">
                      <label className="flex items-center gap-2 text-sm text-zinc-300">
                        <input
                          checked={!!volume}
                          type="checkbox"
                          onChange={(event) => setClipEffect(
                            clip.id,
                            'volume',
                            event.target.checked ? { gain_db: -3 } : null,
                          )}
                        />
                        Clip gain
                      </label>
                      {volume ? (
                        <label className="mt-3 block">
                          <span className="label">Gain (dB)</span>
                          <input
                            className="input"
                            max="24"
                            min="-60"
                            step="0.5"
                            type="number"
                            value={effectNumber(volume, 'gain_db', -3)}
                            onChange={(event) => setClipEffect(
                              clip.id,
                              'volume',
                              { gain_db: Number(event.target.value) },
                            )}
                          />
                        </label>
                      ) : null}
                    </div>
                    <div className="rounded border border-edge bg-panel2 p-3">
                      <label className="flex items-center gap-2 text-sm text-zinc-300">
                        <input
                          checked={!!pan}
                          type="checkbox"
                          onChange={(event) => setClipEffect(
                            clip.id,
                            'pan',
                            event.target.checked ? { balance: 0 } : null,
                          )}
                        />
                        Stereo pan
                      </label>
                      {pan ? (
                        <label className="mt-3 block">
                          <span className="label">
                            Balance ({Math.round(effectNumber(pan, 'balance', 0) * 100)})
                          </span>
                          <input
                            className="w-full"
                            max="100"
                            min="-100"
                            step="1"
                            type="range"
                            value={Math.round(effectNumber(pan, 'balance', 0) * 100)}
                            onChange={(event) => setClipEffect(
                              clip.id,
                              'pan',
                              { balance: Number(event.target.value) / 100 },
                            )}
                          />
                          <span className="flex justify-between text-[10px] text-zinc-600">
                            <span>Left</span><span>Center</span><span>Right</span>
                          </span>
                        </label>
                      ) : null}
                    </div>
                    <div className="rounded border border-edge bg-panel2 p-3">
                      <label className="flex items-center gap-2 text-sm text-zinc-300">
                        <input
                          checked={!!fade}
                          type="checkbox"
                          onChange={(event) => setClipEffect(
                            clip.id,
                            'fade',
                            event.target.checked ? fadeParameters : null,
                          )}
                        />
                        Audio fades
                      </label>
                      {fade ? (
                        <div className="mt-3 grid grid-cols-2 gap-2">
                          <label>
                            <span className="label">Fade in (frames)</span>
                            <input
                              className="input"
                              max={clipDurationFrames - fadeParameters.out_frames}
                              min="0"
                              step="1"
                              type="number"
                              value={fadeParameters.in_frames}
                              onChange={(event) => {
                                const requested = Math.max(
                                  0,
                                  Math.round(Number(event.target.value)),
                                )
                                setClipEffect(clip.id, 'fade', {
                                  ...fadeParameters,
                                  in_frames: Math.min(
                                    requested,
                                    clipDurationFrames - fadeParameters.out_frames,
                                  ),
                                })
                              }}
                            />
                          </label>
                          <label>
                            <span className="label">Fade out (frames)</span>
                            <input
                              className="input"
                              max={clipDurationFrames - fadeParameters.in_frames}
                              min="0"
                              step="1"
                              type="number"
                              value={fadeParameters.out_frames}
                              onChange={(event) => {
                                const requested = Math.max(
                                  0,
                                  Math.round(Number(event.target.value)),
                                )
                                setClipEffect(clip.id, 'fade', {
                                  ...fadeParameters,
                                  out_frames: Math.min(
                                    requested,
                                    clipDurationFrames - fadeParameters.in_frames,
                                  ),
                                })
                              }}
                            />
                          </label>
                        </div>
                      ) : null}
                    </div>
                  </div>
                </div>
                <div className="mt-4 border-t border-edge pt-4">
                  <div className="mb-3 text-sm font-semibold text-zinc-300">Rendered appearance effects</div>
                  <div className="grid gap-3 lg:grid-cols-2">
                    <div className="rounded border border-edge bg-panel2 p-3 lg:col-span-2">
                      <label className="flex items-center gap-2 text-sm text-zinc-300">
                        <input
                          checked={!!transform}
                          type="checkbox"
                          onChange={(event) => setClipEffect(
                            clip.id,
                            'transform',
                            event.target.checked ? transformParameters : null,
                          )}
                        />
                        Position, scale, and rotation
                      </label>
                      {transform ? (
                        <div className="mt-3 grid grid-cols-2 gap-2 lg:grid-cols-4">
                          <label>
                            <span className="label">Horizontal position %</span>
                            <input
                              className="input"
                              max="100"
                              min="-100"
                              step="1"
                              type="number"
                              value={Math.round(transformParameters.position_x * 100)}
                              onChange={(event) => setClipEffect(
                                clip.id,
                                'transform',
                                {
                                  ...transformParameters,
                                  position_x: Number(event.target.value) / 100,
                                },
                              )}
                            />
                          </label>
                          <label>
                            <span className="label">Vertical position %</span>
                            <input
                              className="input"
                              max="100"
                              min="-100"
                              step="1"
                              type="number"
                              value={Math.round(transformParameters.position_y * 100)}
                              onChange={(event) => setClipEffect(
                                clip.id,
                                'transform',
                                {
                                  ...transformParameters,
                                  position_y: Number(event.target.value) / 100,
                                },
                              )}
                            />
                          </label>
                          <label>
                            <span className="label">Scale %</span>
                            <input
                              className="input"
                              max="400"
                              min="10"
                              step="1"
                              type="number"
                              value={Math.round(transformParameters.scale * 100)}
                              onChange={(event) => setClipEffect(
                                clip.id,
                                'transform',
                                {
                                  ...transformParameters,
                                  scale: Number(event.target.value) / 100,
                                },
                              )}
                            />
                          </label>
                          <label>
                            <span className="label">Rotation degrees</span>
                            <input
                              className="input"
                              max="180"
                              min="-180"
                              step="0.5"
                              type="number"
                              value={transformParameters.rotation_degrees}
                              onChange={(event) => setClipEffect(
                                clip.id,
                                'transform',
                                {
                                  ...transformParameters,
                                  rotation_degrees: Number(event.target.value),
                                },
                              )}
                            />
                          </label>
                        </div>
                      ) : null}
                    </div>
                    <div className="rounded border border-edge bg-panel2 p-3">
                      <label className="flex items-center gap-2 text-sm text-zinc-300">
                        <input
                          checked={!!crop}
                          type="checkbox"
                          onChange={(event) => setClipEffect(
                            clip.id,
                            'crop',
                            event.target.checked ? cropParameters : null,
                          )}
                        />
                        Crop and reframe
                      </label>
                      {crop ? (
                        <div className="mt-3 grid grid-cols-4 gap-2">
                          {(['left', 'top', 'width', 'height'] as const).map((name) => (
                            <label key={name}>
                              <span className="label capitalize">{name} %</span>
                              <input
                                className="input"
                                max="100"
                                min={name === 'width' || name === 'height' ? '5' : '0'}
                                step="1"
                                type="number"
                                value={Math.round(cropParameters[name] * 100)}
                                onChange={(event) => {
                                  const requested = Number(event.target.value) / 100
                                  const updated = { ...cropParameters, [name]: requested }
                                  if (name === 'left') updated.left = Math.min(Math.max(0, requested), 1 - updated.width)
                                  if (name === 'top') updated.top = Math.min(Math.max(0, requested), 1 - updated.height)
                                  if (name === 'width') updated.width = Math.min(Math.max(0.05, requested), 1 - updated.left)
                                  if (name === 'height') updated.height = Math.min(Math.max(0.05, requested), 1 - updated.top)
                                  setClipEffect(clip.id, 'crop', updated)
                                }}
                              />
                            </label>
                          ))}
                        </div>
                      ) : null}
                    </div>
                    <div className="rounded border border-edge bg-panel2 p-3">
                      <label className="flex items-center gap-2 text-sm text-zinc-300">
                        <input
                          checked={!!opacity}
                          type="checkbox"
                          onChange={(event) => setClipEffect(
                            clip.id,
                            'opacity',
                            event.target.checked ? { value: 0.8 } : null,
                          )}
                        />
                        Opacity against black
                      </label>
                      {opacity ? (
                        <label className="mt-3 block">
                          <span className="label">Opacity %</span>
                          <input
                            className="w-full"
                            max="100"
                            min="0"
                            type="range"
                            value={Math.round(effectNumber(opacity, 'value', 0.8) * 100)}
                            onChange={(event) => setClipEffect(
                              clip.id,
                              'opacity',
                              { value: Number(event.target.value) / 100 },
                            )}
                          />
                        </label>
                      ) : null}
                    </div>
                    <div className="rounded border border-edge bg-panel2 p-3">
                      <label className="flex items-center gap-2 text-sm text-zinc-300">
                        <input
                          checked={!!blur}
                          type="checkbox"
                          onChange={(event) => setClipEffect(
                            clip.id,
                            'blur',
                            event.target.checked ? { radius: 8 } : null,
                          )}
                        />
                        Blur
                      </label>
                      {blur ? (
                        <label className="mt-3 block">
                          <span className="label">Radius</span>
                          <input
                            className="input"
                            max="50"
                            min="1"
                            step="1"
                            type="number"
                            value={effectNumber(blur, 'radius', 8)}
                            onChange={(event) => setClipEffect(
                              clip.id,
                              'blur',
                              { radius: Number(event.target.value) },
                            )}
                          />
                        </label>
                      ) : null}
                    </div>
                    <div className="rounded border border-edge bg-panel2 p-3">
                      <label className="flex items-center gap-2 text-sm text-zinc-300">
                        <input
                          checked={!!pixelate}
                          type="checkbox"
                          onChange={(event) => setClipEffect(
                            clip.id,
                            'pixelate',
                            event.target.checked ? { block_size: 12 } : null,
                          )}
                        />
                        Pixelate
                      </label>
                      {pixelate ? (
                        <label className="mt-3 block">
                          <span className="label">Block size</span>
                          <input
                            className="input"
                            max="64"
                            min="2"
                            step="1"
                            type="number"
                            value={effectNumber(pixelate, 'block_size', 12)}
                            onChange={(event) => setClipEffect(
                              clip.id,
                              'pixelate',
                              { block_size: Number(event.target.value) },
                            )}
                          />
                        </label>
                      ) : null}
                    </div>
                    <div className="rounded border border-edge bg-panel2 p-3 lg:col-span-2">
                      <label className="flex items-center gap-2 text-sm text-zinc-300">
                        <input
                          checked={!!title}
                          type="checkbox"
                          onChange={(event) => setClipEffect(
                            clip.id,
                            'title',
                            event.target.checked ? titleParameters : null,
                          )}
                        />
                        Title or lower third
                      </label>
                      {title ? (
                        <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-6">
                          <label className="sm:col-span-2 lg:col-span-3">
                            <span className="label">Text (two lines maximum)</span>
                            <textarea
                              className="input min-h-20"
                              maxLength={200}
                              value={titleParameters.text}
                              onChange={(event) => setClipEffect(
                                clip.id,
                                'title',
                                { ...titleParameters, text: event.target.value },
                              )}
                            />
                          </label>
                          <label>
                            <span className="label">Layout</span>
                            <select
                              className="input"
                              value={titleParameters.layout}
                              onChange={(event) => setClipEffect(
                                clip.id,
                                'title',
                                { ...titleParameters, layout: event.target.value },
                              )}
                            >
                              <option value="title">Centered title</option>
                              <option value="lower_third">Lower third</option>
                            </select>
                          </label>
                          <label>
                            <span className="label">Size % of frame</span>
                            <input
                              className="input"
                              max="15"
                              min="2"
                              step="1"
                              type="number"
                              value={Math.round(titleParameters.size * 100)}
                              onChange={(event) => setClipEffect(
                                clip.id,
                                'title',
                                {
                                  ...titleParameters,
                                  size: Number(event.target.value) / 100,
                                },
                              )}
                            />
                          </label>
                          <label>
                            <span className="label">Text color</span>
                            <input
                              className="input h-10"
                              type="color"
                              value={titleParameters.font_color}
                              onChange={(event) => setClipEffect(
                                clip.id,
                                'title',
                                { ...titleParameters, font_color: event.target.value },
                              )}
                            />
                          </label>
                          <label>
                            <span className="label">Background</span>
                            <input
                              className="input h-10"
                              type="color"
                              value={titleParameters.background_color}
                              onChange={(event) => setClipEffect(
                                clip.id,
                                'title',
                                { ...titleParameters, background_color: event.target.value },
                              )}
                            />
                          </label>
                          <label className="sm:col-span-2 lg:col-span-6">
                            <span className="label">
                              Background opacity {Math.round(titleParameters.background_opacity * 100)}%
                            </span>
                            <input
                              className="w-full"
                              max="100"
                              min="0"
                              type="range"
                              value={Math.round(titleParameters.background_opacity * 100)}
                              onChange={(event) => setClipEffect(
                                clip.id,
                                'title',
                                {
                                  ...titleParameters,
                                  background_opacity: Number(event.target.value) / 100,
                                },
                              )}
                            />
                          </label>
                        </div>
                      ) : null}
                    </div>
                  </div>
                  <p className="mt-3 text-xs text-zinc-500">
                    Effect order is revisioned and every applied value is recorded in render provenance.
                  </p>
                </div>
                <button className="btn btn-danger mt-3" type="button" onClick={() => removeClip(clip.id)}>Remove clip</button>
              </section>
            )
          })() : null}

          <section className="card p-4">
            <div className="flex items-center justify-between">
              <SectionTitle>Captions</SectionTitle>
              <button className="btn" type="button" onClick={addCaption}>Add caption</button>
            </div>
            <div className="space-y-3">
              {snapshot.captions.map((caption) => (
                <div className="rounded border border-edge bg-panel2 p-3" key={caption.id}>
                  <div className="grid gap-3 sm:grid-cols-[120px_120px_minmax(0,1fr)_100px_auto]">
                    <label><span className="label">Start frame</span><input className="input" type="number" min="0" step="1" value={caption.start_frame} onChange={(event) => mutateCaption(caption.id, { start_frame: Number(event.target.value) })} /></label>
                    <label><span className="label">End frame</span><input className="input" type="number" min={caption.start_frame + 1} step="1" value={caption.end_frame} onChange={(event) => mutateCaption(caption.id, { end_frame: Number(event.target.value) })} /></label>
                    <label><span className="label">Text</span><input className="input" maxLength={4000} value={caption.text} onChange={(event) => mutateCaption(caption.id, { text: event.target.value })} /></label>
                    <label><span className="label">Position</span><select className="input" value={caption.position} onChange={(event) => mutateCaption(caption.id, { position: event.target.value as 'bottom' | 'top' })}><option value="bottom">Bottom</option><option value="top">Top</option></select></label>
                    <button className="btn btn-danger self-end" type="button" onClick={() => removeCaption(caption.id)}>Remove</button>
                  </div>
                </div>
              ))}
              {!snapshot.captions.length ? <Empty>Add frame-bound captions to deliver a WebVTT sidecar.</Empty> : null}
            </div>
          </section>

          <section className="card p-4">
            <div className="flex items-center justify-between">
              <SectionTitle>Chapters</SectionTitle>
              <button
                className="btn"
                disabled={!selectedRangeWidth}
                type="button"
                onClick={addChapter}
              >
                Add from in/out
              </button>
            </div>
            <div className="space-y-3">
              {snapshot.chapters.map((chapter) => (
                <div className="rounded border border-edge bg-panel2 p-3" key={chapter.id}>
                  <div className="grid gap-3 lg:grid-cols-[120px_120px_minmax(0,1fr)_minmax(0,1fr)_auto_auto]">
                    <label><span className="label">Start frame</span><input className="input" type="number" min="0" step="1" value={chapter.start_frame} onChange={(event) => mutateChapter(chapter.id, { start_frame: Number(event.target.value) })} /></label>
                    <label><span className="label">End frame</span><input className="input" type="number" min={chapter.start_frame + 1} step="1" value={chapter.end_frame} onChange={(event) => mutateChapter(chapter.id, { end_frame: Number(event.target.value) })} /></label>
                    <label><span className="label">Title</span><input className="input" maxLength={300} value={chapter.title} onChange={(event) => mutateChapter(chapter.id, { title: event.target.value })} /></label>
                    <label><span className="label">Description</span><input className="input" maxLength={4000} value={chapter.description} onChange={(event) => mutateChapter(chapter.id, { description: event.target.value })} /></label>
                    <button
                      className="btn self-end"
                      disabled={dirty || render.isPending}
                      type="button"
                      onClick={() => render.mutate({
                        scope_type: 'chapter',
                        scope_id: chapter.id,
                      })}
                    >
                      Export chapter
                    </button>
                    <button className="btn btn-danger self-end" type="button" onClick={() => removeChapter(chapter.id)}>Remove</button>
                  </div>
                </div>
              ))}
              {!snapshot.chapters.length ? <Empty>Set in/out points to author an exact, exportable chapter.</Empty> : null}
            </div>
          </section>
        </main>
      </div>
    </div>
  )
}
