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

export interface UserSessionOut {
  id: string
  user_id: string
  user_email: string
  user_agent: string
  network_hash: string
  created_at: string
  last_seen_at: string
  expires_at: string
  revoked_at: string | null
  revoke_reason: string | null
  status: 'active' | 'revoked' | 'expired'
  current: boolean
}

export type NotificationEventType =
  | 'review_assignment'
  | 'review_mention'
  | 'review_comment'
  | 'review_status'
  | 'due_reminder'

export interface NotificationPreferenceOut {
  in_app_enabled: boolean
  email_enabled: boolean
  slack_enabled: boolean
  teams_enabled: boolean
  event_types: NotificationEventType[]
  email_mode: 'immediate' | 'daily'
  timezone: string
  digest_hour: number
  mute_own_actions: boolean
  email_transport: 'disabled' | 'smtp'
  email_transport_configured: boolean
  updated_at: string | null
}

export interface NotificationOut {
  id: string
  project_id: string | null
  event_type: NotificationEventType
  actor: string
  title: string
  body: string
  link_path: string
  entity_type: string
  entity_id: string
  payload: Record<string, unknown>
  read_at: string | null
  created_at: string
  email_delivery_status: 'pending' | 'sending' | 'sent' | 'failed' | 'canceled' | null
  channel_delivery_statuses: Partial<Record<
    NotificationChannelPlatform,
    'pending' | 'delivering' | 'delivered' | 'failed' | 'canceled'
  >>
}

export interface NotificationListOut {
  items: NotificationOut[]
  unread_count: number
}

export interface NotificationStatusOut {
  email_transport: 'disabled' | 'smtp'
  email_transport_configured: boolean
  pending_email_count: number
  failed_email_count: number
  pending_channel_count: number
  failed_channel_count: number
}

export type NotificationChannelPlatform = 'slack' | 'teams'

export interface NotificationChannelEndpointOut {
  platform: NotificationChannelPlatform
  configured: boolean
  is_active: boolean
  host: string | null
  secret_version: number | null
  last_delivery_at: string | null
  last_error: string
  updated_at: string | null
}

export type PresenceSurface = 'editor' | 'review'
export type PresenceState = 'viewing' | 'editing' | 'reviewing'

export interface PresenceParticipantOut {
  user_id: string
  email: string
  surface: PresenceSurface
  context_id: string | null
  state: PresenceState
  tab_count: number
  current: boolean
  started_at: string
  last_seen_at: string
  expires_at: string
}

export interface PresenceListOut {
  items: PresenceParticipantOut[]
  lease_seconds: number
}

export type ApiTokenScope =
  | 'projects:read'
  | 'projects:write'
  | 'media:read'
  | 'media:write'
  | 'processing:write'
  | 'rendering:write'
  | 'identities:read'
  | 'identities:review'
  | 'identities:admin'
  | 'audit:read'
  | 'audit:admin'
  | 'storage:read'
  | 'storage:admin'
  | 'models:read'
  | 'models:admin'
  | 'automation:read'
  | 'automation:write'

export interface ApiTokenOut {
  id: string
  name: string
  token_prefix: string
  scopes: ApiTokenScope[]
  expires_at: string | null
  last_used_at: string | null
  revoked_at: string | null
  created_at: string
  created_by_id: string | null
  service_account_id: string | null
}

export interface ApiTokenCreated extends ApiTokenOut {
  token: string
}

export interface ServiceAccountOut {
  id: string
  name: string
  slug: string
  description: string
  role: 'admin' | 'member'
  is_active: boolean
  created_by_id: string
  last_used_at: string | null
  created_at: string
  updated_at: string
}

export type WebhookEventType =
  | '*'
  | 'asset'
  | 'delivery'
  | 'face_replacement'
  | 'identity'
  | 'job'
  | 'media'
  | 'render'
  | 'review'
  | 'revision'
  | 'speakers'
  | 'timeline'
  | 'voice_lab'
  | 'workflow'

export interface WebhookEndpointOut {
  id: string
  name: string
  url: string
  event_types: WebhookEventType[]
  is_active: boolean
  secret_version: number
  created_by: string
  last_delivery_at: string | null
  created_at: string
  updated_at: string
}

export interface WebhookEndpointCreated extends WebhookEndpointOut {
  secret: string
}

export interface WebhookDeliveryOut {
  id: string
  event_id: string
  endpoint_id: string
  event_type: string
  payload: Record<string, unknown>
  status: 'pending' | 'delivering' | 'delivered' | 'failed'
  attempts: number
  next_attempt_at: string
  last_attempt_at: string | null
  response_status: number | null
  response_body: string
  error: string
  replay_of_id: string | null
  created_at: string
  updated_at: string
}

export type WorkflowAction = 'process_media' | 'process_project'

export type WorkflowMediaPreset =
  | 'isolate'
  | 'diarize'
  | 'transcribe'
  | 'diarize_transcribe'
  | 'denoise_audio'
  | 'dereverb_audio'
  | 'declip_audio'
  | 'remove_audio_hum'
  | 'cleanup_dialogue'
  | 'restore_audio'
  | 'normalize_podcast'
  | 'normalize_streaming'
  | 'normalize_broadcast'
  | 'normalize_dialogue'
  | 'analyze_audio_events'
  | 'analyze_transcript_safety'
  | 'translate_transcript'
  | 'export_speakers'
  | 'analyze_faces'
  | 'analyze_video_faces'

export type WorkflowProjectPreset = 'match_speakers'

export interface WorkflowStepDefinition {
  key: string
  name: string
  action: WorkflowAction
  preset: WorkflowMediaPreset | WorkflowProjectPreset
  params: Record<string, unknown>
  continue_on_error: boolean
}

export interface WorkflowRecipeOut {
  id: string
  project_id: string
  name: string
  description: string
  version: number
  steps: WorkflowStepDefinition[]
  is_active: boolean
  created_by: string
  created_at: string
  updated_at: string
}

export interface WorkflowScheduleOut {
  id: string
  recipe_id: string
  name: string
  cron_expression: string
  timezone: string
  target_media_id: string | null
  is_active: boolean
  next_run_at: string | null
  last_run_at: string | null
  last_status: string | null
  last_error: string
  consecutive_failures: number
  created_by: string
  created_at: string
  updated_at: string
}

