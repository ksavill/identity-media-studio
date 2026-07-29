// The media workspace: opening a file lands on Overview, with the segment
// editor and the other file tools available as explicit deep-linkable tabs.
// The editor tab stays mounted across switches so unsaved edits survive.

import { useEffect, useRef, useState } from 'react'
import type { RefObject } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { API_BASE, api, audioUrl, DOWNLOADABLE_KINDS, transcriptExportUrl } from '../lib/api'
import { useUiState } from '../lib/uiState'
import type {
  AssetOut,
  CrossModalAssociationOut,
  ExternalReviewLinkCreated,
  ExternalReviewLinkOut,
  FaceNamingPolicyOut,
  MediaDetailOut,
  MediaPreset,
  JobOut,
  IdentityPage,
  IdentityObservationSimilarityOut,
  PhotoFaceOut,
  PhotoSimilarOut,
  NormalizedMediaRegion,
  RenderOut,
  ReviewThreadOut,
  RevisionOut,
  SegmentsResponse,
  SpeakerOut,
  SyntheticAudioDetectionOut,
  VoiceProfileOut,
  VideoIdentityCorrectionOut,
  VideoIdentityCorrectionResult,
} from '../lib/api'
import { bytesToMB, formatDate, msToClock, shortId } from '../lib/format'
import { StatusChip } from '../components/StatusChip'
import { TranscriptView } from '../components/TranscriptView'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { SegmentEditor } from '../editor/SegmentEditor'
import { showToast } from '../lib/toast'
import { DubbingPanel } from '../components/DubbingPanel'
import { AdvancedSection, AdvancedSummaryChip } from '../components/AdvancedSection'
import { ConfirmDialog } from '../components/Dialog'
import { HelpTip } from '../components/HelpTip'
import { mediaTabSearchParams } from '../lib/mediaTabNavigation.mjs'

type MediaTab = 'editor' | 'overview' | 'faces' | 'activity' | 'voice'

const MEDIA_TABS: { id: MediaTab; label: string; hint: string }[] = [
  { id: 'editor', label: 'Editor', hint: 'Cut, label and retime' },
  { id: 'overview', label: 'Overview', hint: 'Listen and read' },
  { id: 'faces', label: 'Faces', hint: 'Detect, review and name' },
  { id: 'activity', label: 'History', hint: 'Assets, segments and revisions' },
  { id: 'voice', label: 'Voice replacement', hint: 'Create and review renders' },
]

const ASSET_KIND_LABELS: Record<string, string> = {
  source: 'Original upload',
  proxy_wav: 'Listening copy (WAV)',
  master_wav: 'Master audio (WAV)',
  restored_audio: 'Restored audio',
  normalized_audio: 'Loudness-normalized audio',
  clone_mix: 'Voice-replaced mix',
  vocal_stem: 'Isolated vocals',
  instrumental_stem: 'Background / instrumental',
  hls_playlist: 'Streaming video (HLS)',
  video_proxy: 'Streaming copy (MP4)',
  poster_frame: 'Poster frame',
  photo_preview: 'Photo preview',
  photo_redaction: 'Redacted photo',
  video_redaction: 'Redacted video',
  video_thumbnail: 'Video thumbnail',
  scene_index: 'Scene index',
  sequence_render: 'Editor render',
  transcript: 'Transcript',
  redacted_transcript: 'Redacted transcript',
  translated_transcript: 'Translated transcript',
  transcript_safety_analysis: 'Transcript safety analysis',
  audio_event_analysis: 'Audio event analysis',
  dubbed_audio: 'Dubbed audio',
  dubbed_media: 'Dubbed video',
  voice_lab_output: 'Voice Lab render',
  face_replacement_output: 'Face-replaced video',
  face_replacement_preview: 'Face replacement preview',
  export_bundle: 'Export bundle',
  peaks: 'Waveform data',
}

function assetKindLabel(kind: string): string {
  return ASSET_KIND_LABELS[kind] ?? kind.replaceAll('_', ' ')
}

function hasContentCredentials(asset: AssetOut): boolean {
  const manifest = asset.meta.manifest
  if (!manifest || typeof manifest !== 'object' || Array.isArray(manifest)) return false
  return Boolean((manifest as Record<string, unknown>).content_credentials)
}

function syntheticAudioClaim(asset: AssetOut): Record<string, unknown> | null {
  const claim = asset.meta.synthetic_audio
  return claim && typeof claim === 'object' && !Array.isArray(claim)
    ? claim as Record<string, unknown>
    : null
}

