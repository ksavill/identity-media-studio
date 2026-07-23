// Typed API surface for the Studio V4 backend (REST, base /api/v1, JSON).

export const API_BASE = '/api/v1'

let sessionExpired = false
const sessionListeners = new Set<() => void>()

export function getSessionExpired(): boolean {
  return sessionExpired
}

export function subscribeSessionState(listener: () => void): () => void {
  sessionListeners.add(listener)
  return () => sessionListeners.delete(listener)
}

export function restoreSession(): void {
  if (!sessionExpired) return
  sessionExpired = false
  sessionListeners.forEach((listener) => listener())
}

function expireSession(): void {
  if (sessionExpired) return
  sessionExpired = true
  sessionListeners.forEach((listener) => listener())
}

// ---------- Types ----------

export type UserRole = 'admin' | 'member'

export interface UserOut {
  id: string
  email: string
  role: UserRole
  is_active: boolean
  must_change_password: boolean
  last_login_at: string | null
  created_at: string
}

export interface LoginOut {
  access_token: string
  token_type: 'bearer'
  expires_in: number
  user: UserOut
}

export interface RealtimeTokenOut {
  token: string
  expires_in: number
}

export type ApiTokenScope = 'projects:read' | 'projects:write' | 'processing:write'

export interface ApiTokenOut {
  id: string
  name: string
  token_prefix: string
  scopes: ApiTokenScope[]
  expires_at: string | null
  last_used_at: string | null
  revoked_at: string | null
  created_at: string
}

export interface ApiTokenCreated extends ApiTokenOut {
  token: string
}

export interface ProjectOut {
  id: string
  name: string
  description: string | null
  settings: Record<string, unknown>
  created_at?: string
}

export interface ProjectPipelineSettings {
  isolate_vocals: boolean
  transcribe: boolean
  speaker_count: number | null
  language: string | null
}

export type MediaStatus = 'uploaded' | 'ingesting' | 'ready' | 'error'

export type TranscriptionStatus = 'none' | 'queued' | 'running' | 'partial' | 'complete' | 'failed'

export interface TranscriptionSummary {
  status: TranscriptionStatus
  mode: 'single_blob' | 'speaker_aligned' | null
  segment_count: number
  text_segment_count: number
  revision_id: string | null
  latest_job_id: string | null
  error: string | null
}

export interface MediaOut {
  id: string
  project_id: string
  display_name: string
  sha256: string
  size_bytes: number
  duration_ms: number | null
  status: MediaStatus
  error: string | null
  current_revision_id: string | null
  has_diarization: boolean
  transcription: TranscriptionSummary
  created_at: string
}

export type AssetKind =
  | 'source'
  | 'master_wav'
  | 'proxy_wav'
  | 'peaks'
  | 'vocal_stem'
  | 'instrumental_stem'
  | 'transcript'
  | 'export_bundle'
  | 'clone_mix'
  | 'voice_reference'
  | 'voice_model'
  | 'voice_lab_source'
  | 'voice_lab_output'

export interface AssetOut {
  id: string
  kind: AssetKind
  uri: string
  sha256: string
  size_bytes: number
  engine_id: string | null
  engine_version: string | null
  meta: Record<string, unknown>
  created_at: string
}

export interface MediaDetailOut extends MediaOut {
  assets: AssetOut[]
}

export interface UploadSessionOut {
  id: string
  project_id: string
  display_name: string
  filename: string
  content_type: string
  size_bytes: number
  source_size_bytes: number
  uploaded_bytes: number
  chunk_size: number
  keep_video: boolean
  client_audio_extracted: boolean
}

export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'canceled'

export interface JobOut {
  id: string
  type: string
  status: JobStatus
  lane: string
  /** 0..1 */
  progress: number
  progress_message: string | null
  error: string | null
  error_code: string | null
  error_remediation: string | null
  error_is_transient: boolean | null
  attempts: number
  max_attempts: number
  can_retry: boolean
  retry_unavailable_reason: string | null
  project_id: string | null
  media_file_id: string | null
  queued_at: string
  started_at: string | null
  heartbeat_at: string | null
  finished_at: string | null
  resolved_at: string | null
  resolution: 'retried' | 'superseded' | 'dismissed' | null
  resolved_by_job_id: string | null
  retry_of_job_id: string | null
}

export interface RevisionOut {
  id: string
  rev: number
  author: string
  note: string | null
  has_diarization: boolean
  has_transcription: boolean
  transcription_mode: 'single_blob' | 'speaker_aligned' | null
  created_at: string
}

export interface SegmentOut {
  id: string
  start_ms: number
  end_ms: number
  confidence: number | null
  source: string
  text: string | null
  speaker_id: string | null
  speaker_label: string | null
  speaker_color: string | null
}