export interface WorkflowRunStepOut {
  id: string
  run_id: string
  step_order: number
  step_key: string
  name: string
  action: WorkflowAction
  preset: string
  parameters: Record<string, unknown>
  continue_on_error: boolean
  status: 'pending' | 'running' | 'succeeded' | 'failed' | 'canceled'
  job_id: string | null
  started_at: string | null
  finished_at: string | null
  error: string
  created_at: string
  updated_at: string
}

export interface WorkflowRunOut {
  id: string
  recipe_id: string | null
  schedule_id: string | null
  project_id: string
  media_file_id: string | null
  trigger: 'manual' | 'scheduled' | 'retry'
  status:
    | 'queued'
    | 'running'
    | 'succeeded'
    | 'completed_with_errors'
    | 'failed'
    | 'canceled'
  recipe_snapshot: Record<string, unknown>
  created_by: string
  scheduled_for: string | null
  started_at: string | null
  finished_at: string | null
  error: string
  created_at: string
  updated_at: string
  steps: WorkflowRunStepOut[]
}

export interface ProjectOut {
  id: string
  name: string
  description: string | null
  settings: Record<string, unknown>
  created_at?: string
}

export interface ProjectDeduplicationSettings {
  visibility: 'project_only' | 'administrators' | 'workspace'
}

export interface MediaImportConflictOut {
  id: string
  project_id: string
  existing_media_id: string | null
  existing_media_name: string | null
  result_media_id: string | null
  type: 'exact_duplicate' | 'filename_collision'
  status: 'pending' | 'resolved'
  source_name: string
  source_path_digest: string
  incoming_sha256: string
  incoming_size_bytes: number
  sidecars: Array<{ filename?: string; sha256?: string; size_bytes?: number }>
  import_options: Record<string, unknown>
  detected_by: string
  resolution: 'keep_existing' | 'import_new' | 'attach_sidecars' | null
  resolution_note: string
  resolved_by: string | null
  resolved_at: string | null
  allowed_resolutions: Array<'keep_existing' | 'import_new' | 'attach_sidecars'>
  created_at: string
  updated_at: string
}

export interface ProjectPipelineSettings {
  isolate_vocals: boolean
  detect_overlaps: boolean
  channel_mode: 'auto' | 'mixdown' | 'per_channel'
  transcribe: boolean
  force_alignment: boolean
  speaker_count: number | null
  language: string | null
}

export interface ProjectProcessingQuotaOut {
  max_active_submissions: number | null
  max_daily_submissions: number | null
  effective_max_active_submissions: number
  effective_max_daily_submissions: number
  active_submissions: number
  daily_submissions: number
  daily_reset_at: string
}

export type ProjectTemplateId =
  | 'general_media'
  | 'interview'
  | 'podcast'
  | 'archive'
  | 'casting'
  | 'localization'
  | 'brand_talent'

export interface ProjectTemplateOut {
  id: ProjectTemplateId
  version: number
  name: string
  description: string
  recommended_media: string[]
  pipeline: ProjectPipelineSettings
  workflow_name: string | null
  workflow_description: string
  workflow_steps: WorkflowStepDefinition[]
  review_focus: string[]
  output_intents: string[]
}

export interface SequenceRenderPresetOut {
  id: string
  label: string
  category: 'master' | 'review' | 'web' | 'archive' | 'social' | 'proxy' | 'audio'
  description: string
  output_kind: 'video' | 'audio'
  width: number | null
  height: number | null
  extension: string
  content_type: string
  video_codec: string
  audio_codec: string
}

export type MediaStatus = 'uploaded' | 'ingesting' | 'ready' | 'error'

export type CaptureKind =
  | 'podcast'
  | 'meeting'
  | 'interview'
  | 'camera'
  | 'screen'
  | 'voice_note'

export type CaptureStatus =
  | 'draft'
  | 'recording'
  | 'paused'
  | 'stopped'
  | 'uploading'
  | 'completed'
  | 'failed'
  | 'abandoned'

export interface CaptureParticipant {
  display_name: string
  role: string
}

export interface CaptureSessionOut {
  id: string
  project_id: string
  media_file_id: string | null
  title: string
  kind: CaptureKind
  status: CaptureStatus
  participants: CaptureParticipant[]
  sources: {
    microphone: boolean
    camera: boolean
    display: boolean
    system_audio: boolean
  }
  capture_settings: {
    audio_quality: 'speech' | 'standard' | 'high'
    video_quality: '720p' | '1080p'
    echo_cancellation: boolean
    noise_suppression: boolean
    auto_gain_control: boolean
  }
  client_info: Record<string, unknown>
  stats: Record<string, unknown>
  created_by: string
  version: number
  started_at: string | null
  stopped_at: string | null
  completed_at: string | null
  created_at: string
  updated_at: string
}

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
  original_filename: string
  kind: 'unknown' | 'audio' | 'image' | 'video' | 'compound'
  mime_type: string | null
  sha256: string
  size_bytes: number
  duration_ms: number | null
  captured_at: string | null
  orientation: number | null
  gps: Record<string, unknown>
  source_metadata: Record<string, unknown>
  privacy_mode: 'preserve' | 'strip_sensitive' | 'strip_all'
  tags: string[]
  favorite: boolean
  external_ids: Record<string, unknown>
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
  | 'audio_channel'
  | 'restored_audio'
  | 'normalized_audio'
  | 'audio_event_analysis'
  | 'transcript_safety_analysis'
  | 'redacted_transcript'
  | 'translated_transcript'
  | 'dubbed_audio'
  | 'dubbed_media'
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
  | 'caption_source'
  | 'metadata_sidecar'
  | 'photo_preview'
  | 'thumbnail'
  | 'identity_crop'
  | 'photo_analysis'
  | 'photo_redaction'
  | 'video_proxy'
  | 'hls_playlist'
  | 'hls_segment'
  | 'poster_frame'
  | 'filmstrip'
  | 'video_thumbnail'
  | 'keyframe_index'
  | 'scene_index'
  | 'video_analysis'
  | 'sequence_render'
  | 'appearance_reel'
  | 'face_replacement_output'
  | 'face_replacement_preview'
  | 'video_redaction'
  | 'review_proxy'