function SyntheticAudioEvidence({ asset }: { asset: AssetOut }) {
  const claim = syntheticAudioClaim(asset)
  const detect = useMutation({
    mutationFn: () => api.get<SyntheticAudioDetectionOut>(
      `/assets/${asset.id}/detect-synthetic-audio`,
    ),
    onSuccess: (report) => {
      showToast(
        report.status === 'verified' ? 'ok' : 'err',
        report.status === 'verified'
          ? 'Studio watermark and signed disclosure verified'
          : `Synthetic-audio check: ${report.status.replaceAll('_', ' ')}`,
      )
    },
  })
  if (!claim) return null
  const disclosure = typeof claim.disclosure === 'string'
    ? claim.disclosure
    : 'Synthetic audio disclosure is required.'
  return (
    <div className="mt-1">
      <div
        className="inline-flex items-center rounded-full border border-amber-400/30 bg-amber-400/10 px-2 py-0.5 text-[10px] font-medium text-amber-200"
        title={disclosure}
      >
        Synthetic audio · disclosed
      </div>
      <button
        type="button"
        className="ml-1 text-[10px] text-violet-300 hover:underline disabled:text-zinc-600"
        disabled={detect.isPending}
        onClick={() => detect.mutate()}
      >
        {detect.isPending ? 'Detecting…' : 'Verify watermark'}
      </button>
      {detect.data ? (
        <div className={detect.data.status === 'verified' ? 'mt-1 text-[10px] text-emerald-300' : 'mt-1 text-[10px] text-amber-300'}>
          {detect.data.status.replaceAll('_', ' ')}
          {' · '}
          {Math.round(detect.data.confidence * 100)}% Studio-scheme confidence
        </div>
      ) : null}
      {detect.error ? (
        <div className="mt-1 text-[10px] text-red-300">
          {detect.error instanceof Error ? detect.error.message : String(detect.error)}
        </div>
      ) : null}
    </div>
  )
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function FaceQualityEvidence({ face }: { face: PhotoFaceOut }) {
  const attributes = asRecord(face.observation.meta.attributes)
  const faceQuality = asRecord(attributes?.face_quality ?? attributes?.representative_face_quality)
  const components = asRecord(faceQuality?.components)
  const trackQuality = asRecord(attributes?.track_quality)
  if (!components && !trackQuality) return null
  const percent = (value: unknown) => typeof value === 'number' ? `${Math.round(value * 100)}%` : '—'
  return (
    <details className="mt-2 text-[11px] text-zinc-500">
      <summary className="cursor-pointer text-violet-300">Explain quality</summary>
      {components ? (
        <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1">
          {['size', 'blur', 'pose', 'occlusion', 'lighting', 'visibility'].map((name) => (
            <div className="flex justify-between gap-2" key={name}>
              <span className="capitalize">{name}</span>
              <span className="text-zinc-300">{percent(components[name])}</span>
            </div>
          ))}
        </div>
      ) : null}
      {trackQuality ? (
        <div className="mt-2 border-t border-edge pt-2">
          <div>Track coverage {percent(trackQuality.coverage_ratio)}</div>
          <div>Mean / minimum quality {percent(trackQuality.mean_quality)} / {percent(trackQuality.minimum_quality)}</div>
          <div>{String(trackQuality.sample_count ?? 0)} sampled detections · max gap {String(trackQuality.maximum_sample_gap_ms ?? 0)} ms</div>
        </div>
      ) : null}
      <p className="mt-2 leading-relaxed text-zinc-600">
        Advisory capture-quality evidence only; not a liveness, spoof, identity, or demographic decision.
      </p>
    </details>
  )
}

function VerifyCredentialButton({ asset }: { asset: AssetOut }) {
  const verify = useMutation({
    mutationFn: () => api.post<{
      active_manifest: string
      validated: boolean
      trust_anchors_configured: boolean
    }>(`/assets/${asset.id}/verify-content-credentials`, {}),
    onSuccess: (report) => {
      showToast(
        'ok',
        report.trust_anchors_configured
          ? 'Content Credential is valid and trusted'
          : 'Content Credential signature is valid; no trust anchors are configured',
      )
    },
  })
  return (
    <>
      <button
        type="button"
        className="btn"
        disabled={verify.isPending}
        onClick={() => verify.mutate()}
      >
        {verify.isPending ? 'Verifying…' : 'Verify C2PA'}
      </button>
      {verify.error ? <div className="mt-1 text-[10px] text-red-300">{verify.error instanceof Error ? verify.error.message : String(verify.error)}</div> : null}
    </>
  )
}

function PhotoFacesPanel({ media }: { media: MediaDetailOut }) {
  const queryClient = useQueryClient()
  const isVideo = media.kind === 'video' || media.kind === 'compound'
  const [selectedFaces, setSelectedFaces] = useState<Set<string>>(new Set())
  const [redactionMode, setRedactionMode] = useState<'blur' | 'pixelate' | 'black' | 'crop' | 'remove'>('blur')
  const [annotationMode, setAnnotationMode] = useState(false)
  const [drawStart, setDrawStart] = useState<{ x: number; y: number } | null>(null)
  const [draftRegion, setDraftRegion] = useState<NormalizedMediaRegion | null>(null)
  const [annotationTitle, setAnnotationTitle] = useState('')
  const [annotationDescription, setAnnotationDescription] = useState('')
  const [annotationAssignee, setAnnotationAssignee] = useState('')
  const [similarObservationId, setSimilarObservationId] = useState<string | null>(null)
  const [correctionFor, setCorrectionFor] = useState<string | null>(null)
  const [correctionStartSeconds, setCorrectionStartSeconds] = useState('0')
  const [correctionEndSeconds, setCorrectionEndSeconds] = useState('0')
  const [correctedIdentityId, setCorrectedIdentityId] = useState('__anonymous__')
  const [correctionReason, setCorrectionReason] = useState('')
  const [associationReasons, setAssociationReasons] = useState<Record<string, string>>({})
  useEffect(() => {
    if (isVideo && (redactionMode === 'crop' || redactionMode === 'remove')) {
      setRedactionMode('blur')
    }
  }, [isVideo, redactionMode])
  const faces = useQuery({
    queryKey: ['photo-faces', media.id],
    queryFn: () => api.get<PhotoFaceOut[]>(`/media/${media.id}/faces`),
    refetchInterval: 5000,
  })
  const namingPolicy = useQuery({
    queryKey: ['face-naming-policy', media.project_id],
    queryFn: () => api.get<FaceNamingPolicyOut | null>(
      `/projects/${media.project_id}/face-naming-policy`,
    ),
  })
  const similar = useQuery({
    queryKey: ['photo-similar', media.id],
    queryFn: () => api.get<PhotoSimilarOut[]>(`/media/${media.id}/photo-similar`),
    enabled: !isVideo,
  })
  const annotations = useQuery({
    queryKey: ['media-annotations', media.id],
    queryFn: () => api.get<ReviewThreadOut[]>(`/reviews?media_file_id=${media.id}&limit=500`),
    enabled: !isVideo,
  })
  const visualSimilarity = useQuery({
    queryKey: ['visual-similarity', similarObservationId],
    queryFn: () => api.get<IdentityObservationSimilarityOut[]>(
      `/identity-observations/${similarObservationId}/similar?limit=50&max_distance=0.7`,
    ),
    enabled: !!similarObservationId,
  })
  const identityOptions = useQuery({
    queryKey: ['identities', 'video-track-correction'],
    queryFn: () => api.get<IdentityPage>('/identities?status=active&limit=500'),
    enabled: isVideo,
  })
  const identityCorrections = useQuery({
    queryKey: ['video-identity-corrections', media.id],
    queryFn: () => api.get<VideoIdentityCorrectionOut[]>(
      `/media/${media.id}/identity-corrections`,
    ),
    enabled: isVideo,
  })
  const identityAssociations = useQuery({
    queryKey: ['cross-modal-identity-associations', media.id],
    queryFn: () => api.get<CrossModalAssociationOut[]>(
      `/media/${media.id}/identity-associations`,
    ),
    enabled: isVideo,
  })
  const analyze = useMutation({
    mutationFn: () => api.post<JobOut>(`/media/${media.id}/process`, {
      preset: isVideo ? 'analyze_video_faces' : 'analyze_faces',
      params: {},
    }),
    onSuccess: () => {
      showToast('info', 'Face analysis queued')
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
  })
  const redact = useMutation({
    mutationFn: () => api.post<JobOut>(`/media/${media.id}/${isVideo ? 'video-redact' : 'redact'}`, {
      observation_ids: Array.from(selectedFaces),
      mode: redactionMode,
      reason: 'Reviewer-selected privacy redaction',
    }),
    onSuccess: () => {
      showToast('info', `${isVideo ? 'Video' : 'Photo'} privacy output queued`)
      setSelectedFaces(new Set())
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['media', media.id] })
    },
  })
  const correctRange = useMutation({
    mutationFn: () => api.post<VideoIdentityCorrectionResult>(
      `/identity-observations/${correctionFor}/correct-range`,
      {
        start_ms: Math.round(Number(correctionStartSeconds) * 1000),
        end_ms: Math.round(Number(correctionEndSeconds) * 1000),
        corrected_identity_id:
          correctedIdentityId === '__anonymous__' ? null : correctedIdentityId,
        reason: correctionReason.trim(),
      },
    ),
    onSuccess: () => {
      setCorrectionFor(null)
      setCorrectionReason('')
      showToast('ok', 'Video identity range corrected')
      void queryClient.invalidateQueries({ queryKey: ['photo-faces', media.id] })
      void queryClient.invalidateQueries({
        queryKey: ['video-identity-corrections', media.id],
      })
      void queryClient.invalidateQueries({ queryKey: ['identities'] })
    },
  })
  const revertCorrection = useMutation({
    mutationFn: (correctionId: string) => api.post<VideoIdentityCorrectionResult>(
      `/video-identity-corrections/${correctionId}/revert`,
      { reason: 'Reviewer reverted the range correction from the media workspace' },
    ),
    onSuccess: () => {
      showToast('ok', 'Video identity range correction reverted')
      void queryClient.invalidateQueries({ queryKey: ['photo-faces', media.id] })
      void queryClient.invalidateQueries({
        queryKey: ['video-identity-corrections', media.id],
      })
      void queryClient.invalidateQueries({ queryKey: ['identities'] })
    },
  })
  const analyzeAssociations = useMutation({
    mutationFn: () => api.post<CrossModalAssociationOut[]>(
      `/media/${media.id}/identity-associations/analyze`,
      {},
    ),
    onSuccess: (associations) => {
      showToast(
        'ok',
        associations.length
          ? `${associations.length} face/speaker candidate${associations.length === 1 ? '' : 's'} ready for review`
          : 'No face/speaker candidates met both evidence thresholds',
      )
      void queryClient.invalidateQueries({
        queryKey: ['cross-modal-identity-associations', media.id],
      })
    },
  })
  const reviewAssociation = useMutation({
    mutationFn: ({
      associationId,
      decision,
      reason,
    }: {
      associationId: string
      decision: 'confirmed' | 'rejected'
      reason: string
    }) => api.post<CrossModalAssociationOut>(
      `/identity-associations/${associationId}/review`,
      { decision, reason },
    ),
    onSuccess: (association) => {
      setAssociationReasons((current) => {
        const next = { ...current }
        delete next[association.id]
        return next
      })
      showToast('ok', `Face/speaker association ${association.status}`)
      void queryClient.invalidateQueries({
        queryKey: ['cross-modal-identity-associations', media.id],
      })
      void queryClient.invalidateQueries({ queryKey: ['photo-faces', media.id] })
      void queryClient.invalidateQueries({ queryKey: ['identities'] })
    },
  })
  const createAnnotation = useMutation({
    mutationFn: () => api.post<ReviewThreadOut>('/reviews', {
      project_id: media.project_id,
      media_file_id: media.id,
      subject_type: 'photo_annotation',
      title: annotationTitle.trim(),
      description: annotationDescription.trim(),
      state: 'needs_review',
      assigned_to: annotationAssignee.trim() || null,
      region: draftRegion ? { ...draftRegion, label: annotationTitle.trim() } : null,
    }),
    onSuccess: () => {
      setDraftRegion(null)
      setAnnotationMode(false)
      setAnnotationTitle('')
      setAnnotationDescription('')
      setAnnotationAssignee('')
      showToast('ok', 'Photo annotation created')
      void queryClient.invalidateQueries({ queryKey: ['media-annotations', media.id] })
      void queryClient.invalidateQueries({ queryKey: ['reviews'] })
    },
  })
  const preview = isVideo
    ? media.assets.find((asset) => asset.kind === 'video_proxy')
      ?? media.assets.find((asset) => asset.kind === 'source')
    : media.assets.find((asset) => asset.kind === 'photo_preview')
      ?? media.assets.find((asset) => asset.kind === 'source')
  const rows = faces.data ?? []
  const latestRedaction = media.assets
    .filter((asset) => asset.kind === (isVideo ? 'video_redaction' : 'photo_redaction'))
    .sort((left, right) => right.created_at.localeCompare(left.created_at))[0]
  const toggleFace = (observationId: string) => {
    setSelectedFaces((current) => {
      const next = new Set(current)
      if (next.has(observationId)) next.delete(observationId)
      else next.add(observationId)
      return next
    })
  }

  return (
    <div role="tabpanel" id="media-panel-faces" aria-labelledby="media-tab-faces">
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-zinc-100">{isVideo ? 'Video identity review' : 'Photo identity review'}</h2>
          <p className="mt-1 max-w-3xl text-sm text-zinc-500">
            {isVideo ? 'Tracking consolidates sampled detections into anonymous appearances.' : 'Detection creates anonymous face observations.'}{' '}
            {namingPolicy.data?.enabled
              ? 'Evaluated matches above the configured confidence threshold are applied automatically.'
              : 'Automatic naming is off; detections remain anonymous until a reviewer assigns them.'}
          </p>
        </div>
        <div className="flex gap-2">
          {isVideo ? (
            <>
              <a
                className="btn"
                href={`${API_BASE}/media/${media.id}/face-tracks/export?format=json`}
                download
              >
                Export tracks JSON
              </a>
              <a
                className="btn"
                href={`${API_BASE}/media/${media.id}/face-tracks/export?format=csv`}
                download
              >
                Export CSV
              </a>
            </>
          ) : null}
          {!isVideo ? <Link className="btn" to={`/projects/${media.project_id}/replacements?media=${media.id}`}>Face replacement · Coming soon</Link> : null}
          {!isVideo ? (
            <button
              className={`btn ${annotationMode ? 'btn-accent' : ''}`}
              type="button"
              onClick={() => {
                setAnnotationMode((value) => !value)
                setDraftRegion(null)
                setDrawStart(null)
              }}
            >
              {annotationMode ? 'Cancel drawing' : 'Draw annotation'}
            </button>
          ) : null}
          <button className="btn" type="button" onClick={() => void faces.refetch()}>Refresh</button>
          <button className="btn btn-accent" type="button" disabled={analyze.isPending} onClick={() => analyze.mutate()}>
            {analyze.isPending ? 'Queuing…' : rows.length ? 'Analyze again' : 'Analyze faces'}
          </button>
        </div>
      </div>
      {analyze.isError ? <div className="mb-4"><ErrorNote error={analyze.error} /></div> : null}
      {faces.isError ? <ErrorNote error={faces.error} /> : null}
      {faces.isLoading ? <Loading /> : null}
      {preview ? (
        <section className="card mb-5 overflow-hidden p-3">
          <div className="relative mx-auto w-fit max-w-full">
            {isVideo ? (
              <video
                className="max-h-[68vh] max-w-full rounded bg-black object-contain"
                src={`${API_BASE}/assets/${preview.id}/download?inline=true`}
                controls
                preload="metadata"
              />
            ) : (
              <img
                className="max-h-[68vh] max-w-full rounded object-contain"
                src={`${API_BASE}/assets/${preview.id}/download?inline=true`}
                alt={media.display_name}
              />
            )}
            {!isVideo ? rows.map((face, index) => {
              const normalized = face.observation.region.normalized as Record<string, number> | undefined
              if (!normalized) return null
              return (
                <div
                  key={face.observation.id}
                  className={`absolute border-2 ${face.assigned_identity_id ? 'border-emerald-300' : face.suggestions.some((row) => row.status === 'pending') ? 'border-amber-300' : 'border-violet-300'}`}
                  style={{
                    left: `${normalized.x * 100}%`,
                    top: `${normalized.y * 100}%`,
                    width: `${normalized.width * 100}%`,
                    height: `${normalized.height * 100}%`,
                  }}
                  title={face.assigned_display_name ?? `Face ${index + 1}`}
                >
                  <span className="absolute -top-6 left-0 rounded bg-black/80 px-1.5 py-0.5 text-[10px] whitespace-nowrap text-white">
                    {face.assigned_display_name ?? `Face ${index + 1}`}
                  </span>
                </div>
              )
            }) : null}
            {!isVideo ? (annotations.data ?? []).map((annotation) => {
              const region = annotation.region
              if (!region) return null
              return (
                <div
                  className="pointer-events-none absolute border-2 border-cyan-300 bg-cyan-300/5"
                  key={annotation.id}
                  style={{
                    left: `${region.x * 100}%`,
                    top: `${region.y * 100}%`,
                    width: `${region.width * 100}%`,
                    height: `${region.height * 100}%`,
                  }}
                >
                  <span className="absolute -bottom-6 left-0 max-w-48 truncate rounded bg-cyan-950/90 px-1.5 py-0.5 text-[10px] whitespace-nowrap text-cyan-100">
                    {annotation.title}
                  </span>
                </div>
              )
            }) : null}
            {!isVideo && draftRegion ? (
              <div
                className="pointer-events-none absolute border-2 border-violet-200 bg-violet-300/10"
                style={{
                  left: `${draftRegion.x * 100}%`,
                  top: `${draftRegion.y * 100}%`,
                  width: `${draftRegion.width * 100}%`,
                  height: `${draftRegion.height * 100}%`,
                }}
              />
            ) : null}
            {!isVideo && annotationMode ? (
              <div
                className="absolute inset-0 cursor-crosshair touch-none"
                role="application"
                aria-label="Draw a rectangular photo annotation"
                onPointerDown={(event) => {
                  const bounds = event.currentTarget.getBoundingClientRect()
                  const point = {
                    x: Math.max(0, Math.min(0.999, (event.clientX - bounds.left) / bounds.width)),
                    y: Math.max(0, Math.min(0.999, (event.clientY - bounds.top) / bounds.height)),
                  }
                  event.currentTarget.setPointerCapture(event.pointerId)
                  setDrawStart(point)
                  setDraftRegion({ shape: 'rectangle', ...point, width: 0.001, height: 0.001, label: null })
                }}
                onPointerMove={(event) => {
                  if (!drawStart) return
                  const bounds = event.currentTarget.getBoundingClientRect()
                  const x = Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width))
                  const y = Math.max(0, Math.min(1, (event.clientY - bounds.top) / bounds.height))
                  setDraftRegion({
                    shape: 'rectangle',
                    x: Math.min(drawStart.x, x),
                    y: Math.min(drawStart.y, y),
                    width: Math.max(0.001, Math.abs(x - drawStart.x)),
                    height: Math.max(0.001, Math.abs(y - drawStart.y)),
                    label: null,
                  })
                }}
                onPointerUp={() => setDrawStart(null)}
              />
            ) : null}
          </div>
        </section>
      ) : null}
      {!isVideo && draftRegion ? (
        <form
          className="card mb-5 grid gap-3 p-4 md:grid-cols-2"
          onSubmit={(event) => {
            event.preventDefault()
            createAnnotation.mutate()
          }}
        >
          <label className="label">Annotation title
            <input className="input mt-1" required value={annotationTitle} onChange={(event) => setAnnotationTitle(event.target.value)} />
          </label>
          <label className="label">Assign reviewer
            <input className="input mt-1" type="email" value={annotationAssignee} onChange={(event) => setAnnotationAssignee(event.target.value)} />
          </label>
          <label className="label md:col-span-2">Note
            <textarea className="input mt-1 min-h-20" value={annotationDescription} onChange={(event) => setAnnotationDescription(event.target.value)} />
          </label>
          <div className="text-xs text-zinc-500">
            Region {Math.round(draftRegion.x * 100)}%, {Math.round(draftRegion.y * 100)}% · {Math.round(draftRegion.width * 100)}% × {Math.round(draftRegion.height * 100)}%
          </div>
          <div className="flex justify-end gap-2">
            <button className="btn" type="button" onClick={() => setDraftRegion(null)}>Clear</button>
            <button className="btn btn-accent" disabled={!annotationTitle.trim() || createAnnotation.isPending} type="submit">Create review annotation</button>
          </div>
          {createAnnotation.error ? <div className="md:col-span-2"><ErrorNote error={createAnnotation.error} /></div> : null}
        </form>
      ) : null}
      {!isVideo && (annotations.data?.length ?? 0) > 0 ? (
        <section className="mb-6">
          <SectionTitle right={<Link className="btn" to={`/projects/${media.project_id}/reviews`}>Open review workspace</Link>}>Photo annotations</SectionTitle>
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
            {(annotations.data ?? []).map((annotation) => (
              <article className="card p-3" key={annotation.id}>
                <div className="flex items-center justify-between gap-2">
                  <div className="truncate text-sm font-medium text-zinc-200">{annotation.title}</div>
                  <span className="text-[10px] uppercase text-cyan-300">{annotation.state.replaceAll('_', ' ')}</span>
                </div>
                <p className="mt-1 line-clamp-2 text-xs text-zinc-500">{annotation.description || 'No note.'}</p>
                <div className="mt-2 text-[11px] text-zinc-600">
                  {annotation.assigned_to ? `Assigned to ${annotation.assigned_to}` : 'Unassigned'} · {annotation.comment_count} comment{annotation.comment_count === 1 ? '' : 's'}
                </div>
              </article>
            ))}
          </div>
        </section>
      ) : null}
      <section className="mb-6">
        <SectionTitle>Detected faces</SectionTitle>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {rows.map((face, index) => {
            const suggestion = face.suggestions[0]
            const evidence = suggestion?.evidence as { candidate_display_name?: string } | undefined
            return (
              <article className={`card flex gap-3 p-3 ${selectedFaces.has(face.observation.id) ? 'border-violet-400/60 bg-violet-400/5' : ''}`} key={face.observation.id}>
                <input
                  aria-label={`Select face ${index + 1} for redaction`}
                  checked={selectedFaces.has(face.observation.id)}
                  className="mt-1 h-4 w-4 accent-violet-400"
                  type="checkbox"
                  onChange={() => toggleFace(face.observation.id)}
                />
                {face.crop_asset_id ? (
                  <img
                    className="h-24 w-24 shrink-0 rounded object-cover"
                    src={`${API_BASE}/assets/${face.crop_asset_id}/download?inline=true`}
                    alt={`Detected face ${index + 1}`}
                  />
                ) : null}
                <div className="min-w-0 flex-1">
                  <div className="font-medium text-zinc-200">{face.assigned_display_name ?? `Unassigned face ${index + 1}`}</div>
                  <div className="mt-1 text-xs text-zinc-500">
                    Quality {face.observation.quality_score == null ? '—' : `${Math.round(face.observation.quality_score * 100)}%`}
                  </div>
                  <FaceQualityEvidence face={face} />
                  {isVideo && face.observation.start_ms != null && face.observation.end_ms != null ? (
                    <div className="mt-1 text-[11px] text-zinc-500">
                      {msToClock(face.observation.start_ms)}–{msToClock(face.observation.end_ms)}
                    </div>
                  ) : null}
                  {face.cluster ? (
                    <div className="mt-1 flex items-center gap-1.5 text-[11px] text-violet-300">
                      <span>
                        Unknown group {shortId(face.cluster.id)} · {face.cluster.member_count} appearance{face.cluster.member_count === 1 ? '' : 's'}
                      </span>
                      <HelpTip label="How unknown groups work">
                        Faces that look alike are grouped automatically. Assigning a name to one suggests it for the whole group.
                      </HelpTip>
                    </div>
                  ) : null}
                  {suggestion ? (
                    <div className="mt-2">
                      <span className={`rounded border px-1.5 py-0.5 text-[10px] uppercase ${suggestion.status === 'applied' ? 'border-emerald-400/30 bg-emerald-400/10 text-emerald-300' : suggestion.status === 'pending' ? 'border-amber-400/30 bg-amber-400/10 text-amber-300' : 'border-edge bg-panel2 text-zinc-500'}`}>{suggestion.status}</span>
                      <div className="mt-1 truncate text-xs text-zinc-400">Proposed: {evidence?.candidate_display_name ?? suggestion.candidate_identity_id}</div>
                      <div className="text-[11px] text-zinc-600">{Math.round(suggestion.confidence * 100)}% calibrated confidence · {suggestion.model_id}@{suggestion.model_version ?? 'unknown'}</div>
                    </div>
                  ) : <div className="mt-2 text-xs text-zinc-600">No eligible identity suggestion.</div>}
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button className="text-[11px] text-violet-300 hover:underline" type="button" onClick={() => setSimilarObservationId(face.observation.id)}>
                      Find visually similar
                    </button>
                    {face.assigned_identity_id ? (
                      <Link className="text-[11px] text-emerald-300 hover:underline" to={`/identities?identity=${face.assigned_identity_id}`}>
                        Find this identity
                      </Link>
                    ) : null}
                    {isVideo ? (
                      <button
                        className="text-[11px] text-amber-300 hover:underline"
                        type="button"
                        onClick={() => {
                          setCorrectionFor(face.observation.id)
                          setCorrectionStartSeconds(
                            ((face.observation.start_ms ?? 0) / 1000).toFixed(3),
                          )
                          setCorrectionEndSeconds(
                            ((face.observation.end_ms ?? 0) / 1000).toFixed(3),
                          )
                          setCorrectedIdentityId(
                            identityOptions.data?.items.find(
                              (identity) => identity.id !== face.assigned_identity_id,
                            )?.id ?? '__anonymous__',
                          )
                          setCorrectionReason('')
                        }}
                      >
                        Correct time range
                      </button>
                    ) : null}
                  </div>
                  {isVideo && correctionFor === face.observation.id ? (
                    <div className="mt-3 space-y-2 rounded border border-amber-400/25 bg-amber-400/5 p-2">
                      <p className="text-[10px] text-zinc-500">
                        Splits the immutable track into before/selected/after evidence.
                        The selected range is reassigned or made anonymous; later
                        corrections must be reverted first.
                      </p>
                      <div className="grid grid-cols-2 gap-2">
                        <label className="text-[10px] text-zinc-500">
                          Start seconds
                          <input
                            className="input mt-1 w-full"
                            type="number"
                            min={(face.observation.start_ms ?? 0) / 1000}
                            max={(face.observation.end_ms ?? 0) / 1000}
                            step="0.001"
                            value={correctionStartSeconds}
                            onChange={(event) => setCorrectionStartSeconds(event.target.value)}
                          />
                        </label>
                        <label className="text-[10px] text-zinc-500">
                          End seconds
                          <input
                            className="input mt-1 w-full"
                            type="number"
                            min={(face.observation.start_ms ?? 0) / 1000}
                            max={(face.observation.end_ms ?? 0) / 1000}
                            step="0.001"
                            value={correctionEndSeconds}
                            onChange={(event) => setCorrectionEndSeconds(event.target.value)}
                          />
                        </label>
                      </div>
                      <label className="block text-[10px] text-zinc-500">
                        Corrected identity
                        <select
                          className="input mt-1 w-full"
                          value={correctedIdentityId}
                          onChange={(event) => setCorrectedIdentityId(event.target.value)}
                        >
                          <option value="__anonymous__">No identity / anonymous</option>
                          {(identityOptions.data?.items ?? []).map((identity) => (
                            <option value={identity.id} key={identity.id}>
                              {identity.display_name}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="block text-[10px] text-zinc-500">
                        Reviewer reason
                        <textarea
                          className="input mt-1 min-h-16 w-full"
                          maxLength={2000}
                          value={correctionReason}
                          onChange={(event) => setCorrectionReason(event.target.value)}
                        />
                      </label>
                      {correctionReason.trim().length < 3 ? (
                        <p className="text-[10px] text-zinc-600">
                          Add a short reason (at least 3 characters) to enable this action.
                        </p>
                      ) : null}
                      <div className="flex justify-end gap-2">
                        <button
                          className="btn"
                          type="button"
                          onClick={() => setCorrectionFor(null)}
                        >
                          Cancel
                        </button>
                        <button
                          className="btn btn-accent"
                          type="button"
                          disabled={
                            correctRange.isPending
                            || correctionReason.trim().length < 3
                            || !Number.isFinite(Number(correctionStartSeconds))
                            || !Number.isFinite(Number(correctionEndSeconds))
                            || Number(correctionEndSeconds) <= Number(correctionStartSeconds)
                            || (
                              correctedIdentityId === '__anonymous__'
                              && face.assigned_identity_id == null
                            )
                            || correctedIdentityId === face.assigned_identity_id
                          }
                          onClick={() => correctRange.mutate()}
                        >
                          {correctRange.isPending ? 'Applying…' : 'Apply correction'}
                        </button>
                      </div>
                      {correctRange.error ? <ErrorNote error={correctRange.error} /> : null}
                    </div>
                  ) : null}
                </div>
              </article>
            )
          })}
        </div>
        {!rows.length && !faces.isLoading ? <Empty>No face observations yet. Configure project face matching, then run analysis.</Empty> : null}
      </section>
      {isVideo ? (
        <div className="mb-6">
          <AdvancedSection id="media.faces.association" label="Face ↔ speaker association">
            <SectionTitle
              right={(
                <button
                  className="btn"
                  type="button"
                  disabled={analyzeAssociations.isPending || !rows.length}
                  onClick={() => analyzeAssociations.mutate()}
                >
                  {analyzeAssociations.isPending ? 'Analyzing…' : 'Analyze visible speakers'}
                </button>
              )}
            >
              Visible face ↔ diarized speaker review
            </SectionTitle>
            <p className="mb-3 max-w-4xl text-xs leading-relaxed text-zinc-500">
              Suggestions require exact speech overlap plus sampled mouth-motion evidence.
              The score is advisory: Studio never assigns a name until a reviewer confirms
              the link, and conflicting known identities must be corrected first.
            </p>
            {analyzeAssociations.error ? <div className="mb-3"><ErrorNote error={analyzeAssociations.error} /></div> : null}
            {identityAssociations.error ? <ErrorNote error={identityAssociations.error} /> : null}
            {identityAssociations.isLoading ? <Loading /> : null}
            <div className="grid gap-3 lg:grid-cols-2">
              {(identityAssociations.data ?? []).map((association) => {
                const reason = associationReasons[association.id] ?? ''
                return (
                  <article className="card p-4" key={association.id}>
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="text-sm font-semibold text-zinc-200">
                          {association.face_identity_name ?? 'Unassigned visible face'}
                          {' ↔ '}
                          {association.speaker_identity_name ?? association.speaker_label}
                        </div>
                        <div className="mt-1 text-[11px] text-zinc-500">
                          Face {msToClock(association.face_start_ms)}–{msToClock(association.face_end_ms)}
                          {' · '}speech overlap {msToClock(association.temporal_overlap_ms)}
                        </div>
                      </div>
                      <span className={`rounded border px-2 py-1 text-[10px] uppercase ${
                        association.status === 'confirmed'
                          ? 'border-emerald-400/30 bg-emerald-400/10 text-emerald-300'
                          : association.status === 'rejected'
                            ? 'border-rose-400/30 bg-rose-400/10 text-rose-300'
                            : 'border-amber-400/30 bg-amber-400/10 text-amber-300'
                      }`}>
                        {association.status}
                      </span>
                    </div>
                    <div className="mt-3 grid grid-cols-3 gap-2 text-center text-[11px]">
                      <div className="rounded bg-panel2 p-2">
                        <div className="font-semibold text-zinc-200">{Math.round(association.confidence * 100)}%</div>
                        <div className="text-zinc-600">combined</div>
                      </div>
                      <div className="rounded bg-panel2 p-2">
                        <div className="font-semibold text-zinc-200">{Math.round(association.temporal_coverage * 100)}%</div>
                        <div className="text-zinc-600">time coverage</div>
                      </div>
                      <div className="rounded bg-panel2 p-2">
                        <div className="font-semibold text-zinc-200">{Math.round(association.active_speaker_score * 100)}%</div>
                        <div className="text-zinc-600">mouth motion</div>
                      </div>
                    </div>
                    {association.status === 'pending' ? (
                      <div className="mt-3">
                        <label className="block text-[10px] text-zinc-500">
                          Reviewer evidence and reason
                          <textarea
                            className="input mt-1 min-h-16 w-full"
                            maxLength={2000}
                            value={reason}
                            onChange={(event) => setAssociationReasons((current) => ({
                              ...current,
                              [association.id]: event.target.value,
                            }))}
                          />
                        </label>
                        {reason.trim().length < 3 ? (
                          <p className="mt-1 text-[10px] text-zinc-600">
                            Add a short reason (at least 3 characters) to enable this action.
                          </p>
                        ) : null}
                        <div className="mt-2 flex justify-end gap-2">
                          <button
                            className="btn btn-danger"
                            type="button"
                            disabled={reviewAssociation.isPending || reason.trim().length < 3}
                            onClick={() => reviewAssociation.mutate({
                              associationId: association.id,
                              decision: 'rejected',
                              reason: reason.trim(),
                            })}
                          >
                            Reject
                          </button>
                          <button
                            className="btn btn-accent"
                            type="button"
                            disabled={reviewAssociation.isPending || reason.trim().length < 3}
                            onClick={() => reviewAssociation.mutate({
                              associationId: association.id,
                              decision: 'confirmed',
                              reason: reason.trim(),
                            })}
                          >
                            Confirm association
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="mt-3 text-[11px] text-zinc-500">
                        Reviewed by {association.reviewed_by} · {association.review_reason}
                      </div>
                    )}
                  </article>
                )
              })}
            </div>
            {!identityAssociations.isLoading && !(identityAssociations.data ?? []).length ? (
              <Empty>
                Run face tracking and diarization, then analyze visible speakers. Older face
                tracks without mouth-motion samples must be analyzed again first.
              </Empty>
            ) : null}
            {reviewAssociation.error ? <div className="mt-3"><ErrorNote error={reviewAssociation.error} /></div> : null}
          </AdvancedSection>
        </div>
      ) : null}
      {isVideo && (identityCorrections.data?.length ?? 0) > 0 ? (
        <div className="mb-6">
          <AdvancedSection id="media.faces.history" label="Correction history">
            <SectionTitle>Video identity correction history</SectionTitle>
            <div className="space-y-2">
              {(identityCorrections.data ?? []).map((correction) => {
                const correctedName = correction.corrected_identity_id
                  ? identityOptions.data?.items.find(
                      (identity) => identity.id === correction.corrected_identity_id,
                    )?.display_name ?? shortId(correction.corrected_identity_id)
                  : 'Anonymous'
                return (
                  <div
                    className="card flex flex-wrap items-center gap-2 p-3 text-xs"
                    key={correction.id}
                  >
                    <span className="font-medium text-zinc-200">{correctedName}</span>
                    <span className="text-zinc-500">
                      {msToClock(correction.start_ms)}–{msToClock(correction.end_ms)}
                    </span>
                    <span className={correction.status === 'applied' ? 'text-amber-300' : 'text-zinc-600'}>
                      {correction.status}
                    </span>
                    <span className="text-zinc-600">{correction.reason}</span>
                    {correction.status === 'applied' ? (
                      <button
                        className="btn ml-auto"
                        type="button"
                        disabled={revertCorrection.isPending}
                        onClick={() => revertCorrection.mutate(correction.id)}
                      >
                        Revert
                      </button>
                    ) : null}
                  </div>
                )
              })}
            </div>
            {revertCorrection.error ? <div className="mt-2"><ErrorNote error={revertCorrection.error} /></div> : null}
          </AdvancedSection>
        </div>
      ) : null}
      {similarObservationId ? (
        <section className="mb-6">
          <SectionTitle right={<button className="btn" type="button" onClick={() => setSimilarObservationId(null)}>Close</button>}>Visually similar project appearances</SectionTitle>
          <p className="mb-3 text-xs text-zinc-500">
            Current observations from the same project and exact evaluated
            embedding release. Names appear only for disclosed canonical assignments;
            pending naming proposals and embedding vectors are never returned.
          </p>
          {visualSimilarity.isLoading ? <Loading /> : null}
          {visualSimilarity.error ? <ErrorNote error={visualSimilarity.error} /> : null}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {(visualSimilarity.data ?? []).map((match) => (
              <article className="card overflow-hidden" key={match.observation.id}>
                {match.observation.asset_id ? (
                  <img className="aspect-square w-full bg-black object-contain" src={`${API_BASE}/assets/${match.observation.asset_id}/download?inline=true`} alt="" />
                ) : <div className="flex aspect-square items-center justify-center bg-ink text-xs text-zinc-600">No crop</div>}
                <div className="p-3">
                  <div className="truncate text-sm font-medium text-zinc-200">{match.assigned_display_name ?? 'Anonymous appearance'}</div>
                  <div className="mt-1 text-[11px] text-zinc-500">
                    {Math.round(match.confidence * 100)}% similarity · {match.model_id}@{match.model_version ?? 'unknown'}
                  </div>
                  <div className="mt-1 text-[10px] text-zinc-600">
                    evaluated {match.evaluation_run_id.slice(0, 8)} · {match.media_name}
                  </div>
                  {match.assigned_identity_id ? (
                    <Link className="mt-2 inline-block text-[11px] text-violet-300 hover:underline" to={`/identities?identity=${match.assigned_identity_id}`}>Open all identity appearances</Link>
                  ) : null}
                  {match.observation.media_file_id ? (
                    <Link className="mt-2 block text-[11px] text-violet-300 hover:underline" to={`/media/${match.observation.media_file_id}`}>Open source media</Link>
                  ) : null}
                </div>
              </article>
            ))}
          </div>
          {!visualSimilarity.isLoading && !(visualSimilarity.data ?? []).length ? <Empty>No compatible visual neighbors inside this project.</Empty> : null}
        </section>
      ) : null}
      <div className="mb-6">
        <AdvancedSection
          id="media.faces.privacy"
          label="Blur, pixelate or redact faces"
          summary={selectedFaces.size ? <AdvancedSummaryChip>{selectedFaces.size} selected</AdvancedSummaryChip> : null}
        >
          <SectionTitle>Privacy-safe photo output</SectionTitle>
          <div className="card p-4">
            <p className="max-w-3xl text-sm text-zinc-500">
              Select detected {isVideo ? 'face tracks' : 'faces'} above. The output carries a signed provenance manifest.
            </p>
            <div className="mt-4 flex flex-wrap items-end gap-3">
              <label className="block">
                <span className="mb-1 block text-xs font-medium text-zinc-400">Treatment</span>
                <select
                  className="input min-w-36"
                  value={redactionMode}
                  onChange={(event) => setRedactionMode(event.target.value as typeof redactionMode)}
                >
                  <option value="blur">Blur</option>
                  <option value="pixelate">Pixelate</option>
                  <option value="black">Black box</option>
                  {!isVideo ? <option value="crop">Crop to selection + context</option> : null}
                  {!isVideo ? <option value="remove">Remove with privacy-safe fill</option> : null}
                </select>
              </label>
              <button
                className="btn btn-accent"
                type="button"
                disabled={!selectedFaces.size || redact.isPending}
                onClick={() => redact.mutate()}
              >
                {redact.isPending ? 'Queuing…' : `Render ${selectedFaces.size || ''} selected`}
              </button>
              {latestRedaction ? (
                <a
                  className="btn"
                  href={`${API_BASE}/assets/${latestRedaction.id}/download`}
                  download
                >
                  Download latest output
                </a>
              ) : null}
            </div>
            {redact.isError ? <div className="mt-3"><ErrorNote error={redact.error} /></div> : null}
          </div>
        </AdvancedSection>
      </div>
      {!isVideo ? (
        <AdvancedSection id="media.faces.duplicates" label="Near-duplicate photos">
          <SectionTitle>Near-duplicates and burst neighbors</SectionTitle>
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
            {(similar.data ?? []).map((match) => (
              <Link className="card p-3 hover:border-violet-400/40" key={match.media.id} to={`/media/${match.media.id}`}>
                <div className="truncate text-sm font-medium text-zinc-300">{match.media.display_name}</div>
                <div className="mt-1 text-xs capitalize text-violet-300">{match.relationship.replaceAll('_', ' ')}</div>
                <div className="mt-1 text-xs text-zinc-600">
                  {match.hash_distance == null ? 'No perceptual hash' : `Perceptual distance ${match.hash_distance}`}
                  {match.captured_delta_ms == null ? '' : ` · captured ${match.captured_delta_ms} ms apart`}
                </div>
              </Link>
            ))}
          </div>
          {!similar.isLoading && !(similar.data ?? []).length ? <Empty>No near-duplicate photos found in this project.</Empty> : null}
        </AdvancedSection>
      ) : null}
    </div>
  )
}

function SpeakerChip({ label, color }: { label: string | null; color: string | null }) {
  if (!label) return <span className="text-zinc-600">–</span>
  const c = color ?? '#71717a'
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium whitespace-nowrap"
      style={{ borderColor: `${c}66`, backgroundColor: `${c}1f`, color: c }}
    >
      <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: c }} />
      {label}
    </span>
  )
}