export interface SegmentsResponse {
  revision: RevisionOut | null
  segments: SegmentOut[]
}

export interface SegmentIn {
  start_ms: number
  end_ms: number
  speaker_label: string
  text?: string
  confidence?: number
}

export interface SpeakerOut {
  id: string
  project_id: string
  media_file_id: string | null
  media_name: string | null
  label: string
  color: string | null
  notes: string | null
  global_speaker_id: string | null
}

export interface VoiceProfileBrief {
  id: string
  name: string
  status: VoiceProfileStatus
  engine_id: string | null
}

export interface GlobalSpeakerOut {
  id: string
  name: string
  notes: string | null
  embedding_model_id: string | null
  sample_seconds: number
  color: string | null
  file_count: number
  project_count: number
  segment_count: number
  speech_ms: number
  voice_profiles: VoiceProfileBrief[]
}

/** A representative slice of speech, playable from the media proxy audio. */
export interface SpeakerSampleOut {
  media_file_id: string
  start_ms: number
  end_ms: number
  speaker_label: string | null
  media_name: string | null
}

export interface SimilarSpeakerOut {
  id: string
  name: string
  sample_seconds: number
  distance: number
}

export interface SpeakerStatsOut {
  speaker_id: string
  segment_count: number
  speech_ms: number
  file_count: number
}

export interface SpeakerSegmentOut {
  id: string
  media_file_id: string
  media_name: string
  start_ms: number
  end_ms: number
  text: string | null
  confidence: number | null
}

export interface SpeakerCandidateOut {
  global_speaker_id: string
  name: string
  sample_seconds: number
  distance: number
}

export interface WorkspaceProjectOverview {
  id: string
  name: string
  description: string
  created_at: string
  media_count: number
  ready_count: number
  total_duration_ms: number
  last_media_at: string | null
  speaker_count: number
  unmatched_speakers: number
}

export interface WorkspaceOverviewOut {
  projects: WorkspaceProjectOverview[]
  attention: {
    failed_jobs: number
    running_jobs: number
    unmatched_speakers: number
    enrolling_profiles: { id: string; name: string }[]
    global_speakers: number
    ready_profiles: number
  }
}

export interface GlobalSpeakerAppearance {
  media_file_id: string
  media_name: string
  project_id: string
  project_name: string
  speaker_id: string
  speaker_label: string
  segments: number
  speech_ms: number
}

export interface PeaksLevel {
  spb: number
  min: number[]
  max: number[]
}

export interface PeaksData {
  version: number
  sample_rate: number
  frames: number
  duration_ms: number
  levels: PeaksLevel[]
}

export type EngineTask =
  | 'separation'
  | 'diarization'
  | 'asr'
  | 'diarize_transcribe'
  | 'embedding'
  | 'vc'
  | 'tts'

export interface EngineOut {
  id: string
  task: EngineTask
  display_name: string
  description: string | null
  local: boolean
  available: boolean
  reason: string | null
  guidance: string[]
  is_default: boolean
}

export interface SettingEntry {
  configured: boolean
  value: string | null
  source: 'db' | 'env' | null
  secret: boolean
}

export type SettingsMap = Record<string, SettingEntry>

export type ConsentType = 'self' | 'written_consent' | 'owned_content'
export type VoiceProfileStatus = 'enrolling' | 'ready' | 'disabled'

export interface VoiceProfileOut {
  id: string
  name: string
  description: string | null
  status: VoiceProfileStatus
  engine_id: string | null
  global_speaker_id: string | null
  consent_type: ConsentType
  consent_reference: string
  consent_attested_by: string
  consent_attested_at: string | null
  created_at: string
}

export interface VoiceProfileCreate {
  name: string
  description: string
  consent: {
    type: ConsentType
    reference: string
    attested_by: string
  }
}

export interface RvcRuntimeOut {
  installed: boolean
  kind: string
  runtime_version: string
  missing: string[]
}

export interface RvcStatusOut {
  runtime: RvcRuntimeOut
  realtime_ready: boolean
  offline_ready: boolean
}

export type RenderStatus = 'pending' | 'running' | 'succeeded' | 'failed'

export interface RenderWithContextOut extends RenderOut {
  media_name: string | null
  project_id: string | null
  project_name: string | null
}

export interface RenderOut {
  id: string
  media_file_id: string
  revision_id: string
  target_speaker_id: string
  voice_profile_id: string
  engine_id: string | null
  status: RenderStatus
  error: string | null
  output_asset_id: string | null
  params: Record<string, unknown>
  created_at: string
}

export type VoiceLabMode = 'upload' | 'script'

export interface VoiceLabRenderOut {
  id: string
  mode: VoiceLabMode
  display_name: string
  voice_profile_id: string
  job_id: string | null
  source_asset_id: string | null
  output_asset_id: string | null
  engine_id: string | null
  params: Record<string, unknown>
  status: RenderStatus
  error: string | null
  created_at: string
  job: JobOut | null
}