export interface AssetOut {
  id: string
  kind: AssetKind
  uri: string
  storage_backend: string
  encrypted: boolean
  encryption_key_id: string | null
  integrity_status: 'pending' | 'verified' | 'missing' | 'corrupt'
  last_verified_at: string | null
  sha256: string
  size_bytes: number
  engine_id: string | null
  engine_version: string | null
  meta: Record<string, unknown>
  created_at: string
}

export interface SyntheticAudioDetectionOut {
  schema: 'identity-media-studio.synthetic-audio-detection.v1'
  scheme: string
  status:
    | 'verified'
    | 'signal_detected_invalid_claim'
    | 'declared_marker_missing'
    | 'invalid_claim'
    | 'signal_detected_unclaimed'
    | 'no_marker'
  studio_scheme_only: boolean
  declared: boolean
  claim_valid: boolean | null
  signal_detected: boolean
  confidence: number
  correlation: number
  z_score: number
  phase: number | null
  analysis_frames: number
  sample_rate: number
  channels: number
  reason: string | null
  watermark_id: string | null
  disclosure: string | null
  limitations: string[]
  asset_id: string
  asset_sha256: string
  integrity_verified: boolean
}

export interface MediaDetailOut extends MediaOut {
  assets: AssetOut[]
  streams: MediaStreamOut[]
  renditions: MediaRenditionOut[]
}

export interface ExternalReviewLinkOut {
  id: string
  project_id: string
  source_asset_id: string
  review_asset_id: string
  token_prefix: string
  label: string
  created_by: string
  expires_at: string
  max_views: number
  view_count: number
  revoked_at: string | null
  revoked_by: string | null
  revocation_reason: string
  created_at: string
  updated_at: string
}

export interface ExternalReviewLinkCreated {
  link: ExternalReviewLinkOut
  url_path: string
}