type StemAuditionKind =
  | 'proxy_wav'
  | 'restored_audio'
  | 'normalized_audio'
  | 'vocal_stem'
  | 'instrumental_stem'

interface AudioEventEntry {
  start_ms: number
  end_ms: number
  category: string
  label: string
  confidence: number | null
  attributes: Record<string, unknown>
}

interface AudioEventAnalysis {
  schema: 'identity-media-studio.audio-events.v1'
  duration_ms: number
  summary: {
    event_count: number
    categories: Record<string, number>
  }
  events: AudioEventEntry[]
}

interface TranscriptSafetyFinding {
  id: string
  segment_id: string
  segment_index: number
  start_char: number
  end_char: number
  start_ms: number
  end_ms: number
  kind: 'pii' | 'profanity' | 'sensitive_topic'
  category: string
  severity: 'low' | 'medium' | 'high' | 'critical'
  confidence: number
  preview: string
  timing_source: 'word_timestamps' | 'segment_bounds'
}

interface TranscriptSafetyAnalysis {
  schema: 'identity-media-studio.transcript-safety.v1'
  media_file_id: string
  revision_id: string
  transcript_fingerprint: string
  provider: { id: string; version: string }
  summary: {
    finding_count: number
    by_kind: Record<string, number>
    by_category: Record<string, number>
  }
  findings: TranscriptSafetyFinding[]
}