export interface VoiceLabStatusOut {
  openai_configured: boolean
  rvc_runtime_installed: boolean
  ready_rvc_profiles: number
  tts_model: string
  tts_voices: string[]
}

export interface VoiceLabVoicePreviewOut {
  voice: string
  model: string
  revision: string
  cached: boolean
}

export interface OpenAiProviderStatusOut {
  configured: boolean
  source: 'db' | 'env' | null
  model: string
  reachable: boolean | null
  detail: string
}

export interface HealthOut {
  status: string
  version: string
  event_loop_lag_ms: number
  db_pool_checked_out: number
  db_pool_capacity: number
}

/** Media-level processing presets accepted by POST /media/{id}/process */
export type MediaPreset =
  | 'run_pipeline'
  | 'isolate'
  | 'diarize'
  | 'isolate_diarize'
  | 'transcribe'
  | 'diarize_transcribe'
  | 'export_speakers'

// ---------- Fetch wrapper ----------

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const isLogin = path === '/auth/login'
  const allowedWhileExpired = isLogin || path === '/auth/logout' || path === '/health'
  if (sessionExpired && !allowedWhileExpired) {
    throw new ApiError(401, '401: Your session expired. Sign in to continue.')
  }
  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}`, { credentials: 'same-origin', ...init })
  } catch {
    throw new ApiError(0, 'Network error: cannot reach the API')
  }
  const text = await res.text()
  if (!res.ok) {
    let detail = text || res.statusText
    try {
      const body = JSON.parse(text)
      if (typeof body?.detail === 'string') detail = body.detail
      else if (body?.detail !== undefined) detail = JSON.stringify(body.detail)
      else if (typeof body?.message === 'string') detail = body.message
    } catch {
      // keep raw text
    }
    if (res.status === 401 && !isLogin) expireSession()
    throw new ApiError(res.status, `${res.status}: ${detail}`)
  }
  if (isLogin) restoreSession()
  if (!text) return undefined as unknown as T
  return JSON.parse(text) as T
}

export const api = {
  get: <T>(path: string) => request<T>(path),

  post: <T>(path: string, body?: unknown) =>
    request<T>(path, {
      method: 'POST',
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    }),

  put: <T>(path: string, body: unknown) =>
    request<T>(path, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),

  patch: <T>(path: string, body: unknown) =>
    request<T>(path, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),

  del: <T>(path: string) => request<T>(path, { method: 'DELETE' }),

  /** multipart upload — field name `file`, plus optional scalar form fields */
  upload: <T>(
    path: string,
    file: File,
    fields: Record<string, string | number | boolean> = {},
  ) => {
    const fd = new FormData()
    fd.append('file', file)
    for (const [name, value] of Object.entries(fields)) fd.append(name, String(value))
    return request<T>(path, { method: 'POST', body: fd })
  },

  postForm: <T>(path: string, body: FormData) =>
    request<T>(path, { method: 'POST', body }),

  putChunk: <T>(path: string, chunk: Blob, offset: number) =>
    request<T>(`${path}?offset=${offset}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: chunk,
    }),
}

/** Streaming/download URL for a media asset kind. */
export function audioUrl(mediaId: string, kind: AssetKind | string): string {
  return `${API_BASE}/media/${mediaId}/audio?kind=${encodeURIComponent(kind)}`
}

export function transcriptExportUrl(
  mediaId: string,
  format: 'json' | 'csv' | 'txt' | 'srt' | 'vtt' = 'json',
): string {
  return `${API_BASE}/media/${mediaId}/transcript?format=${format}`
}

export function speakerAudioExportUrl(speakerId: string, segmentId?: string): string {
  const segment = segmentId ? `/segments/${segmentId}` : ''
  return `${API_BASE}/speakers/${speakerId}${segment}/audio`
}

export function voiceLabAudioUrl(
  renderId: string,
  kind: 'source' | 'output',
  download = false,
): string {
  const suffix = download ? '&download=true' : ''
  return `${API_BASE}/voice-lab/renders/${renderId}/audio?kind=${kind}${suffix}`
}

export function voiceLabVoicePreviewUrl(voice: string, revision: string): string {
  return `${API_BASE}/voice-lab/voices/${encodeURIComponent(voice)}/preview?v=${encodeURIComponent(revision)}`
}

/** Asset kinds servable through GET /media/{id}/audio?kind= */
export const DOWNLOADABLE_KINDS: ReadonlySet<string> = new Set([
  'proxy_wav',
  'master_wav',
  'vocal_stem',
  'instrumental_stem',
  'clone_mix',
  'export_bundle',
  'transcript',
  'peaks',
])