export interface MediaStreamOut {
  id: string
  media_file_id: string
  asset_id: string | null
  stream_index: number
  type: 'audio' | 'video' | 'caption' | 'data' | 'metadata' | 'timecode'
  codec: string | null
  language: string | null
  duration_ms: number | null
  time_base_num: number | null
  time_base_den: number | null
  frame_rate_num: number | null
  frame_rate_den: number | null
  width: number | null
  height: number | null
  sample_rate: number | null
  channels: number | null
  color_space: string | null
  metadata_json: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface NormalizedMediaRegion {
  shape: 'rectangle'
  x: number
  y: number
  width: number
  height: number
  label: string | null
}

export interface ReviewThreadOut {
  id: string
  project_id: string
  media_file_id: string | null
  sequence_id: string | null
  identity_id: string | null
  subject_type: string
  subject_id: string | null
  title: string
  description: string
  state: 'draft' | 'needs_review' | 'reviewed' | 'rejected' | 'published'
  assigned_to: string | null
  due_at: string | null
  start_ms: number | null
  end_ms: number | null
  region: NormalizedMediaRegion | null
  created_by: string
  version: number
  meta: Record<string, unknown>
  created_at: string
  updated_at: string
  comment_count: number
  activity_count: number
}

export interface MediaCollectionOut {
  id: string
  project_id: string | null
  name: string
  description: string
  kind: 'manual' | 'smart'
  query: Record<string, unknown>
  created_by: string
  created_at: string
  updated_at: string
  item_count: number
}

export interface MediaContactSheetOut {
  collection: MediaCollectionOut
  items: Array<{
    media: MediaOut
    preview_asset_id: string | null
  }>
}

export interface TimelineEffect {
  type: 'transform' | 'crop' | 'opacity' | 'speed' | 'blur' | 'pixelate' | 'volume' | 'pan' | 'fade' | 'title' | 'speech_mute'
  parameters: Record<string, unknown>
  enabled: boolean
}

export interface TimelineTransition {
  type: 'cut' | 'dissolve' | 'dip_to_black' | 'audio_crossfade'
  duration_ms: number
}

export interface TimelineClip {
  id: string
  media_file_id: string
  asset_id: string | null
  name: string
  source_start_frame?: number | null
  source_end_frame?: number | null
  timeline_start_frame?: number | null
  /** @deprecated Timeline schema v1 compatibility. */
  source_start_ms?: number | null
  /** @deprecated Timeline schema v1 compatibility. */
  source_end_ms?: number | null
  /** @deprecated Timeline schema v1 compatibility. */
  timeline_start_ms?: number | null
  enabled: boolean
  effects: TimelineEffect[]
  transition_in: TimelineTransition
  transition_out: TimelineTransition
  metadata: Record<string, unknown>
}

export interface TimelineTrack {
  id: string
  kind: 'video' | 'audio' | 'caption' | 'overlay' | 'automation'
  name: string
  order: number
  muted: boolean
  locked: boolean
  clips: TimelineClip[]
  automation: Record<string, unknown>[]
}

export interface TimelineCaption {
  id: string
  start_frame: number
  end_frame: number
  text: string
  language: string | null
  speaker_identity_id: string | null
  position: 'bottom' | 'top'
  metadata: Record<string, unknown>
}

export interface TimelineChapter {
  id: string
  start_frame: number
  end_frame: number
  title: string
  description: string
  metadata: Record<string, unknown>
}

export interface TimelineSnapshot {
  schema_version: 1 | 2
  frame_rate_num?: number | null
  frame_rate_den?: number | null
  tracks: TimelineTrack[]
  markers: Record<string, unknown>[]
  captions: TimelineCaption[]
  chapters: TimelineChapter[]
  comments: Record<string, unknown>[]
  safe_areas: Record<string, unknown>
}

export interface EditProjectOut {
  id: string
  project_id: string
  name: string
  created_by: string
  settings: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface EditSequenceOut {
  id: string
  edit_project_id: string
  name: string
  width: number
  height: number
  frame_rate_num: number
  frame_rate_den: number
  audio_sample_rate: number
  current_revision_id: string | null
  created_at: string
  updated_at: string
}

export interface TimelineRevisionOut {
  id: string
  sequence_id: string
  parent_id: string | null
  revision: number
  author: string
  note: string
  input_hash: string
  snapshot: TimelineSnapshot
  created_at: string
}

export interface TimelineRevisionSummaryOut {
  id: string
  revision: number
  author: string
  note: string
  input_hash: string
  created_at: string
}

export interface TimelineRevisionChangeOut {
  category: 'track' | 'clip' | 'caption' | 'marker' | 'comment' | 'safe_area'
  action: 'added' | 'removed' | 'modified'
  entity_id: string | null
  label: string
  fields: Record<string, { before: unknown; after: unknown }>
  track_id: string | null
  track_name: string | null
}

export interface TimelineRevisionComparisonOut {
  sequence_id: string
  base: TimelineRevisionSummaryOut
  target: TimelineRevisionSummaryOut
  change_count: number
  added: number
  removed: number
  modified: number
  categories: Record<string, number>
  changes: TimelineRevisionChangeOut[]
}

export interface EditProjectDetailOut {
  edit_project: EditProjectOut
  sequences: EditSequenceOut[]
  current_revisions: Record<string, TimelineRevisionOut | null>
  latest_render_assets: Record<string, AssetOut | null>
}

export interface MediaRenditionOut {
  id: string
  media_file_id: string
  asset_id: string
  parent_rendition_id: string | null
  role: 'original' | 'proxy' | 'thumbnail' | 'keyframe' | 'crop' | 'waveform' | 'caption' | 'analysis' | 'output'
  mime_type: string | null
  width: number | null
  height: number | null
  duration_ms: number | null
  start_ms: number | null
  end_ms: number | null
  region: Record<string, unknown>
  transform: Record<string, unknown>
  metadata_policy: 'preserve' | 'strip_sensitive' | 'strip_all'
  created_at: string
  updated_at: string
}

export type ProviderDeployment = 'local' | 'hosted' | 'custom'
export type ProviderLifecycle = 'draft' | 'evaluating' | 'active' | 'deprecated' | 'disabled'
export type RoutingMode = 'preferred' | 'ordered_fallback' | 'local_only'

export interface ProviderOperationalLimits {
  max_attempts: number
  retry_base_seconds: number
  retry_max_seconds: number
  retryable_error_codes: string[]
  circuit_failure_threshold: number
  circuit_open_seconds: number
  rate_limit_requests: number | null
  rate_limit_window_seconds: number
  daily_budget: number | null
  monthly_budget: number | null
}

export interface ModelProviderOut {
  id: string
  key: string
  name: string
  deployment: ProviderDeployment
  lifecycle: ProviderLifecycle
  capabilities: string[]
  modalities: string[]
  version: string
  checksum: string | null
  source: string
  license: string
  hardware: Record<string, unknown>
  limitations: string[]
  model_card: Record<string, unknown>
  setup_requirements: string[]
  readiness: string
  health: string
  latency_ms: number | null
  cost_per_unit: number | null
  quota: Record<string, unknown>
  operational_limits: ProviderOperationalLimits
  policy_eligibility: Record<string, unknown>
  data_locations: string[]
  enabled: boolean
  consecutive_failures: number
  circuit_open_until: string | null
  promoted_evaluation_run_id: string | null
  created_by: string
  created_at: string
  updated_at: string
}

export interface EvaluationDatasetOut {
  id: string
  key: string
  version: string
  name: string
  description: string
  capabilities: string[]
  modalities: string[]
  ground_truth_asset_id: string | null
  checksum: string | null
  source: string
  license: string
  cohorts: Record<string, unknown>
  provenance: Record<string, unknown>
  created_by: string
  created_at: string
  updated_at: string
}

export interface EvaluationRunOut {
  id: string
  provider_id: string
  dataset_id: string
  capability: string
  status: 'draft' | 'running' | 'passed' | 'failed'
  metrics: Record<string, unknown>
  cohort_metrics: Record<string, unknown>
  thresholds: Record<string, unknown>
  parameters: Record<string, unknown>
  seed: number | null
  hardware: Record<string, unknown>
  lineage: Record<string, unknown>
  human_rubric: Record<string, unknown>
  calibration: Record<string, unknown>
  adversarial_tests: Array<Record<string, unknown>>
  evidence_status: 'pending' | 'complete' | 'incomplete' | 'conformance'
  evidence_failures: string[]
  evidence_warnings: string[]
  shadow: boolean
  reviewed_by: string | null
  reviewed_at: string | null
  started_at: string | null
  finished_at: string | null
  created_by: string
  created_at: string
}

export interface EvaluationRequirementOut {
  capability: string
  required_metrics: string[]
  required_cohort_dimensions: string[]
  requires_calibration: boolean
  calibration_fields: string[]
  required_adversarial_categories: string[]
  required_human_rubric_dimensions: string[]
  minimum_human_reviewers: number
  description: string
}

export interface EvaluationComparisonOut {
  left_run_id: string
  right_run_id: string
  provider_ids: string[]
  dataset_id: string
  capability: string
  metrics: Array<{
    metric: string
    left: number | null
    right: number | null
    delta: number | null
    preferred: 'left' | 'right' | 'tie' | 'unknown'
    direction: 'higher' | 'lower' | 'unknown'
  }>
  left_cohort_metrics: Record<string, unknown>
  right_cohort_metrics: Record<string, unknown>
  left_human_rubric: Record<string, unknown>
  right_human_rubric: Record<string, unknown>
  warnings: string[]
}

export interface RoutingPolicyOut {
  id: string
  name: string
  project_id: string | null
  capability: string
  mode: RoutingMode
  preferred_provider_id: string | null
  fallback_provider_ids: string[]
  constraints: Record<string, unknown>
  active: boolean
  created_by: string
  created_at: string
  updated_at: string
}

export interface RouteDecisionOut {
  id: string
  request_id: string
  context_hash: string
  project_id: string | null
  capability: string
  routing_policy_id: string | null
  selected_provider_id: string | null
  evaluation_run_id: string | null
  mode: string
  candidates: Array<{
    provider_id: string
    provider_key: string
    eligible: boolean
    reasons: string[]
    evaluation_run_id: string | null
    latency_ms: number | null
    cost_per_unit: number | null
  }>
  reasons: string[]
  context: Record<string, unknown>
  created_at: string
}

export interface RouteSimulationOut {
  decision: RouteDecisionOut
  selected_provider: ModelProviderOut | null
}

export interface ProviderUsageOut {
  provider_key: string
  capability: string
  requests: number
  units: number
  cost: number
  average_latency_ms: number | null
  failures: number
}

export interface FaceNamingPolicyOut {
  id: string
  project_id: string
  enabled: boolean
  minimum_confidence: number
  clustering_distance: number
  created_by: string
  created_at: string
  updated_at: string
}

export interface FaceNameSuggestionOut {
  id: string
  observation_id: string
  candidate_identity_id: string
  status: 'pending' | 'applied' | 'dismissed' | 'rolled_back' | 'superseded'
  distance: number
  confidence: number
  threshold: number
  model_id: string
  model_version: string | null
  route_decision_id: string | null
  evidence: Record<string, unknown>
  reviewed_by: string | null
  reviewed_at: string | null
  rollback_reason: string
  rolled_back_at: string | null
  created_at: string
  updated_at: string
}

export interface FaceMatchMonitoringGroup {
  key: string
  label: string
  reviewed: number
  applied: number
  dismissed: number
  rolled_back: number
  proposal_dismissal_rate: number
  post_application_false_match_rate: number
}

export interface FaceMatchMonitoringOut {
  window_start: string
  window_end: string
  project_id: string | null
  total_suggestions: number
  pending: number
  reviewed: number
  applied: number
  dismissed: number
  rolled_back: number
  proposal_dismissal_rate: number
  post_application_false_match_rate: number
  alert_state: 'insufficient_data' | 'healthy' | 'warning' | 'critical'
  minimum_sample: number
  warning_rate: number
  critical_rate: number
  by_model: FaceMatchMonitoringGroup[]
  by_project: FaceMatchMonitoringGroup[]
  by_confidence: FaceMatchMonitoringGroup[]
  daily: FaceMatchMonitoringGroup[]
}

export interface PhotoFaceOut {
  observation: {
    id: string
    identity_id: string | null
    project_id: string | null
    media_file_id: string | null
    asset_id: string | null
    modality: 'photo_face' | 'video_face_track'
    status: 'active' | 'invalidated'
    source_entity_type: string | null
    source_entity_id: string | null
    start_ms: number | null
    end_ms: number | null
    region: Record<string, unknown>
    quality_score: number | null
    engine_id: string | null
    engine_version: string | null
    meta: Record<string, unknown>
    created_at: string
    updated_at: string
  }
  crop_asset_id: string | null
  assigned_identity_id: string | null
  assigned_display_name: string | null
  cluster: {
    id: string
    member_count: number
    representative_observation_id: string
    distance_to_centroid: number
    model_id: string
    model_version: string | null
    threshold: number
  } | null
  suggestions: FaceNameSuggestionOut[]
}

export interface PhotoSimilarOut {
  media: MediaOut
  relationship: 'near_duplicate' | 'burst_neighbor'
  hash_distance: number | null
  captured_delta_ms: number | null
}

export interface FaceReplacementOut {
  id: string
  project_id: string
  media_file_id: string
  source_asset_id: string
  source_observation_id: string
  source_modality: 'photo_face' | 'video_face_track'
  source_start_ms: number | null
  source_end_ms: number | null
  source_identity_id: string | null
  target_identity_id: string
  target_reference_id: string
  job_id: string | null
  output_asset_id: string | null
  preview_asset_id: string | null
  review_thread_id: string | null
  edit_sequence_id: string | null
  timeline_revision_id: string | null
  timeline_clip_id: string | null
  integrated_timeline_revision_id: string | null
  editor_integration_status: 'not_requested' | 'pending' | 'applied' | 'rebase_required'
  parent_request_id: string | null
  revision_number: number
  revision_reason: string
  status: 'ready' | 'queued' | 'running' | 'succeeded' | 'failed' | 'canceled'
  parameters: Record<string, unknown>
  use_context: Record<string, unknown>
  disclosure: string
  requested_by: string
  error: string
  created_at: string
  updated_at: string
}

export interface FaceReplacementPreviewOut {
  eligible: boolean
  input_hash: string
  source_media_file_id: string
  source_observation_id: string
  source_crop_asset_id: string | null
  source_identity_id: string | null
  source_modality: 'photo_face' | 'video_face_track'
  source_start_ms: number | null
  source_end_ms: number | null
  source_region: Record<string, unknown>
  target_identity_id: string
  target_display_name: string
  target_reference_id: string
  target_reference_asset_id: string
  provider: { id: string; version: string; media_kind: 'image' | 'video' } | null
  blockers: string[]
  warnings: string[]
  disclosure: string
  parent_request_id: string | null
  revision_number: number
  edit_sequence_id: string | null
  timeline_revision_id: string | null
  timeline_clip_id: string | null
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
  process_after_upload: boolean
  privacy_mode: 'preserve' | 'strip_sensitive' | 'strip_all'
  capture_session_id: string | null
  expires_at: string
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
  transcription_confidence: number | null
  overlap_status: 'none' | 'detected' | 'confirmed'
  overlap_confidence: number | null
  channel_index: number | null
  channel_label: string | null
  source: string
  text: string | null
  words: TranscriptWordOut[]
  speaker_id: string | null
  speaker_label: string | null
  speaker_color: string | null
}

export interface TranscriptWordOut {
  text: string
  start_ms: number
  end_ms: number
  confidence: number | null
  alignment: 'model_timestamp' | 'forced_alignment'
  engine_id: string | null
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
  overlap_status?: 'none' | 'detected' | 'confirmed'
  overlap_confidence?: number
  channel_index?: number | null
  channel_label?: string | null
}

export interface DiarizationOverlapIssueOut {
  code:
    | 'detected_overlap_needs_review'
    | 'unmarked_overlap'
    | 'same_speaker_overlap'
    | 'orphan_overlap_mark'
  segment_ids: string[]
  speaker_labels: string[]
  start_ms: number
  end_ms: number
  detail: string
}

export interface DiarizationOverlapQaOut {
  passed: boolean
  issue_count: number
  overlap_pair_count: number
  detected_pair_count: number
  confirmed_pair_count: number
  total_overlap_ms: number
  issues: DiarizationOverlapIssueOut[]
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

export type IdentityStatus = 'active' | 'archived' | 'merged'
export type IdentityScope = 'workspace' | 'project' | 'restricted' | 'private'
export type ObservationModality =
  | 'audio_speaker'
  | 'photo_face'
  | 'video_face_track'
  | 'voice_reference'
  | 'manual'
export type IdentityReferenceStatus = 'active' | 'inactive' | 'rejected'

export interface IdentityAliasOut {
  id: string
  identity_id: string
  value: string
  normalized_value: string
  kind: string
  source: string | null
  is_primary: boolean
  created_at: string
}

export interface IdentityExternalIdOut {
  id: string
  identity_id: string
  system: string
  namespace: string
  value: string
  normalized_value: string
  url: string | null
  metadata_json: Record<string, unknown>
  verified_at: string | null
  verified_by: string | null
  created_by: string
  created_at: string
  updated_at: string
}

export interface IdentityQualityOut {
  grade: 'insufficient' | 'limited' | 'good' | 'strong'
  observation_count: number
  reference_count: number
  modalities: ObservationModality[]
  project_count: number
  average_quality: number | null
  average_confirmation_confidence: number | null
  last_observed_at: string | null
}

export interface IdentityOut {
  id: string
  display_name: string
  description: string
  status: IdentityStatus
  scope: IdentityScope
  tags: string[]
  meta: Record<string, unknown>
  merged_into_id: string | null
  created_at: string
  updated_at: string
  aliases: IdentityAliasOut[]
  external_ids: IdentityExternalIdOut[]
  observation_count: number
  reference_count: number
  quality: IdentityQualityOut
}

export interface IdentityPage {
  items: IdentityOut[]
  next_cursor: string | null
}

export interface IdentityPinOut {
  id: string
  identity_id: string
  principal: string
  created_at: string
}

export interface IdentityObservationOut {
  id: string
  identity_id: string | null
  project_id: string | null
  media_file_id: string | null
  asset_id: string | null
  modality: ObservationModality
  status: 'active' | 'invalidated'
  source_entity_type: string | null
  source_entity_id: string | null
  start_ms: number | null
  end_ms: number | null
  region: Record<string, unknown>
  quality_score: number | null
  engine_id: string | null
  engine_version: string | null
  review_tags: string[]
  review_assigned_to: string | null
  meta: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface IdentityObservationSimilarityOut {
  observation: IdentityObservationOut
  distance: number
  confidence: number
  model_id: string
  model_version: string | null
  assigned_identity_id: string | null
  assigned_display_name: string | null
  media_name: string
  source_route_decision_id: string
  candidate_route_decision_id: string
  provider_id: string
  evaluation_run_id: string
  candidate_provider_id: string
  candidate_evaluation_run_id: string
}

export interface VoiceAppearanceSimilarityOut {
  speaker_id: string
  media_file_id: string
  media_name: string
  identity_id: string | null
  identity_name: string | null
  start_ms: number | null
  end_ms: number | null
  distance: number
  confidence: number
  model_id: string
  model_version: string | null
  source_route_decision_id: string
  candidate_route_decision_id: string
  provider_id: string
  evaluation_run_id: string
  candidate_provider_id: string
  candidate_evaluation_run_id: string
  speech_seconds: number
}

export interface IdentityObservationPage {
  items: IdentityObservationOut[]
  next_cursor: string | null
}

export interface VideoIdentityCorrectionOut {
  id: string
  source_observation_id: string
  project_id: string
  media_file_id: string
  previous_identity_id: string | null
  corrected_identity_id: string | null
  start_ms: number
  end_ms: number
  created_observation_ids: string[]
  status: 'applied' | 'reverted'
  reason: string
  actor: string
  reverted_by: string | null
  reverted_at: string | null
  created_at: string
  updated_at: string
}

export interface VideoIdentityCorrectionResult {
  correction: VideoIdentityCorrectionOut
  observations: IdentityObservationOut[]
}

export interface CrossModalAssociationOut {
  id: string
  project_id: string
  media_file_id: string
  face_observation_id: string
  speaker_observation_id: string
  speaker_id: string
  speaker_label: string
  status: 'pending' | 'confirmed' | 'rejected'
  temporal_overlap_ms: number
  temporal_coverage: number
  active_speaker_score: number
  confidence: number
  evidence: Record<string, unknown>
  face_identity_id: string | null
  face_identity_name: string | null
  speaker_identity_id: string | null
  speaker_identity_name: string | null
  face_start_ms: number
  face_end_ms: number
  created_by: string
  reviewed_by: string | null
  reviewed_at: string | null
  review_reason: string
  created_at: string
  updated_at: string
}

export interface IdentityActivityOut {
  id: string
  action: string
  actor: string
  entity_type: string
  entity_id: string | null
  details: Record<string, unknown>
  occurred_at: string
}

export interface IdentityReportOut {
  schema_version: 'identity-media-studio.identity-report.v1'
  generated_at: string
  generated_by: string
  identity: IdentityOut
  observations: IdentityObservationOut[]
  references: IdentityReferenceOut[]
  voices: VoiceProfileOut[]
  activity: IdentityActivityOut[]
}

export interface IdentityCandidateOut {
  identity_id: string
  display_name: string
  distance: number
  confidence: number
  model_id: string
  model_version: string | null
  modality: ObservationModality
  subject_observation_id: string
  subject_asset_id: string | null
  subject_media_file_id: string | null
  subject_start_ms: number | null
  subject_end_ms: number | null
  reference_observation_id: string
  reference_asset_id: string | null
  reference_media_file_id: string | null
  reference_start_ms: number | null
  reference_end_ms: number | null
  reference_quality_score: number | null
}

export interface IdentityReferenceOut {
  id: string
  identity_id: string
  observation_id: string
  modality: ObservationModality
  status: IdentityReferenceStatus
  quality_score: number | null
  confirmed_by: string
  confirmed_at: string
  note: string
  created_at: string
  updated_at: string
}

export interface IdentityMatchAssertionOut {
  id: string
  observation_id: string | null
  subject_identity_id: string | null
  candidate_identity_id: string
  decision: 'candidate' | 'confirmed' | 'rejected' | 'not_same'
  source: 'automatic' | 'human' | 'migration'
  score: number | null
  confidence: number | null
  threshold: number | null
  model_id: string | null
  model_version: string | null
  actor: string
  reason: string
  supersedes_id: string | null
  created_at: string
}

export interface IdentityOperationOut {
  id: string
  type: 'merge' | 'split'
  status: 'applied' | 'reversed'
  source_identity_id: string
  target_identity_id: string
  snapshot: Record<string, unknown>
  actor: string
  created_at: string
  reversed_by: string | null
  reversed_at: string | null
}

export interface IdentityMergeOut {
  identity: IdentityOut
  operation: IdentityOperationOut
}

export interface IdentitySplitOut {
  source: IdentityOut
  created: IdentityOut
  operation: IdentityOperationOut
}

export interface AuditEventOut {
  id: string
  actor: string
  action: string
  entity_type: string
  entity_id: string | null
  details: Record<string, unknown>
  created_at: string
}

export interface AuditEventPage {
  items: AuditEventOut[]
  next_cursor: string | null
}

export interface AuditRetentionOut {
  retention_days: number
  cutoff: string
  eligible_events: number
  legally_held_events: number
  deleted_events: number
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
  | 'alignment'
  | 'restoration'
  | 'audio_events'
  | 'transcript_safety'
  | 'translation'
  | 'diarize_transcribe'
  | 'embedding'
  | 'semantic_embedding'
  | 'detection'
  | 'tracking'
  | 'captioning'
  | 'generation'
  | 'replacement'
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

export type VoiceProfileStatus = 'enrolling' | 'ready' | 'disabled'

export interface VoiceProfileOut {
  id: string
  name: string
  description: string | null
  status: VoiceProfileStatus
  engine_id: string | null
  has_reference_audio: boolean
  global_speaker_id: string | null
  identity_id: string | null
  created_at: string
}

export interface VoiceProfileCreate {
  name: string
  description: string
}

export type VoiceTrainingSelection = 'auto' | 'included' | 'excluded'
export type VoiceTrainingQualityGrade = 'excellent' | 'good' | 'fair' | 'poor'

export interface VoiceTrainingSampleOut {
  id: string
  voice_profile_id: string
  global_speaker_id: string
  segment_id: string | null
  source_revision_id: string | null
  media_file_id: string | null
  source_asset_id: string | null
  media_name: string | null
  speaker_label: string | null
  start_ms: number
  end_ms: number
  channel_index: number | null
  quality_score: number
  quality_grade: VoiceTrainingQualityGrade
  metrics: Record<string, unknown>
  warnings: string[]
  eligible: boolean
  recommended: boolean
  selection: VoiceTrainingSelection
  selected: boolean
  input_hash: string
  curated_by: string | null
  curation_note: string
  curated_at: string | null
  created_at: string
  updated_at: string
}

export interface VoiceTrainingSummaryOut {
  candidate_count: number
  eligible_count: number
  recommended_count: number
  selected_count: number
  selected_seconds: number
  average_selected_score: number | null
  grade_counts: Record<VoiceTrainingQualityGrade, number>
  ready_to_train: boolean
  ready_for_reference: boolean
  scorer_version: string
}

export interface VoiceTrainingDataOut {
  profile_id: string
  global_speaker_id: string
  summary: VoiceTrainingSummaryOut
  samples: VoiceTrainingSampleOut[]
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

export type RenderStatus = 'pending' | 'running' | 'succeeded' | 'failed' | 'canceled'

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
  provenance: Record<string, unknown>
  created_at: string
}

export interface VoiceConversionParams {
  pitch_shift_semitones: number
  index_rate: number
  volume_envelope: number
  protect: number
  merge_gap_ms: number
  pad_ms: number
  min_span_ms: number
  crossfade_ms: number
  overlap_policy: 'skip' | 'convert_anyway'
  engine: string | null
}

export interface RenderBatchItemOut {
  id: string
  position: number
  media_file_id: string
  media_name: string
  revision_id: string
  target_speaker_id: string
  speaker_label: string
  voice_profile_id: string
  voice_profile_name: string
  render_id: string | null
  job_id: string | null
  output_asset_id: string | null
  input_hash: string
  attempt_count: number
  status: RenderStatus
  progress: number
  progress_message: string
  error: string | null
}

export interface RenderBatchAggregate {
  status: 'pending' | 'running' | 'succeeded' | 'failed' | 'partial' | 'canceled'
  progress: number
  total: number
  pending: number
  running: number
  succeeded: number
  failed: number
  canceled: number
}

export interface RenderBatchOut {
  id: string
  project_id: string
  name: string
  input_hash: string
  params: VoiceConversionParams
  created_by: string
  created_at: string
  updated_at: string
  aggregate: RenderBatchAggregate
  items: RenderBatchItemOut[]
}

export interface RenderBatchPreflightOut {
  ready: boolean
  blockers: string[]
  warnings: string[]
  input_hash: string | null
  item_count: number
  items: Array<Record<string, unknown>>
}

export type VoiceLabMode = 'upload' | 'script'

export interface SpeechControls {
  pace: number | null
  emotion: string | null
  style: string | null
  intonation: string | null
  tone: string | null
}

export const DEFAULT_SPEECH_CONTROLS: SpeechControls = {
  pace: 1,
  emotion: null,
  style: null,
  intonation: null,
  tone: null,
}

export interface SpeechControlCapability {
  mode: 'native' | 'instruction_guided' | 'studio_dictionary_aliases' | string
  provider_parameter?: string
  minimum?: number
  maximum?: number
  default?: number
  maximum_characters?: number
  options?: string[]
  provider_phoneme_alphabets?: string[]
}

export interface SpeechControlCapabilities {
  schema: string
  provider: string
  model: string
  controls: Record<string, SpeechControlCapability>
  guidance: string
}

export interface VoiceLabRenderOut {
  id: string
  project_id: string | null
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
  provenance: Record<string, unknown>
  created_at: string
  job: JobOut | null
}

export interface VoiceLabStatusOut {
  openai_configured: boolean
  rvc_runtime_installed: boolean
  ready_rvc_profiles: number
  tts_model: string
  tts_voices: string[]
  tts_control_capabilities: SpeechControlCapabilities
}

export interface VoiceLabVoicePreviewOut {
  voice: string
  model: string
  revision: string
  cached: boolean
}

export type VoiceModelRatingDimension =
  | 'naturalness'
  | 'intelligibility'
  | 'identity_similarity'
  | 'artifact_freedom'
  | 'timing'

export interface VoiceModelCandidateRating {
  label: string
  naturalness: number
  intelligibility: number
  identity_similarity: number
  artifact_freedom: number
  timing: number
}

export interface VoiceModelEvaluationRatingOut {
  id: string
  reviewer: string
  blind: boolean
  ratings: VoiceModelCandidateRating[]
  preferred_label: string
  note: string
  created_at: string
  updated_at: string
}

export interface VoiceModelEvaluationCandidateOut {
  id: string
  label: string
  render_id: string
  status: RenderStatus
  error: string | null
  output_asset_id: string | null
  automated_metrics: Record<string, unknown>
  voice_profile_id: string | null
  profile_name: string | null
  engine_id: string | null
  model_fingerprint: string | null
}

export interface VoiceModelEvaluationOut {
  id: string
  project_id: string | null
  name: string
  source_asset_id: string
  input_hash: string
  params: Record<string, unknown>
  status: 'running' | 'ready' | 'failed'
  revealed_at: string | null
  revealed_by: string | null
  created_by: string
  created_at: string
  updated_at: string
  candidates: VoiceModelEvaluationCandidateOut[]
  aggregate: {
    rating_count: number
    blind_rating_count: number
    candidates: Record<string, {
      dimensions: Record<VoiceModelRatingDimension, number | null>
      overall: number | null
      preference_count: number
    }>
    tie_count: number
  }
  provider_evidence: {
    schema: string
    scope: string
    complete_for_voice_quality_scope: boolean
    missing: string[]
    external_provider_promotion_gates: string[]
    candidates: Record<string, {
      complete_for_voice_quality_scope: boolean
      missing: string[]
      metrics: Record<string, unknown>
    }>
  }
  my_rating: VoiceModelEvaluationRatingOut | null
}

export interface DubbingAssignmentIn {
  speaker_id: string
  voice_profile_id: string
  carrier_voice: string
}

export interface DubbingPreflightOut {
  ready: boolean
  blockers: string[]
  warnings: string[]
  input_hash: string | null
  source_revision_id: string | null
  target_language: string | null
  translated_segment_count: number
  assignments: Array<Record<string, unknown>>
  pronunciation_revision: number
  pronunciation_fingerprint: string | null
}

export interface DubbingRenderOut {
  id: string
  project_id: string
  media_file_id: string
  translation_asset_id: string
  source_revision_id: string
  target_language: string
  voice_assignments: Array<Record<string, unknown>>
  params: Record<string, unknown>
  input_hash: string
  job_id: string | null
  output_asset_id: string | null
  status: RenderStatus
  error: string | null
  provenance: Record<string, unknown>
  created_at: string
  updated_at: string
  job: JobOut | null
}

export type PronunciationAlphabet = 'alias' | 'ipa' | 'arpabet' | 'x_sampa'

export interface PronunciationEntryOut {
  id: string
  project_id: string
  phrase: string
  pronunciation: string
  alphabet: PronunciationAlphabet
  language: string
  case_sensitive: boolean
  active: boolean
  revision: number
  created_by: string
  updated_by: string
  created_at: string
  updated_at: string
}

export interface PronunciationDictionaryOut {
  project_id: string
  revision: number
  fingerprint: string
  entries: PronunciationEntryOut[]
}

export interface PronunciationMatchOut {
  entry_id: string
  phrase: string
  pronunciation: string
  alphabet: PronunciationAlphabet
  language: string
  occurrences: number
  applied_to_text: boolean
}

export interface PronunciationPreviewOut {
  project_id: string
  dictionary_revision: number
  dictionary_fingerprint: string
  language: string
  resolved_text: string
  matches: PronunciationMatchOut[]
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

export interface ReadinessOut {
  status: 'ready' | 'not_ready'
  version: string
  dependencies: Record<string, {
    status: 'ready' | 'unavailable'
    latency_ms: number
    backend: string | null
  }>
  engines: Array<{
    id: string
    task: string
    status: 'ready' | 'unavailable'
  }>
  capabilities: Record<string, boolean>
}

/** Media-level processing presets accepted by POST /media/{id}/process */
export type MediaPreset =
  | 'run_pipeline'
  | 'isolate'
  | 'diarize'
  | 'isolate_diarize'
  | 'transcribe'
  | 'diarize_transcribe'
  | 'denoise_audio'
  | 'dereverb_audio'
  | 'declip_audio'
  | 'remove_audio_hum'
  | 'cleanup_dialogue'
  | 'restore_audio'
  | 'normalize_podcast'
  | 'normalize_streaming'
  | 'normalize_broadcast'
  | 'normalize_dialogue'
  | 'analyze_audio_events'
  | 'analyze_transcript_safety'
  | 'translate_transcript'
  | 'export_speakers'

// ---------- Fetch wrapper ----------

export class ApiError extends Error {
  status: number
  detail: unknown
  constructor(status: number, message: string, detail?: unknown) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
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
    let structuredDetail: unknown
    try {
      const body = JSON.parse(text)
      structuredDetail = body?.detail ?? body
      if (typeof body?.detail === 'string') detail = body.detail
      else if (body?.detail !== undefined) detail = JSON.stringify(body.detail)
      else if (typeof body?.message === 'string') detail = body.message
    } catch {
      // keep raw text
    }
    if (res.status === 401 && !isLogin) expireSession()
    throw new ApiError(res.status, `${res.status}: ${detail}`, structuredDetail)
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
  'restored_audio',
  'normalized_audio',
  'transcript_safety_analysis',
  'redacted_transcript',
  'translated_transcript',
  'dubbed_audio',
  'dubbed_media',
  'vocal_stem',
  'instrumental_stem',
  'clone_mix',
  'export_bundle',
  'transcript',
  'peaks',
])