const AUDIO_EVENT_COLORS: Record<string, string> = {
  silence: 'text-zinc-400 bg-zinc-400/10 border-zinc-400/20',
  speech: 'text-sky-300 bg-sky-400/10 border-sky-400/20',
  music: 'text-violet-300 bg-violet-400/10 border-violet-400/20',
  applause: 'text-amber-300 bg-amber-400/10 border-amber-400/20',
  laughter: 'text-emerald-300 bg-emerald-400/10 border-emerald-400/20',
}

function AudioEventReview({
  assetId,
  playerRef,
}: {
  assetId: string
  playerRef: RefObject<HTMLAudioElement | null>
}) {
  const analysis = useQuery({
    queryKey: ['audio-events', assetId],
    queryFn: () => api.get<AudioEventAnalysis>(
      `/assets/${assetId}/download?inline=true`,
    ),
    staleTime: Infinity,
  })
  if (analysis.isLoading) return <Loading />
  if (analysis.isError) return <ErrorNote error={analysis.error} />
  const events = analysis.data?.events ?? []
  return (
    <div className="card mt-3 px-4 py-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-xs font-semibold text-zinc-300">Audio events</div>
          <div className="mt-0.5 text-[11px] text-zinc-600">
            Provider windows are review evidence; click any event to audition its start.
          </div>
        </div>
        <span className="text-[11px] text-zinc-500">
          {events.length} event{events.length === 1 ? '' : 's'}
        </span>
      </div>
      {events.length ? (
        <div className="flex max-h-40 flex-wrap gap-1.5 overflow-y-auto">
          {events.map((event, index) => (
            <button
              key={`${event.start_ms}-${event.end_ms}-${event.category}-${index}`}
              type="button"
              className={`rounded border px-2 py-1 text-left text-[11px] transition hover:border-white/30 ${
                AUDIO_EVENT_COLORS[event.category]
                ?? 'border-edge bg-panel2 text-zinc-300'
              }`}
              title={`${msToClock(event.start_ms, true)}–${msToClock(event.end_ms, true)}${event.confidence == null ? '' : ` · ${Math.round(event.confidence * 100)}%`}`}
              onClick={() => {
                const player = playerRef.current
                if (!player) return
                player.currentTime = event.start_ms / 1000
                void player.play()
              }}
            >
              <span className="font-medium">{event.label}</span>
              <span className="ml-1.5 font-mono opacity-70">
                {msToClock(event.start_ms)}
              </span>
            </button>
          ))}
        </div>
      ) : (
        <div className="text-xs text-zinc-500">No events met the configured threshold.</div>
      )}
    </div>
  )
}

const SAFETY_SEVERITY_CLASSES: Record<TranscriptSafetyFinding['severity'], string> = {
  low: 'border-zinc-500/30 bg-zinc-500/10 text-zinc-300',
  medium: 'border-amber-500/30 bg-amber-500/10 text-amber-200',
  high: 'border-orange-500/30 bg-orange-500/10 text-orange-200',
  critical: 'border-red-500/40 bg-red-500/10 text-red-200',
}

function TranscriptSafetyReview({
  mediaId,
  analysisAssetId,
  playerRef,
}: {
  mediaId: string
  analysisAssetId: string
  playerRef: RefObject<HTMLAudioElement | null>
}) {
  const queryClient = useQueryClient()
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [reason, setReason] = useState('')
  const [replacementStyle, setReplacementStyle] = useState<'generic' | 'category'>('category')
  const [allowRemaining, setAllowRemaining] = useState(false)
  const analysis = useQuery({
    queryKey: ['transcript-safety', mediaId, analysisAssetId],
    queryFn: () => api.get<TranscriptSafetyAnalysis>(
      `/media/${mediaId}/transcript-safety`,
    ),
  })
  const findings = analysis.data?.findings ?? []
  useEffect(() => {
    if (analysis.data) {
      setSelected(new Set(analysis.data.findings.map((finding) => finding.id)))
      setAllowRemaining(false)
    }
  }, [analysis.data])
  const redact = useMutation({
    mutationFn: () => api.post<JobOut>(`/media/${mediaId}/transcript-redactions`, {
      analysis_asset_id: analysisAssetId,
      finding_ids: [...selected],
      replacement_style: replacementStyle,
      allow_remaining_findings: allowRemaining,
      human_reviewed: true,
      reason: reason.trim(),
    }),
    onSuccess: () => {
      showToast('ok', 'Transcript redaction queued')
      setReason('')
      void queryClient.invalidateQueries({ queryKey: ['media', mediaId] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
  })
  if (analysis.isLoading) return <Loading />
  if (analysis.isError) return <ErrorNote error={analysis.error} />
  const allSelected = findings.length > 0 && selected.size === findings.length
  const hasRemaining = selected.size < findings.length
  const toggle = (findingId: string) => {
    setSelected((current) => {
      const next = new Set(current)
      if (next.has(findingId)) next.delete(findingId)
      else next.add(findingId)
      return next
    })
  }
  return (
    <div className="card mt-3 px-4 py-3">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="text-xs font-semibold text-zinc-300">Transcript safety review</div>
          <div className="mt-0.5 max-w-2xl text-[11px] leading-relaxed text-zinc-600">
            Structured PII matches are never stored here. Review the masked, time-linked
            flags and explicitly select what belongs in a separate redacted transcript.
          </div>
        </div>
        <button
          type="button"
          className="btn"
          disabled={!findings.length}
          onClick={() => setSelected(allSelected
            ? new Set()
            : new Set(findings.map((finding) => finding.id)))}
        >
          {allSelected ? 'Clear selection' : 'Select all'}
        </button>
      </div>
      {findings.length ? (
        <>
          <div className="max-h-64 space-y-1.5 overflow-y-auto pr-1">
            {findings.map((finding) => (
              <div
                key={finding.id}
                className={`flex items-center gap-3 rounded border px-3 py-2 ${SAFETY_SEVERITY_CLASSES[finding.severity]}`}
              >
                <input
                  type="checkbox"
                  aria-label={`Select ${finding.category.replaceAll('_', ' ')} finding at ${msToClock(finding.start_ms)}`}
                  checked={selected.has(finding.id)}
                  onChange={() => toggle(finding.id)}
                />
                <button
                  type="button"
                  className="min-w-20 text-left font-mono text-[11px] hover:underline"
                  title={`Seek ${msToClock(finding.start_ms, true)}–${msToClock(finding.end_ms, true)}`}
                  onClick={(event) => {
                    event.preventDefault()
                    const player = playerRef.current
                    if (!player) return
                    player.currentTime = finding.start_ms / 1000
                    void player.play()
                  }}
                >
                  {msToClock(finding.start_ms)}
                </button>
                <span className="min-w-0 flex-1 text-xs">
                  <span className="font-medium">{finding.preview}</span>
                  <span className="ml-2 opacity-70">
                    {finding.kind.replaceAll('_', ' ')} · {finding.severity}
                  </span>
                </span>
                <span className="text-[10px] opacity-60">
                  {finding.timing_source === 'word_timestamps' ? 'word timed' : 'segment timed'}
                </span>
              </div>
            ))}
          </div>
          <div className="mt-3 grid gap-3 border-t border-edge pt-3 md:grid-cols-[180px_1fr_auto]">
            <label className="text-[11px] text-zinc-500">
              Replacement
              <select
                className="input mt-1"
                value={replacementStyle}
                onChange={(event) => setReplacementStyle(event.target.value as typeof replacementStyle)}
              >
                <option value="category">Show category</option>
                <option value="generic">Generic redaction</option>
              </select>
            </label>
            <label className="text-[11px] text-zinc-500">
              Human review reason
              <input
                className="input mt-1"
                value={reason}
                maxLength={2000}
                placeholder="Why these findings must be redacted"
                onChange={(event) => setReason(event.target.value)}
              />
              {reason.trim().length < 3 ? (
                <span className="mt-1 block text-[10px] text-zinc-600">
                  Add a short reason (at least 3 characters) to enable this action.
                </span>
              ) : null}
            </label>
            <button
              type="button"
              className="btn btn-accent self-end"
              disabled={!selected.size || reason.trim().length < 3 || (hasRemaining && !allowRemaining) || redact.isPending}
              onClick={() => redact.mutate()}
            >
              {redact.isPending ? 'Queuing…' : `Redact ${selected.size}`}
            </button>
          </div>
          {hasRemaining ? (
            <label className="mt-3 flex items-start gap-2 text-[11px] leading-relaxed text-amber-200">
              <input
                type="checkbox"
                checked={allowRemaining}
                onChange={(event) => setAllowRemaining(event.target.checked)}
              />
              I reviewed and intentionally accept {findings.length - selected.size} remaining
              finding{findings.length - selected.size === 1 ? '' : 's'} in this output.
            </label>
          ) : null}
          {redact.isError ? <div className="mt-3"><ErrorNote error={redact.error} /></div> : null}
        </>
      ) : (
        <div className="text-xs text-emerald-300">
          No findings met the configured severity threshold.
        </div>
      )}
      <div className="mt-2 text-[10px] text-zinc-600">
        Provider {analysis.data?.provider.id} {analysis.data?.provider.version} · original transcript remains unchanged
      </div>
    </div>
  )
}

const TRANSLATION_LANGUAGES = [
  ['ar', 'Arabic'],
  ['zh', 'Chinese'],
  ['nl', 'Dutch'],
  ['en', 'English'],
  ['fr', 'French'],
  ['de', 'German'],
  ['hi', 'Hindi'],
  ['it', 'Italian'],
  ['ja', 'Japanese'],
  ['ko', 'Korean'],
  ['pl', 'Polish'],
  ['pt', 'Portuguese'],
  ['ru', 'Russian'],
  ['es', 'Spanish'],
  ['uk', 'Ukrainian'],
] as const

function TranscriptTranslationPanel({
  mediaId,
  revisionId,
  translations,
}: {
  mediaId: string
  revisionId: string
  translations: AssetOut[]
}) {
  const queryClient = useQueryClient()
  const [sourceLanguage, setSourceLanguage] = useState('en')
  const [targetLanguage, setTargetLanguage] = useState('es')
  const translate = useMutation({
    mutationFn: () => api.post<JobOut>(`/media/${mediaId}/process`, {
      preset: 'translate_transcript',
      params: {
        source_language: sourceLanguage,
        target_language: targetLanguage,
      },
    }),
    onSuccess: () => {
      showToast('ok', 'Aligned transcript translation queued')
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['media', mediaId] })
    },
  })
  return (
    <div className="card mt-3 px-4 py-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="text-xs font-semibold text-zinc-300">Transcript translation</div>
          <div className="mt-0.5 max-w-2xl text-[11px] leading-relaxed text-zinc-600">
            Create a derived translation aligned to every exact source segment
            and time range. Studio does not invent translated word timings or change
            revision {revisionId.slice(0, 8)}.
          </div>
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-[11px] text-zinc-500">
            Source
            <select
              className="input mt-1 min-w-32"
              value={sourceLanguage}
              onChange={(event) => setSourceLanguage(event.target.value)}
            >
              {TRANSLATION_LANGUAGES.map(([code, label]) => (
                <option key={code} value={code}>{label}</option>
              ))}
            </select>
          </label>
          <label className="text-[11px] text-zinc-500">
            Target
            <select
              className="input mt-1 min-w-32"
              value={targetLanguage}
              onChange={(event) => setTargetLanguage(event.target.value)}
            >
              {TRANSLATION_LANGUAGES.map(([code, label]) => (
                <option key={code} value={code}>{label}</option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="btn btn-accent"
            disabled={sourceLanguage === targetLanguage || translate.isPending}
            onClick={() => translate.mutate()}
          >
            {translate.isPending ? 'Queuing…' : 'Translate'}
          </button>
        </div>
      </div>
      {translations.length ? (
        <div className="mt-3 flex flex-wrap gap-2 border-t border-edge pt-3">
          {translations.map((asset) => {
            const target = String(asset.meta.target_language ?? 'translated')
            const source = String(asset.meta.source_language ?? 'source')
            const count = Number(asset.meta.translated_segment_count ?? 0)
            return (
              <a
                key={asset.id}
                className="rounded border border-edge bg-panel2 px-3 py-2 text-[11px] text-violet-200 hover:border-violet-400/40"
                href={audioUrl(mediaId, asset.kind)}
                download
              >
                {source.toUpperCase()} → {target.toUpperCase()} · {count} aligned segment{count === 1 ? '' : 's'}
              </a>
            )
          })}
        </div>
      ) : null}
      {translate.isError ? <div className="mt-3"><ErrorNote error={translate.error} /></div> : null}
    </div>
  )
}

interface ProcessingAction {
  id: string
  preset: MediaPreset
  label: string
  params?: Record<string, unknown>
  hint?: string
  /** Revision-creating presets confirm first; additive ones queue directly. */
  confirm?: string
  /** Shown in the confirm dialog when the run is unusually large or costly. */
  warning?: string
}

const RESTORATION_CHOICES: ProcessingAction[] = [
  { id: 'cleanup_dialogue', preset: 'cleanup_dialogue', label: 'Clean up dialogue', hint: 'Balanced denoise, dereverberation, clipping repair, and hum removal.' },
  { id: 'denoise_audio', preset: 'denoise_audio', label: 'Denoise' },
  { id: 'dereverb_audio', preset: 'dereverb_audio', label: 'Reduce reverberation' },
  { id: 'declip_audio', preset: 'declip_audio', label: 'Repair clipping' },
  { id: 'remove_audio_hum_60', preset: 'remove_audio_hum', label: 'Remove 60 Hz hum', params: { hum_frequency: 60 } },
  { id: 'remove_audio_hum_50', preset: 'remove_audio_hum', label: 'Remove 50 Hz hum', params: { hum_frequency: 50 } },
  { id: 'restore_audio', preset: 'restore_audio', label: 'Full restoration', hint: 'Stronger combined repair; audition the result for artifacts.' },
]

const LOUDNESS_CHOICES: ProcessingAction[] = [
  { id: 'normalize_podcast', preset: 'normalize_podcast', label: 'Podcast loudness', hint: '−19 LUFS mono / −16 LUFS stereo.' },
  { id: 'normalize_streaming', preset: 'normalize_streaming', label: 'YouTube & streaming loudness', hint: '−14 LUFS.' },
  { id: 'normalize_broadcast', preset: 'normalize_broadcast', label: 'TV broadcast loudness', hint: '−23 LUFS.' },
  { id: 'normalize_dialogue', preset: 'normalize_dialogue', label: 'Dialogue loudness', hint: '−18 LUFS.' },
]

/**
 * Run processing without leaving the file. Every action here adds derived
 * output — the original upload is never modified.
 */
function ProcessingPanel({
  media,
  hasVocals,
  hasEvents,
  segmentCount,
}: {
  media: MediaDetailOut
  hasVocals: boolean
  hasEvents: boolean
  /** Diarized speaker turns — drives the API-cost warning for remote transcription. */
  segmentCount: number
}) {
  const queryClient = useQueryClient()
  const [pendingId, setPendingId] = useState<string | null>(null)
  const [queuedId, setQueuedId] = useState<string | null>(null)
  const [confirming, setConfirming] = useState<ProcessingAction | null>(null)

  const run = useMutation({
    mutationFn: (action: ProcessingAction) =>
      api.post<JobOut>(`/media/${media.id}/process`, { preset: action.preset, params: action.params ?? {} }),
    onMutate: (action) => { setPendingId(action.id); setQueuedId(null) },
    onSuccess: (_job, action) => {
      setQueuedId(action.id)
      showToast('ok', `${action.label} queued`)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['media', media.id] })
    },
    onSettled: () => setPendingId(null),
  })

  const start = (action: ProcessingAction) => {
    if (action.confirm || action.warning) setConfirming(action)
    else run.mutate(action)
  }

  const ready = media.status === 'ready'
  const busy = !!pendingId || run.isPending
  const hasTranscript = media.transcription.text_segment_count > 0

  // Speaker-aligned transcription on a remote provider costs one API call per
  // speaker turn. Warn before queuing rather than mid-job.
  const manyTurns = media.has_diarization && segmentCount > 500
  const transcribe: ProcessingAction = {
    id: 'transcribe',
    preset: 'transcribe',
    label: hasTranscript ? 'Redo the transcript' : 'Write the transcript',
    confirm: hasTranscript
      ? 'This creates a new transcript revision. The current revision stays in history.'
      : 'Speech in this file will be turned into text you can read, edit and export.',
    warning: manyTurns
      ? `This file has ${segmentCount.toLocaleString()} speaker turns. If your workspace transcribes with the OpenAI API, that is ${segmentCount.toLocaleString()} billable calls and can take a while. Local transcription has no per-call cost — an administrator can switch it under System settings → Processing defaults.`
      : undefined,
  }
  const diarize: ProcessingAction = {
    id: 'diarize',
    preset: 'diarize',
    label: media.has_diarization ? 'Redo speaker detection' : 'Find who spoke when',
    confirm: 'This creates a new speaker revision. The current revision stays in history.',
  }
  const isolate: ProcessingAction = {
    id: 'isolate',
    preset: 'isolate',
    label: hasVocals ? 'Re-isolate vocals' : 'Isolate vocals',
    hint: 'Creates separate isolated-vocals and background tracks. The original audio is untouched.',
  }
  const events: ProcessingAction = {
    id: 'analyze_audio_events',
    preset: 'analyze_audio_events',
    label: hasEvents ? 'Detect music & silence again' : 'Detect music, applause & silence',
  }

  const primary = [transcribe, diarize, isolate]

  const renderButton = (action: ProcessingAction, extraDisabled = false) => (
    <button
      key={action.id}
      type="button"
      className="btn"
      disabled={!ready || busy || extraDisabled}
      title={action.hint ?? (!ready ? 'This file is still being prepared' : undefined)}
      onClick={() => start(action)}
    >
      {pendingId === action.id ? 'Queuing…' : queuedId === action.id ? `${action.label} · queued ✓` : action.label}
    </button>
  )

  return (
    <section className="card mb-6 px-4 py-3">
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <span className="text-xs font-semibold text-zinc-300">Run processing</span>
          <HelpTip label="About processing">
            Each action adds new derived output alongside your original file. Nothing here replaces or edits the
            audio you uploaded. Progress appears in the jobs bar at the bottom.
          </HelpTip>
        </div>
        <span className="text-[11px] text-zinc-600">
          {hasTranscript ? 'Transcript ✓' : 'No transcript yet'} · {media.has_diarization ? 'Speakers ✓' : 'No speakers yet'}
          {hasVocals ? ' · Stems ✓' : ''}
        </span>
      </div>
      <div className="flex flex-wrap gap-1.5">{primary.map((action) => renderButton(action))}</div>
      <div className="mt-3">
        <AdvancedSection id="media.processing.more" label="More audio processing" count={12}>
          <div className="space-y-3">
            <div>
              <div className="mb-1.5 text-[11px] font-semibold tracking-wide text-zinc-500 uppercase">Repair &amp; cleanup</div>
              <div className="flex flex-wrap gap-1.5">{RESTORATION_CHOICES.map((action) => renderButton(action))}</div>
            </div>
            <div>
              <div className="mb-1.5 text-[11px] font-semibold tracking-wide text-zinc-500 uppercase">Loudness for delivery</div>
              <div className="flex flex-wrap gap-1.5">{LOUDNESS_CHOICES.map((action) => renderButton(action))}</div>
            </div>
            <div>
              <div className="mb-1.5 text-[11px] font-semibold tracking-wide text-zinc-500 uppercase">Analysis</div>
              <div className="flex flex-wrap gap-1.5">
                {renderButton(events)}
                {renderButton(
                  {
                    id: 'analyze_transcript_safety',
                    preset: 'analyze_transcript_safety',
                    label: 'Screen transcript risks',
                    hint: hasTranscript ? undefined : 'Write the transcript first.',
                  },
                  !hasTranscript,
                )}
              </div>
            </div>
          </div>
        </AdvancedSection>
      </div>
      {run.error ? <div className="mt-2"><ErrorNote error={run.error} /></div> : null}
      <ConfirmDialog
        open={!!confirming}
        title={confirming ? `${confirming.label}?` : ''}
        description={confirming ? (
          <>
            {confirming.confirm}
            {confirming.warning ? (
              <span className="mt-2 block rounded-md border border-amber-400/25 bg-amber-400/10 px-3 py-2 text-amber-200">
                {confirming.warning}
              </span>
            ) : null}
          </>
        ) : undefined}
        confirmLabel={confirming?.label ?? 'Run'}
        busy={run.isPending}
        onCancel={() => setConfirming(null)}
        onConfirm={() => {
          if (confirming) run.mutate(confirming)
          setConfirming(null)
        }}
      />
    </section>
  )
}

function StemAudition({
  mediaId,
  playerRef,
  hasRestored,
  hasNormalized,
  hasVocals,
  hasInstrumental,
}: {
  mediaId: string
  playerRef: RefObject<HTMLAudioElement | null>
  hasRestored: boolean
  hasNormalized: boolean
  hasVocals: boolean
  hasInstrumental: boolean
}) {
  const choices: { kind: StemAuditionKind; label: string }[] = [
    { kind: 'proxy_wav', label: 'Original' },
    ...(hasRestored ? [{ kind: 'restored_audio' as const, label: 'Restored' }] : []),
    ...(hasNormalized ? [{ kind: 'normalized_audio' as const, label: 'Loudness master' }] : []),
    ...(hasVocals ? [{ kind: 'vocal_stem' as const, label: 'Isolated vocals' }] : []),
    ...(hasInstrumental ? [{ kind: 'instrumental_stem' as const, label: 'Instrumental' }] : []),
  ]
  // The chosen source is remembered per file, so "listen to the isolated
  // vocals" survives reloads. The original is never replaced — every source
  // here is a separate derived asset.
  const [preferred, setPreferred] = useUiState<StemAuditionKind>(`media.${mediaId}.listenSource`, 'proxy_wav')
  const [source, setSource] = useState<StemAuditionKind>(() =>
    choices.some((choice) => choice.kind === preferred) ? preferred : 'proxy_wav',
  )

  const switchTo = (next: StemAuditionKind) => {
    setPreferred(next)
    const player = playerRef.current
    if (!player || source === next) return
    const playhead = player.currentTime
    const wasPlaying = !player.paused
    setSource(next)
    player.src = audioUrl(mediaId, next)
    player.onloadedmetadata = () => {
      player.currentTime = Math.min(playhead, player.duration || playhead)
      if (wasPlaying) void player.play()
      player.onloadedmetadata = null
    }
    player.load()
  }

  return (
    <div className="card px-4 py-3">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-xs font-semibold text-zinc-300">Listening source</div>
          <div className="mt-0.5 text-[11px] text-zinc-600">Switch sources without losing your playhead — remembered for this file.</div>
        </div>
        <div className="flex overflow-hidden rounded-md border border-edge" role="group" aria-label="Audio source">
          {choices.map((choice) => (
            <button
              key={choice.kind}
              type="button"
              aria-pressed={source === choice.kind}
              className={`border-r border-edge px-3 py-1.5 text-xs last:border-r-0 ${source === choice.kind ? 'bg-violet-400/20 text-violet-200' : 'text-zinc-400 hover:text-zinc-200'}`}
              onClick={() => switchTo(choice.kind)}
            >
              {choice.label}
            </button>
          ))}
        </div>
      </div>
      <audio
        ref={playerRef}
        controls
        preload="none"
        className="w-full"
        src={audioUrl(mediaId, source)}
      />
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-zinc-600">
        <span>Transcript jumps use the active source. The original audio is never modified — each source is its own file.</span>
        <a className="shrink-0 text-violet-300 hover:underline" href={audioUrl(mediaId, source)} download>
          Download this track
        </a>
      </div>
    </div>
  )
}

function MediaMetadataCard({ media }: { media: MediaDetailOut }) {
  const queryClient = useQueryClient()
  const [tags, setTags] = useState(media.tags.join(', '))
  const [privacyMode, setPrivacyMode] = useState(media.privacy_mode)
  const authenticityValue = media.source_metadata.advisory_authenticity
  const authenticity = (
    authenticityValue
    && typeof authenticityValue === 'object'
    && !Array.isArray(authenticityValue)
  ) ? authenticityValue as Record<string, unknown> : null
  const authenticitySignals = Array.isArray(authenticity?.signals)
    ? authenticity.signals.filter(
      (value): value is Record<string, unknown> =>
        !!value && typeof value === 'object' && !Array.isArray(value),
    )
    : []
  const authenticityStatus = String(authenticity?.status ?? '')
  const update = useMutation({
    mutationFn: () =>
      api.patch<MediaDetailOut>(`/media/${media.id}`, {
        tags: tags.split(',').map((tag) => tag.trim()).filter(Boolean),
        privacy_mode: privacyMode,
      }),
    onSuccess: () => {
      showToast('ok', 'Media metadata updated')
      void queryClient.invalidateQueries({ queryKey: ['media', media.id] })
      void queryClient.invalidateQueries({ queryKey: ['project-media', media.project_id] })
    },
  })
  const favorite = useMutation({
    mutationFn: () => api.patch(`/media/${media.id}`, { favorite: !media.favorite }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['media', media.id] })
      void queryClient.invalidateQueries({ queryKey: ['project-media', media.project_id] })
    },
  })
  return (
    <section className="card mb-6 p-4">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded border border-violet-400/25 bg-violet-400/10 px-2 py-1 text-[10px] font-semibold uppercase text-violet-300">
              {media.kind}
            </span>
            <span className="text-xs text-zinc-500">{media.mime_type ?? 'Unknown MIME type'}</span>
            <span className="text-xs text-zinc-600">{media.streams.length} streams · {media.renditions.length} renditions</span>
          </div>
          <div className="mt-2 text-xs text-zinc-500">
            Original: {media.original_filename || media.display_name}
            {media.captured_at ? ` · captured ${formatDate(media.captured_at)}` : ''}
            {media.orientation != null ? ` · rotation ${media.orientation}°` : ''}
          </div>
        </div>
        <button className="btn" type="button" disabled={favorite.isPending} onClick={() => favorite.mutate()}>
          {media.favorite ? '★ Favorite' : '☆ Add favorite'}
        </button>
      </div>
      {media.kind === 'image' && authenticity ? (
        <div
          className={`mt-4 rounded border p-3 ${
            authenticityStatus === 'review_recommended'
              ? 'border-amber-400/30 bg-amber-950/20'
              : 'border-edge bg-panel2'
          }`}
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold text-zinc-200">
              Advisory manipulation indicators
            </span>
            <span className={`rounded px-2 py-0.5 text-[10px] uppercase ${
              authenticityStatus === 'review_recommended'
                ? 'bg-amber-400/15 text-amber-300'
                : 'bg-zinc-700/50 text-zinc-400'
            }`}>
              {authenticityStatus.replaceAll('_', ' ')}
            </span>
          </div>
          <p className="mt-2 text-[11px] leading-relaxed text-zinc-500">
            {String(authenticity.disposition ?? '')}
          </p>
          {authenticitySignals.length ? (
            <ul className="mt-2 space-y-2">
              {authenticitySignals.map((signal, index) => (
                <li
                  className="rounded border border-amber-400/20 bg-black/10 p-2 text-[11px]"
                  key={`${String(signal.code)}-${String(signal.field)}-${index}`}
                >
                  <div className="font-medium text-amber-200">
                    {String(signal.code).replaceAll('_', ' ')}
                    {' · '}
                    {String(signal.field)}
                  </div>
                  <div className="mt-1 text-zinc-400">{String(signal.value)}</div>
                  <div className="mt-1 text-zinc-600">{String(signal.explanation)}</div>
                </li>
              ))}
            </ul>
          ) : null}
          <p className="mt-2 text-[10px] leading-relaxed text-zinc-600">
            Metadata may be absent, stripped, or forged. This is not pixel-level,
            liveness, deepfake, spoof, or authenticity classification.
          </p>
        </div>
      ) : null}
      <form
        className="mt-4 grid gap-3 border-t border-edge pt-4 md:grid-cols-[1fr_14rem_auto]"
        onSubmit={(event) => {
          event.preventDefault()
          update.mutate()
        }}
      >
        <label>
          <span className="label">Tags</span>
          <input className="input" value={tags} onChange={(event) => setTags(event.target.value)} placeholder="portrait, campaign, select" />
        </label>
        <label>
          <span className="label">Metadata privacy</span>
          <select className="input" value={privacyMode} onChange={(event) => setPrivacyMode(event.target.value as MediaDetailOut['privacy_mode'])}>
            <option value="preserve">Preserve metadata</option>
            <option value="strip_sensitive">Strip sensitive fields</option>
            <option value="strip_all">Strip descriptive metadata</option>
          </select>
        </label>
        <button className="btn btn-accent self-end" disabled={update.isPending}>Save metadata</button>
      </form>
      {update.error ? <div className="mt-3"><ErrorNote error={update.error} /></div> : null}
    </section>
  )
}

/** A/B player: original vs clone mix, same playhead, instant toggle (PLAN.md §6.1). */
function AbCompare({ mediaId }: { mediaId: string }) {
  const audioRef = useRef<HTMLAudioElement>(null)
  const [side, setSide] = useState<'a' | 'b'>('b')

  const switchTo = (next: 'a' | 'b') => {
    const el = audioRef.current
    if (!el || next === side) return
    const t = el.currentTime
    const wasPlaying = !el.paused
    setSide(next)
    el.src = audioUrl(mediaId, next === 'a' ? 'proxy_wav' : 'clone_mix')
    el.onloadedmetadata = () => {
      el.currentTime = t
      if (wasPlaying) void el.play()
      el.onloadedmetadata = null
    }
    el.load()
  }

  return (
    <div className="card mb-3 flex flex-wrap items-center gap-3 px-4 py-3">
      <span className="text-xs font-semibold text-zinc-300">A/B compare</span>
      <div className="flex overflow-hidden rounded-md border border-edge">
        <button
          type="button"
          className={`px-3 py-1 text-xs ${side === 'a' ? 'bg-violet-400/20 text-violet-200' : 'text-zinc-400 hover:text-zinc-200'}`}
          onClick={() => switchTo('a')}
        >
          A · original
        </button>
        <button
          type="button"
          className={`px-3 py-1 text-xs ${side === 'b' ? 'bg-violet-400/20 text-violet-200' : 'text-zinc-400 hover:text-zinc-200'}`}
          onClick={() => switchTo('b')}
        >
          B · voice-replaced
        </button>
      </div>
      <audio
        ref={audioRef}
        controls
        preload="none"
        className="min-w-64 flex-1"
        src={audioUrl(mediaId, 'clone_mix')}
      />
      <span className="text-[11px] text-zinc-600">toggle keeps the playhead — artifacts become obvious</span>
    </div>
  )
}

interface RenderReport {
  spans_converted?: number
  spans_planned?: [number, number][]
  skipped_short?: [number, number][]
  skipped_overlaps?: [number, number][]
  overlap_policy?: string
}

/** Render QA: the provenance manifest's report, with jump-to-editor for skipped spans. */
function RenderQaCard({ mediaId, render, asset }: { mediaId: string; render: RenderOut; asset: AssetOut }) {
  const meta = asset.meta as { report?: RenderReport; engines?: Record<string, string> }
  const report = meta.report ?? {}
  const skipped = [
    ...(report.skipped_overlaps ?? []).map((s) => ({ span: s, why: 'overlap' })),
    ...(report.skipped_short ?? []).map((s) => ({ span: s, why: 'too short' })),
  ]
  return (
    <div className="card mt-2 px-4 py-3 text-sm">
      <div className="mb-1.5 flex flex-wrap items-center gap-3 text-xs text-zinc-400">
        <span className="font-semibold text-zinc-300">Render QA — {shortId(render.id)}</span>
        <span>{report.spans_converted ?? 0} spans converted</span>
        <span>engines: {Object.values(meta.engines ?? {}).join(' + ') || '–'}</span>
        <span>overlap policy: {report.overlap_policy ?? '–'}</span>
      </div>
      {skipped.length === 0 ? (
        <div className="text-xs text-emerald-300">Nothing skipped — every planned span was converted.</div>
      ) : (
        <div className="space-y-1">
          <div className="text-xs text-amber-300">
            {skipped.length} span(s) skipped — fix them in the editor and re-render:
          </div>
          {skipped.map((s) => (
            <div key={`${s.why}-${s.span[0]}-${s.span[1]}`} className="flex items-center gap-2 text-xs text-zinc-400">
              <span className="mono">
                {msToClock(s.span[0], true)}–{msToClock(s.span[1], true)}
              </span>
              <span className="text-zinc-600">({s.why})</span>
              <Link
                to={`/media/${mediaId}?t=${(s.span[0] / 1000).toFixed(2)}`}
                className="text-violet-300 hover:underline"
              >
                open in editor
              </Link>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function ReplaceVoiceForm({
  mediaId,
  projectId,
  speakers,
  profiles,
}: {
  mediaId: string
  projectId: string
  speakers: SpeakerOut[]
  profiles: VoiceProfileOut[]
}) {
  const queryClient = useQueryClient()
  const [targetSpeakerId, setTargetSpeakerId] = useState('')
  const [voiceProfileId, setVoiceProfileId] = useState('')

  const readyProfiles = profiles.filter((p) => p.status === 'ready')

  const replace = useMutation({
    mutationFn: () =>
      api.post<RenderOut>(`/media/${mediaId}/replace`, {
        target_speaker_id: targetSpeakerId,
        voice_profile_id: voiceProfileId,
        params: {},
      }),
    onSuccess: () => {
      setTargetSpeakerId('')
      setVoiceProfileId('')
      showToast('info', 'Voice replacement render queued')
      void queryClient.invalidateQueries({ queryKey: ['renders', mediaId] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
  })

  return (
    <form
      className="card mb-4 px-4 py-3"
      onSubmit={(e) => {
        e.preventDefault()
        if (targetSpeakerId && voiceProfileId) replace.mutate()
      }}
    >
      <div className="mb-2 text-xs font-semibold text-zinc-300">Replace voice…</div>
      <div className="flex flex-wrap items-end gap-3">
        <div className="w-56">
          <label className="label" htmlFor="rv-speaker">
            Target speaker
          </label>
          <select
            id="rv-speaker"
            className="input"
            value={targetSpeakerId}
            onChange={(e) => setTargetSpeakerId(e.target.value)}
          >
            <option value="">Select speaker…</option>
            {speakers.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label}
              </option>
            ))}
          </select>
        </div>
        <div className="w-56">
          <label className="label" htmlFor="rv-profile">
            Voice profile
          </label>
          <select
            id="rv-profile"
            className="input"
            value={voiceProfileId}
            onChange={(e) => setVoiceProfileId(e.target.value)}
          >
            <option value="">Select profile…</option>
            {readyProfiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
        <button
          type="submit"
          className="btn btn-accent"
          disabled={!targetSpeakerId || !voiceProfileId || replace.isPending}
        >
          {replace.isPending ? 'Queuing…' : 'Start render'}
        </button>
      </div>
      {readyProfiles.length === 0 ? (
        <p className="mt-2 text-[11px] text-zinc-600">
          No ready voice profiles.{' '}
          <Link to={`/projects/${projectId}/voices`} className="text-violet-300 hover:underline">
            Enroll one on the Voices page
          </Link>{' '}
          (reference sample required).
        </p>
      ) : null}
      {replace.isError ? (
        <div className="mt-2">
          <ErrorNote error={replace.error} />
        </div>
      ) : null}
    </form>
  )
}

interface SceneIndex {
  schema: 'identity-media-studio.video-scenes.v1'
  source_sha256: string
  threshold: number
  duration_ms: number
  entries: Array<{
    index: number
    start_ms: number
    end_ms: number
    cut_score: number | null
  }>
}

function SceneNavigation({
  assetId,
  onSeek,
}: {
  assetId: string
  onSeek: (atMs: number) => void
}) {
  const scenes = useQuery({
    queryKey: ['scene-index', assetId],
    queryFn: () => api.get<SceneIndex>(`/assets/${assetId}/download?inline=true`),
  })
  if (scenes.isError) return <div className="mt-3"><ErrorNote error={scenes.error} /></div>
  if (!scenes.data?.entries.length) return null
  return (
    <div className="mt-3">
      <div className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-zinc-500">
        Detected scenes
      </div>
      <div className="flex gap-2 overflow-x-auto pb-1">
        {scenes.data.entries.map((scene) => (
          <button
            className="shrink-0 rounded border border-edge bg-panel2 px-3 py-2 text-left hover:border-violet-400/40"
            key={scene.index}
            type="button"
            title={scene.cut_score == null ? 'Start of program' : `Cut score ${scene.cut_score.toFixed(3)}`}
            onClick={() => onSeek(scene.start_ms)}
          >
            <span className="block text-xs font-medium text-zinc-300">Scene {scene.index + 1}</span>
            <span className="block text-[10px] text-zinc-600">{msToClock(scene.start_ms)}</span>
          </button>
        ))}
      </div>
    </div>
  )
}

function VideoThumbnailNavigation({
  assets,
  onSeek,
}: {
  assets: AssetOut[]
  onSeek: (atMs: number) => void
}) {
  const thumbnails = assets
    .filter((asset) => asset.kind === 'video_thumbnail')
    .sort((left, right) => Number(left.meta.index ?? 0) - Number(right.meta.index ?? 0))
  if (!thumbnails.length) return null
  return (
    <div className="mt-3">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-[11px] font-semibold uppercase tracking-wide text-zinc-500">
          Source-time thumbnails
        </span>
        <span className="text-[10px] text-zinc-600">{thumbnails.length} frames</span>
      </div>
      <div className="flex gap-2 overflow-x-auto pb-1">
        {thumbnails.map((thumbnail) => {
          const atMs = Number(thumbnail.meta.at_ms ?? 0)
          return (
            <button
              className="group relative w-40 shrink-0 overflow-hidden rounded border border-edge bg-panel2 hover:border-violet-400/50"
              key={thumbnail.id}
              type="button"
              title={`Seek to ${msToClock(atMs)}`}
              onClick={() => onSeek(atMs)}
            >
              <img
                className="aspect-video w-full object-cover"
                src={`${API_BASE}/assets/${thumbnail.id}/download?inline=true`}
                alt={`Video frame at ${msToClock(atMs)}`}
                loading="lazy"
              />
              <span className="absolute right-1 bottom-1 rounded bg-black/80 px-1.5 py-0.5 font-mono text-[10px] text-zinc-100">
                {msToClock(atMs)}
              </span>
            </button>
          )
        })}
      </div>
    </div>
  )
}

function AdaptiveVideo({
  hlsAssetId,
  fallbackAssetId,
  posterAssetId,
  playerRef,
  initialTimeMs,
}: {
  hlsAssetId: string | null
  fallbackAssetId: string
  posterAssetId: string | null
  playerRef: RefObject<HTMLVideoElement | null>
  initialTimeMs?: number
}) {
  useEffect(() => {
    const video = playerRef.current
    if (!video) return
    const fallback = `${API_BASE}/assets/${fallbackAssetId}/download?inline=true`
    if (!hlsAssetId) {
      video.src = fallback
      return
    }
    const playlist = `${API_BASE}/assets/${hlsAssetId}/download?inline=true`
    if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.src = playlist
      return
    }
    let disposed = false
    let destroy: (() => void) | undefined
    void import('hls.js').then(({ default: Hls }) => {
      if (disposed) return
      if (!Hls.isSupported()) {
        video.src = fallback
        return
      }
      const hls = new Hls({
        enableWorker: false,
        capLevelToPlayerSize: true,
        startLevel: -1,
      })
      destroy = () => hls.destroy()
      hls.loadSource(playlist)
      hls.attachMedia(video)
      hls.on(Hls.Events.ERROR, (_event, data) => {
        if (!data.fatal) return
        hls.destroy()
        video.src = fallback
      })
    })
    return () => {
      disposed = true
      destroy?.()
    }
  }, [fallbackAssetId, hlsAssetId, playerRef])

  useEffect(() => {
    const video = playerRef.current
    if (!video || initialTimeMs == null) return
    const seek = () => {
      const requested = initialTimeMs / 1000
      video.currentTime = Number.isFinite(video.duration)
        ? Math.min(requested, Math.max(0, video.duration))
        : requested
    }
    if (video.readyState >= 1) seek()
    else video.addEventListener('loadedmetadata', seek, { once: true })
    return () => video.removeEventListener('loadedmetadata', seek)
  }, [initialTimeMs, playerRef])

  return (
    <video
      ref={playerRef}
      className="mx-auto max-h-[70vh] w-full rounded bg-black"
      poster={posterAssetId
        ? `${API_BASE}/assets/${posterAssetId}/download?inline=true`
        : undefined}
      controls
      preload="metadata"
    />
  )
}

export function MediaDetailPage() {
  const params = useParams<{ id: string }>()
  const mediaId = params.id ?? ''
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const [qaFor, setQaFor] = useState<string | null>(null)
  const [shareAssetSelection, setShareAssetSelection] = useState('')
  const [shareLabel, setShareLabel] = useState('External review')
  const [shareHours, setShareHours] = useState(72)
  const [shareMaxViews, setShareMaxViews] = useState(25)
  const [createdShareUrl, setCreatedShareUrl] = useState('')
  const playerRef = useRef<HTMLAudioElement>(null)
  const videoPlayerRef = useRef<HTMLVideoElement>(null)

  const media = useQuery({
    queryKey: ['media', mediaId],
    queryFn: () => api.get<MediaDetailOut>(`/media/${mediaId}`),
    enabled: !!mediaId,
  })

  const segments = useQuery({
    queryKey: ['segments', mediaId],
    queryFn: () => api.get<SegmentsResponse>(`/media/${mediaId}/segments`),
    enabled: !!mediaId,
  })

  const revisions = useQuery({
    queryKey: ['revisions', mediaId],
    queryFn: () => api.get<RevisionOut[]>(`/media/${mediaId}/revisions`),
    enabled: !!mediaId,
  })

  const renders = useQuery({
    queryKey: ['renders', mediaId],
    queryFn: () => api.get<RenderOut[]>(`/media/${mediaId}/renders`),
    enabled: !!mediaId,
  })

  const externalLinks = useQuery({
    queryKey: ['external-review-links', mediaId],
    queryFn: () => api.get<ExternalReviewLinkOut[]>(
      `/external-review-links?media_file_id=${mediaId}&include_inactive=true`,
    ),
    enabled: !!mediaId,
  })

  const projectId = media.data?.project_id

  const speakers = useQuery({
    queryKey: ['speakers', projectId],
    queryFn: () => api.get<SpeakerOut[]>(`/projects/${projectId}/speakers`),
    enabled: !!projectId,
  })

  const profiles = useQuery({
    queryKey: ['voice-profiles'],
    queryFn: () => api.get<VoiceProfileOut[]>('/voice-profiles'),
  })

  const restore = useMutation({
    mutationFn: (rev: number) => api.post<unknown>(`/media/${mediaId}/revisions/${rev}/restore`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['segments', mediaId] })
      void queryClient.invalidateQueries({ queryKey: ['revisions', mediaId] })
      void queryClient.invalidateQueries({ queryKey: ['media', mediaId] })
    },
  })

  const createExternalLink = useMutation({
    mutationFn: (assetId: string) => api.post<ExternalReviewLinkCreated>(
      '/external-review-links',
      {
        asset_id: assetId,
        label: shareLabel.trim(),
        expires_in_hours: shareHours,
        max_views: shareMaxViews,
      },
    ),
    onSuccess: (created) => {
      setCreatedShareUrl(`${window.location.origin}${created.url_path}`)
      showToast('ok', 'Restricted external review link created')
      void queryClient.invalidateQueries({ queryKey: ['external-review-links', mediaId] })
      void queryClient.invalidateQueries({ queryKey: ['media', mediaId] })
    },
  })

  const revokeExternalLink = useMutation({
    mutationFn: (linkId: string) => api.post<ExternalReviewLinkOut>(
      `/external-review-links/${linkId}/revoke`,
      { reason: 'Revoked from the media workspace' },
    ),
    onSuccess: () => {
      showToast('ok', 'External review link revoked')
      void queryClient.invalidateQueries({ queryKey: ['external-review-links', mediaId] })
    },
  })

  if (media.isLoading) return <Loading />
  if (media.isError) return <ErrorNote error={media.error} />
  const m = media.data
  if (!m) return null

  const hasProxy = m.assets.some((a) => a.kind === 'proxy_wav')
  const hasRestoredAudio = m.assets.some((a) => a.kind === 'restored_audio')
  const hasNormalizedAudio = m.assets.some((a) => a.kind === 'normalized_audio')
  const hasVocalStem = m.assets.some((a) => a.kind === 'vocal_stem')
  const hasInstrumentalStem = m.assets.some((a) => a.kind === 'instrumental_stem')
  const audioEventAsset = m.assets.find((a) => a.kind === 'audio_event_analysis')
  const transcriptSafetyAsset = m.assets.find((asset) => (
    asset.kind === 'transcript_safety_analysis'
    && String(asset.meta.revision_id ?? '') === String(m.current_revision_id ?? '')
  ))
  const translatedTranscriptAssets = m.assets.filter((asset) => (
    asset.kind === 'translated_transcript'
    && String(asset.meta.revision_id ?? '') === String(m.current_revision_id ?? '')
  ))
  const mediaSpeakers = (speakers.data ?? []).filter((speaker) => speaker.media_file_id === m.id)
  const speakerById = new Map(mediaSpeakers.map((s) => [s.id, s]))
  const profileById = new Map((profiles.data ?? []).map((p) => [p.id, p]))
  const currentRevision = segments.data?.revision ?? null
  const hasAudio = hasProxy || m.streams.some((stream) => stream.type === 'audio')
  const hasVideo = m.streams.some((stream) => stream.type === 'video')
  const shareableKinds = new Set<AssetOut['kind']>([
    'source',
    'master_wav',
    'proxy_wav',
    'restored_audio',
    'normalized_audio',
    'clone_mix',
    'voice_lab_output',
    'dubbed_audio',
    'dubbed_media',
    'photo_preview',
    'photo_redaction',
    'video_proxy',
    'sequence_render',
    'face_replacement_output',
    'face_replacement_preview',
    'video_redaction',
  ])
  const shareableAssets = m.assets.filter((asset) => shareableKinds.has(asset.kind))
  const shareAssetId = shareAssetSelection || shareableAssets[0]?.id || ''
  const visibleTabs = m.kind === 'image'
    ? MEDIA_TABS.filter((tab) => ['overview', 'faces', 'activity'].includes(tab.id))
    : hasAudio
      ? MEDIA_TABS.filter((tab) => hasVideo || tab.id !== 'faces')
      : MEDIA_TABS.filter((tab) => ['overview', 'activity', ...(hasVideo ? ['faces'] : [])].includes(tab.id))
  const requestedTab = searchParams.get('tab')
  const activeTab: MediaTab = visibleTabs.some((tab) => tab.id === requestedTab)
    ? requestedTab as MediaTab
    : 'overview'
  const tRaw = searchParams.get('t')
  const tParsed = tRaw != null ? Number.parseFloat(tRaw) : Number.NaN
  const initialTimeMs = Number.isFinite(tParsed) && tParsed >= 0 ? Math.round(tParsed * 1000) : undefined

  return (
    <div className="mx-auto max-w-7xl">
      <PageHeader
        title={
          <span className="flex items-center gap-3">
            {m.display_name}
            <StatusChip status={m.status} title={m.error ?? undefined} />
          </span>
        }
        sub={
          <>
            <Link to={`/projects/${m.project_id}`} className="hover:text-violet-300">
              ← Back to library
            </Link>
            <span className="mx-2 text-zinc-700">·</span>
            {msToClock(m.duration_ms)} · {bytesToMB(m.size_bytes)} ·{' '}
            <span className="mono" title={m.sha256}>
              sha256 {m.sha256.slice(0, 16)}
            </span>
            <span className="mx-2 text-zinc-700">·</span>
            {formatDate(m.created_at)}
          </>
        }
      />

      {m.error ? (
        <div className="mb-4">
          <ErrorNote error={m.error} />
        </div>
      ) : null}

      <div className="mb-6 overflow-x-auto border-b border-edge" role="tablist" aria-label="Media workspace sections">
        <div className="flex min-w-max gap-1">
          {visibleTabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={activeTab === tab.id}
              aria-controls={`media-panel-${tab.id}`}
              id={`media-tab-${tab.id}`}
              className={`border-b-2 px-4 py-2.5 text-left transition-colors ${
                activeTab === tab.id
                  ? 'border-violet-400 text-zinc-100'
                  : 'border-transparent text-zinc-500 hover:text-zinc-200'
              }`}
              onClick={() => setSearchParams(
                (previous) => mediaTabSearchParams(previous, tab.id),
                { replace: true },
              )}
            >
              <span className="block text-xs font-semibold">{tab.label}</span>
              <span className="block text-[10px] text-zinc-600">{tab.hint}</span>
            </button>
          ))}
        </div>
      </div>

      {/* The editor stays mounted across tab switches so undo history and
          unsaved edits survive an accidental click on another tab. */}
      <div
        role="tabpanel"
        id="media-panel-editor"
        aria-labelledby="media-tab-editor"
        className={activeTab === 'editor' ? '' : 'hidden'}
      >
        <SegmentEditor mediaId={m.id} initialTimeMs={initialTimeMs} />
      </div>

      {activeTab === 'overview' ? <div role="tabpanel" id="media-panel-overview" aria-labelledby="media-tab-overview">
      {(() => {
        const source = m.kind === 'image'
          ? m.assets.find((asset) => asset.kind === 'photo_preview') ?? m.assets.find((asset) => asset.kind === 'source')
          : m.assets.find((asset) => asset.kind === 'video_proxy') ?? m.assets.find((asset) => asset.kind === 'source')
        if (!source || !['image', 'video', 'compound'].includes(m.kind)) return null
        const src = `${API_BASE}/assets/${source.id}/download?inline=true`
        return (
          <section className="card mb-6 overflow-hidden p-3">
            {m.kind === 'image' ? (
              <img className="mx-auto max-h-[70vh] rounded object-contain" src={src} alt={m.display_name} />
            ) : (
              <AdaptiveVideo
                playerRef={videoPlayerRef}
                fallbackAssetId={source.id}
                hlsAssetId={m.assets.find(
                  (asset) => asset.kind === 'hls_playlist'
                    && asset.meta.playlist_type === 'master',
                )?.id ?? null}
                posterAssetId={m.assets.find((asset) => asset.kind === 'poster_frame')?.id ?? null}
                initialTimeMs={initialTimeMs}
              />
            )}
            {m.kind !== 'image' ? (() => {
              const sceneIndex = m.assets.find((asset) => asset.kind === 'scene_index')
              const seek = (atMs: number) => {
                if (!videoPlayerRef.current) return
                videoPlayerRef.current.currentTime = atMs / 1000
                void videoPlayerRef.current.play()
              }
              return (
                <>
                  {sceneIndex ? (
                    <SceneNavigation assetId={sceneIndex.id} onSeek={seek} />
                  ) : null}
                  <VideoThumbnailNavigation assets={m.assets} onSeek={seek} />
                </>
              )
            })() : null}
          </section>
        )
      })()}
      {/* player */}
      {hasAudio ? <section className="mb-6">
        {hasProxy ? (
          hasRestoredAudio || hasNormalizedAudio || hasVocalStem || hasInstrumentalStem ? (
            <StemAudition
              mediaId={m.id}
              playerRef={playerRef}
              hasRestored={hasRestoredAudio}
              hasNormalized={hasNormalizedAudio}
              hasVocals={hasVocalStem}
              hasInstrumental={hasInstrumentalStem}
            />
          ) : (
            <audio ref={playerRef} controls preload="none" className="w-full" src={audioUrl(m.id, 'proxy_wav')} />
          )
        ) : (
          <div className="card px-4 py-3 text-sm text-zinc-500">
            Proxy audio not available yet{m.status === 'ingesting' ? ' — still ingesting.' : '.'}
          </div>
        )}
          {audioEventAsset ? (
            <AudioEventReview assetId={audioEventAsset.id} playerRef={playerRef} />
          ) : null}
          {transcriptSafetyAsset ? (
            <TranscriptSafetyReview
              mediaId={m.id}
              analysisAssetId={transcriptSafetyAsset.id}
              playerRef={playerRef}
            />
          ) : null}
          {m.current_revision_id && m.transcription.text_segment_count > 0 ? (
            <>
              <TranscriptTranslationPanel
                mediaId={m.id}
                revisionId={m.current_revision_id}
                translations={translatedTranscriptAssets}
              />
              <DubbingPanel
                mediaId={m.id}
                segments={segments.data?.segments ?? []}
                speakers={mediaSpeakers}
                profiles={profiles.data ?? []}
                translations={translatedTranscriptAssets}
                hasInstrumental={hasInstrumentalStem}
              />
            </>
          ) : null}
      </section> : null}

      {['audio', 'video', 'compound'].includes(m.kind) ? (
        <ProcessingPanel
          media={m}
          hasVocals={hasVocalStem}
          hasEvents={!!audioEventAsset}
          segmentCount={(segments.data?.segments ?? []).length}
        />
      ) : null}

      {/* transcript reading view */}
      {(segments.data?.segments ?? []).some((s) => s.text) ? (
        <section className="mb-6">
          <SectionTitle
            right={(
              <>
                {(['json', 'txt', 'srt'] as const).map((format) => (
                  <a
                    key={format}
                    className="btn text-xs uppercase"
                    href={transcriptExportUrl(m.id, format)}
                    download
                  >
                    {format}
                  </a>
                ))}
              </>
            )}
          >
            Transcript
          </SectionTitle>
          <TranscriptView segments={segments.data?.segments ?? []} playerRef={playerRef} />
        </section>
      ) : null}
      <MediaMetadataCard media={m} />
      </div> : null}

      {activeTab === 'faces' ? <PhotoFacesPanel media={m} /> : null}

      {activeTab === 'activity' ? <div role="tabpanel" id="media-panel-activity" aria-labelledby="media-tab-activity">
      <section className="mb-6 grid gap-4 xl:grid-cols-2">
        <div className="card p-4">
          <SectionTitle>Container streams</SectionTitle>
          <div className="space-y-2">
            {m.streams.map((stream) => (
              <div className="rounded border border-edge bg-panel2 px-3 py-2 text-xs" key={stream.id}>
                <div className="flex items-center gap-2">
                  <span className="font-semibold text-violet-300">#{stream.stream_index} {stream.type}</span>
                  <span className="text-zinc-500">{stream.codec ?? 'unknown codec'}</span>
                  {stream.language ? <span className="ml-auto text-zinc-600">{stream.language}</span> : null}
                </div>
                <div className="mt-1 text-[10px] text-zinc-600">
                  {stream.width && stream.height ? `${stream.width}×${stream.height}` : ''}
                  {stream.sample_rate ? `${stream.width && stream.height ? ' · ' : ''}${stream.sample_rate} Hz · ${stream.channels ?? '?'} ch` : ''}
                  {stream.frame_rate_num && stream.frame_rate_den ? ` · ${(stream.frame_rate_num / stream.frame_rate_den).toFixed(3)} fps` : ''}
                  {stream.color_space ? ` · ${stream.color_space}` : ''}
                </div>
              </div>
            ))}
            {!m.streams.length ? <p className="text-sm text-zinc-600">Streams will appear after ingestion.</p> : null}
          </div>
        </div>
        <div className="card p-4">
          <SectionTitle>Renditions</SectionTitle>
          <div className="space-y-2">
            {m.renditions.map((rendition) => (
              <div className="flex items-center gap-2 rounded border border-edge bg-panel2 px-3 py-2 text-xs" key={rendition.id}>
                <span className="font-semibold text-zinc-300">{rendition.role}</span>
                <span className="text-zinc-600">{rendition.mime_type ?? 'derived asset'}</span>
                <span className="ml-auto text-[10px] text-zinc-600">{rendition.metadata_policy}</span>
              </div>
            ))}
          </div>
        </div>
      </section>
      {/* assets */}
      <section className="mb-6">
        <SectionTitle>Restricted external review</SectionTitle>
        <div className="card p-4">
          <p className="max-w-3xl text-sm text-zinc-500">
            Creates a separate low-resolution, visibly watermarked review proxy. The
            original is never exposed.
          </p>
          <div className="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-5">
            <label className="block xl:col-span-2">
              <span className="mb-1 block text-xs font-medium text-zinc-400">Review asset</span>
              <select
                className="input w-full"
                value={shareAssetId}
                onChange={(event) => setShareAssetSelection(event.target.value)}
              >
                {shareableAssets.map((asset) => (
                  <option value={asset.id} key={asset.id}>
                    {assetKindLabel(asset.kind)} · {bytesToMB(asset.size_bytes)}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-zinc-400">Label</span>
              <input
                className="input w-full"
                maxLength={200}
                value={shareLabel}
                onChange={(event) => setShareLabel(event.target.value)}
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-zinc-400">Expires in hours</span>
              <input
                className="input w-full"
                type="number"
                min={1}
                max={720}
                value={shareHours}
                onChange={(event) => setShareHours(Number(event.target.value))}
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-zinc-400">Maximum views</span>
              <input
                className="input w-full"
                type="number"
                min={1}
                max={10000}
                value={shareMaxViews}
                onChange={(event) => setShareMaxViews(Number(event.target.value))}
              />
            </label>
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <button
              className="btn btn-accent"
              type="button"
              disabled={
                !shareAssetId
                || !shareLabel.trim()
                || createExternalLink.isPending
                || shareHours < 1
                || shareHours > 720
                || shareMaxViews < 1
                || shareMaxViews > 10000
              }
              onClick={() => createExternalLink.mutate(shareAssetId)}
            >
              {createExternalLink.isPending ? 'Creating watermarked proxy…' : 'Create review link'}
            </button>
            {createdShareUrl ? (
              <>
                <input
                  className="input min-w-72 flex-1 font-mono text-xs"
                  value={createdShareUrl}
                  readOnly
                  aria-label="New external review URL"
                />
                <button
                  className="btn"
                  type="button"
                  onClick={() => {
                    void navigator.clipboard.writeText(createdShareUrl)
                    showToast('ok', 'Review link copied')
                  }}
                >
                  Copy
                </button>
              </>
            ) : null}
          </div>
          {createExternalLink.error ? <div className="mt-3"><ErrorNote error={createExternalLink.error} /></div> : null}
          <div className="mt-4 space-y-2">
            {(externalLinks.data ?? []).map((link) => {
              const inactive = !!link.revoked_at || new Date(link.expires_at).getTime() <= Date.now() || link.view_count >= link.max_views
              return (
                <div className="flex flex-wrap items-center gap-2 rounded border border-edge bg-panel2 px-3 py-2 text-xs" key={link.id}>
                  <span className="font-medium text-zinc-300">{link.label}</span>
                  <span className={inactive ? 'text-zinc-600' : 'text-emerald-400'}>
                    {link.revoked_at ? 'revoked' : link.view_count >= link.max_views ? 'view limit reached' : new Date(link.expires_at).getTime() <= Date.now() ? 'expired' : 'active'}
                  </span>
                  <span className="text-zinc-600">{link.view_count}/{link.max_views} views · expires {formatDate(link.expires_at)}</span>
                  {!link.revoked_at ? (
                    <button
                      className="btn ml-auto"
                      type="button"
                      disabled={revokeExternalLink.isPending}
                      onClick={() => revokeExternalLink.mutate(link.id)}
                    >
                      Revoke
                    </button>
                  ) : null}
                </div>
              )
            })}
            {!externalLinks.isLoading && !(externalLinks.data ?? []).length ? (
              <p className="text-xs text-zinc-600">No external review links for this media.</p>
            ) : null}
          </div>
        </div>
      </section>

      <section className="mb-6">
        <SectionTitle>Assets</SectionTitle>
        {m.assets.length === 0 ? (
          <Empty>No assets yet.</Empty>
        ) : (
          <div className="card overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr>
                  <th scope="col" className="th">Kind</th>
                  <th scope="col" className="th">Engine</th>
                  <th scope="col" className="th">Size</th>
                  <th scope="col" className="th">Created</th>
                  <th scope="col" className="th"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {m.assets.map((a) => (
                  <tr key={a.id} className="hover:bg-panel2/60">
                    <td className="td">
                      <span className="text-zinc-300" title={a.kind}>
                        {assetKindLabel(a.kind)}
                      </span>
                      <SyntheticAudioEvidence asset={a} />
                    </td>
                    <td className="td text-zinc-400">
                      {a.engine_id ? (
                        <span>
                          {a.engine_id}
                          {a.engine_version ? (
                            <span className="text-zinc-600"> @ {a.engine_version}</span>
                          ) : null}
                        </span>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td className="td whitespace-nowrap tabular-nums">{bytesToMB(a.size_bytes)}</td>
                    <td className="td whitespace-nowrap text-zinc-500">
                      <div>{formatDate(a.created_at)}</div>
                      <div className={a.integrity_status === 'verified' ? 'text-emerald-400' : a.integrity_status === 'corrupt' || a.integrity_status === 'missing' ? 'text-red-400' : 'text-zinc-600'}>
                        {a.storage_backend} · {a.integrity_status}
                      </div>
                    </td>
                    <td className="td text-right">
                      {hasContentCredentials(a) ? <VerifyCredentialButton asset={a} /> : null}
                      {DOWNLOADABLE_KINDS.has(a.kind) ? (
                        <a
                          className="btn"
                          href={a.kind === 'transcript' ? transcriptExportUrl(m.id) : audioUrl(m.id, a.kind)}
                          download
                          title={a.kind === 'transcript' ? 'Download the current revision with the latest speaker labels' : undefined}
                        >
                          Download
                        </a>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* segments */}
      <section className="mb-6">
        <SectionTitle
          right={
            currentRevision ? (
              <span
                className="rounded-full border border-violet-400/25 bg-violet-400/10 px-2 py-0.5 text-[11px] text-violet-300"
                title={currentRevision.note ?? undefined}
              >
                rev {currentRevision.rev} · {currentRevision.author}
                {currentRevision.note ? ` — ${currentRevision.note}` : ''}
              </span>
            ) : null
          }
        >
          Segments
        </SectionTitle>
        {segments.isLoading ? (
          <Loading />
        ) : segments.isError ? (
          <ErrorNote error={segments.error} />
        ) : (segments.data?.segments ?? []).length === 0 ? (
          <Empty>No segments yet — run a diarize or transcribe preset.</Empty>
        ) : (
          <div className="card max-h-96 overflow-auto">
            <table className="w-full border-collapse text-sm">
              <thead className="sticky top-0 bg-panel">
                <tr>
                  <th scope="col" className="th">Start</th>
                  <th scope="col" className="th">End</th>
                  <th scope="col" className="th">Speaker</th>
                  <th scope="col" className="th">Text</th>
                  <th scope="col" className="th">Conf</th>
                  <th scope="col" className="th">Source</th>
                </tr>
              </thead>
              <tbody>
                {(segments.data?.segments ?? []).map((s) => (
                  <tr key={s.id} className="hover:bg-panel2/60">
                    <td className="td font-mono text-xs whitespace-nowrap text-zinc-400 tabular-nums">
                      {msToClock(s.start_ms, true)}
                    </td>
                    <td className="td font-mono text-xs whitespace-nowrap text-zinc-400 tabular-nums">
                      {msToClock(s.end_ms, true)}
                    </td>
                    <td className="td">
                      <SpeakerChip label={s.speaker_label} color={s.speaker_color} />
                    </td>
                    <td className="td max-w-md text-zinc-300">
                      {s.text ?? <span className="text-zinc-600">–</span>}
                    </td>
                    <td className="td whitespace-nowrap text-zinc-500 tabular-nums">
                      {s.confidence != null ? `${Math.round(s.confidence * 100)}%` : '–'}
                    </td>
                    <td className="td text-xs text-zinc-600">{s.source}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* revisions */}
      <section className="mb-6">
        <SectionTitle>Revisions</SectionTitle>
        {restore.isError ? (
          <div className="mb-3">
            <ErrorNote error={restore.error} />
          </div>
        ) : null}
        {revisions.isLoading ? (
          <Loading />
        ) : revisions.isError ? (
          <ErrorNote error={revisions.error} />
        ) : (revisions.data ?? []).length === 0 ? (
          <Empty>No revisions yet.</Empty>
        ) : (
          <div className="card">
            <ul className="divide-y divide-edge/60">
              {(revisions.data ?? []).map((r) => {
                const isCurrent = r.id === m.current_revision_id
                return (
                  <li key={r.id} className="flex items-center gap-3 px-4 py-2">
                    <span className="mono w-14 shrink-0">rev {r.rev}</span>
                    <span className="w-32 shrink-0 truncate text-sm text-zinc-400">{r.author}</span>
                    <span className="min-w-0 flex-1 truncate text-sm text-zinc-500">
                      {r.note || '—'}
                    </span>
                    <span className="shrink-0 text-xs whitespace-nowrap text-zinc-600">
                      {formatDate(r.created_at)}
                    </span>
                    {isCurrent ? (
                      <span className="shrink-0 rounded-full border border-emerald-400/25 bg-emerald-400/10 px-2 py-0.5 text-[11px] text-emerald-300">
                        current
                      </span>
                    ) : (
                      <button
                        type="button"
                        className="btn shrink-0"
                        disabled={restore.isPending}
                        onClick={() => restore.mutate(r.rev)}
                      >
                        Restore
                      </button>
                    )}
                  </li>
                )
              })}
            </ul>
          </div>
        )}
      </section>
      </div> : null}

      {activeTab === 'voice' ? <div role="tabpanel" id="media-panel-voice" aria-labelledby="media-tab-voice">
      {/* renders */}
      <section className="mb-10">
        <SectionTitle>Voice replacement renders</SectionTitle>
        <ReplaceVoiceForm
          mediaId={m.id}
          projectId={m.project_id}
          speakers={mediaSpeakers}
          profiles={profiles.data ?? []}
        />
        {m.assets.some((a) => a.kind === 'clone_mix') ? <AbCompare mediaId={m.id} /> : null}
        {renders.isLoading ? (
          <Loading />
        ) : renders.isError ? (
          <ErrorNote error={renders.error} />
        ) : (renders.data ?? []).length === 0 ? (
          <Empty>No renders yet — choose a speaker and voice profile above to create one.</Empty>
        ) : (
          <div className="card overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr>
                  <th scope="col" className="th">Render</th>
                  <th scope="col" className="th">Status</th>
                  <th scope="col" className="th">Target speaker</th>
                  <th scope="col" className="th">Voice profile</th>
                  <th scope="col" className="th">Created</th>
                  <th scope="col" className="th"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {(renders.data ?? []).map((r) => (
                  <tr key={r.id} className="hover:bg-panel2/60">
                    <td className="td">
                      <span className="mono">{shortId(r.id)}</span>
                    </td>
                    <td className="td">
                      <StatusChip status={r.status} title={r.error ?? undefined} />
                    </td>
                    <td className="td">
                      {(() => {
                        const sp = speakerById.get(r.target_speaker_id)
                        return sp ? (
                          <SpeakerChip label={sp.label} color={sp.color} />
                        ) : (
                          <span className="mono">{shortId(r.target_speaker_id)}</span>
                        )
                      })()}
                    </td>
                    <td className="td text-zinc-300">
                      {profileById.get(r.voice_profile_id)?.name ?? (
                        <span className="mono">{shortId(r.voice_profile_id)}</span>
                      )}
                    </td>
                    <td className="td whitespace-nowrap text-zinc-500">{formatDate(r.created_at)}</td>
                    <td className="td text-right">
                      {r.status === 'succeeded' ? (
                        <span className="flex justify-end gap-1.5">
                          <button
                            type="button"
                            className="btn"
                            onClick={() => setQaFor((prev) => (prev === r.id ? null : r.id))}
                          >
                            QA
                          </button>
                          <a className="btn btn-accent" href={audioUrl(m.id, 'clone_mix')} download>
                            Download mix
                          </a>
                        </span>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {(() => {
          const r = (renders.data ?? []).find((x) => x.id === qaFor)
          const asset = r ? m.assets.find((a) => a.id === r.output_asset_id) : undefined
          return r && asset ? <RenderQaCard mediaId={m.id} render={r} asset={asset} /> : null
        })()}

      </section>
      </div> : null}
    </div>
  )
}
