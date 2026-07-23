"""API response/request models (the OpenAPI surface the TS client is generated from)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Orm(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


class UserOut(_Orm):
    id: uuid.UUID
    email: str
    role: str
    is_active: bool
    must_change_password: bool
    last_login_at: datetime | None
    created_at: datetime


class LoginOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=10, max_length=1024)


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=10, max_length=1024)
    role: str = "member"
    must_change_password: bool = True


class UserPatch(BaseModel):
    role: str | None = None
    is_active: bool | None = None
    new_password: str | None = Field(default=None, min_length=10, max_length=1024)
    must_change_password: bool | None = None


class RealtimeTokenOut(BaseModel):
    token: str
    expires_in: int


class ApiTokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=lambda: [
        "projects:read", "projects:write", "processing:write"
    ])
    expires_at: datetime | None = None


class ApiTokenOut(_Orm):
    id: uuid.UUID
    name: str
    token_prefix: str
    scopes: list[str]
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class ApiTokenCreated(ApiTokenOut):
    token: str


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None


class ProjectPipelineSettings(BaseModel):
    isolate_vocals: bool = False
    transcribe: bool = False
    speaker_count: int | None = Field(default=None, ge=1, le=100)
    language: str | None = Field(
        default=None,
        min_length=2,
        max_length=16,
        pattern=r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$",
    )


class ProjectOut(_Orm):
    id: uuid.UUID
    name: str
    description: str
    settings: dict
    created_at: datetime


class AssetOut(_Orm):
    id: uuid.UUID
    kind: str
    uri: str
    sha256: str
    size_bytes: int
    engine_id: str | None
    engine_version: str | None
    meta: dict
    created_at: datetime


class TranscriptionSummaryOut(BaseModel):
    status: str = "none"
    mode: str | None = None
    segment_count: int = 0
    text_segment_count: int = 0
    revision_id: uuid.UUID | None = None
    latest_job_id: uuid.UUID | None = None
    error: str | None = None


class MediaOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID
    display_name: str
    sha256: str
    size_bytes: int
    duration_ms: int | None
    status: str
    error: str | None
    current_revision_id: uuid.UUID | None
    has_diarization: bool = False
    transcription: TranscriptionSummaryOut = Field(default_factory=TranscriptionSummaryOut)
    created_at: datetime


class MediaDetailOut(MediaOut):
    assets: list[AssetOut] = []


class UploadSessionCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=400)
    filename: str = Field(min_length=1, max_length=400)
    content_type: str = Field(default="application/octet-stream", max_length=200)
    size_bytes: int = Field(gt=0)
    source_size_bytes: int = Field(gt=0)
    keep_video: bool = False
    client_audio_extracted: bool = False


class UploadSessionOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    display_name: str
    filename: str
    content_type: str
    size_bytes: int
    source_size_bytes: int
    uploaded_bytes: int
    chunk_size: int
    keep_video: bool
    client_audio_extracted: bool


class JobOut(_Orm):
    id: uuid.UUID
    type: str
    status: str
    lane: str
    progress: float
    progress_message: str
    error: str | None
    error_code: str | None = None
    error_remediation: str | None = None
    error_is_transient: bool | None = None
    attempts: int
    max_attempts: int
    can_retry: bool = False
    retry_unavailable_reason: str | None = None
    project_id: uuid.UUID | None
    media_file_id: uuid.UUID | None
    queued_at: datetime
    started_at: datetime | None
    heartbeat_at: datetime | None
    finished_at: datetime | None
    resolved_at: datetime | None = None
    resolution: str | None = None
    resolved_by_job_id: uuid.UUID | None = None
    retry_of_job_id: uuid.UUID | None = None


class ProcessRequest(BaseModel):
    preset: str
    params: dict = {}


class SpeakerCreate(BaseModel):
    label: str = Field(min_length=1, max_length=200)
    notes: str = ""
    media_file_id: uuid.UUID | None = None


class SpeakerOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID
    media_file_id: uuid.UUID | None = None
    media_name: str | None = None
    label: str
    color: str | None
    notes: str
    global_speaker_id: uuid.UUID | None


class SpeakerPatch(BaseModel):
    label: str | None = None
    notes: str | None = None


class GlobalSpeakerOut(_Orm):
    id: uuid.UUID
    name: str
    notes: str
    embedding_model_id: str | None
    sample_seconds: float


class VoiceProfileBrief(_Orm):
    id: uuid.UUID
    name: str
    status: str
    engine_id: str | None


class GlobalSpeakerSummaryOut(GlobalSpeakerOut):
    """Registry list item: identity + evidence + pipeline state in one row."""

    color: str | None = None
    file_count: int = 0
    project_count: int = 0
    segment_count: int = 0
    speech_ms: int = 0
    voice_profiles: list[VoiceProfileBrief] = []


class GlobalSpeakerPatch(BaseModel):
    name: str | None = None
    notes: str | None = None


class SpeakerSampleOut(BaseModel):
    """A representative slice of speech, playable from the media proxy audio."""

    media_file_id: uuid.UUID
    start_ms: int
    end_ms: int
    speaker_label: str | None = None
    media_name: str | None = None


class SimilarSpeakerOut(BaseModel):
    id: uuid.UUID
    name: str
    sample_seconds: float
    distance: float


class SpeakerLinkIn(BaseModel):
    global_speaker_id: uuid.UUID | None = None


class PromoteGlobalIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)


class SpeakerStatsOut(BaseModel):
    speaker_id: uuid.UUID
    segment_count: int
    speech_ms: int
    file_count: int


class SpeakerSegmentOut(BaseModel):
    """One current-revision segment used as evidence for a project speaker."""

    id: uuid.UUID
    media_file_id: uuid.UUID
    media_name: str
    start_ms: int
    end_ms: int
    text: str | None = None
    confidence: float | None = None


class SpeakerCandidateOut(BaseModel):
    global_speaker_id: uuid.UUID
    name: str
    sample_seconds: float
    distance: float


class SegmentIn(BaseModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    speaker_label: str = Field(min_length=1, max_length=200)
    text: str | None = None
    confidence: float | None = None


class SegmentsSave(BaseModel):
    segments: list[SegmentIn]
    note: str = "manual edit"


class SegmentOut(_Orm):
    id: uuid.UUID
    start_ms: int
    end_ms: int
    confidence: float | None
    source: str
    text: str | None
    speaker_id: uuid.UUID | None
    speaker_label: str | None = None
    speaker_color: str | None = None


class RevisionOut(_Orm):
    id: uuid.UUID
    rev: int
    author: str
    note: str
    has_diarization: bool
    has_transcription: bool
    transcription_mode: str | None
    created_at: datetime


class SegmentsOut(BaseModel):
    revision: RevisionOut | None
    segments: list[SegmentOut]


class ConsentIn(BaseModel):
    type: str  # self | written_consent | owned_content
    reference: str = Field(min_length=1)
    attested_by: str = Field(min_length=1)


class VoiceProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    consent: ConsentIn


class VoiceProfileOut(_Orm):
    id: uuid.UUID
    name: str
    description: str
    status: str
    engine_id: str | None
    global_speaker_id: uuid.UUID | None = None
    consent_type: str
    consent_reference: str
    consent_attested_by: str
    consent_attested_at: datetime
    created_at: datetime


class RvcRuntimeOut(BaseModel):
    installed: bool
    kind: str
    runtime_version: str
    missing: list[str]


class RvcStatusOut(BaseModel):
    runtime: RvcRuntimeOut
    realtime_ready: bool
    offline_ready: bool


class ReplaceRequest(BaseModel):
    target_speaker_id: uuid.UUID
    voice_profile_id: uuid.UUID
    params: dict = {}


class RenderOut(_Orm):
    id: uuid.UUID
    media_file_id: uuid.UUID
    revision_id: uuid.UUID
    target_speaker_id: uuid.UUID
    voice_profile_id: uuid.UUID
    engine_id: str | None
    status: str
    error: str | None
    output_asset_id: uuid.UUID | None
    params: dict
    created_at: datetime


class RenderWithContextOut(RenderOut):
    """A clone render annotated with where it happened, for cross-page listings."""

    media_name: str | None = None
    project_id: uuid.UUID | None = None
    project_name: str | None = None


class VoiceLabScriptIn(BaseModel):
    text: str = Field(min_length=1, max_length=4096)
    voice_profile_id: uuid.UUID
    voice: str = "marin"
    instructions: str = Field(default="", max_length=1000)
    pitch_shift_semitones: int = Field(default=0, ge=-24, le=24)


class VoiceLabRenderOut(_Orm):
    id: uuid.UUID
    mode: str
    display_name: str
    voice_profile_id: uuid.UUID
    job_id: uuid.UUID | None
    source_asset_id: uuid.UUID | None
    output_asset_id: uuid.UUID | None
    engine_id: str | None
    params: dict
    status: str
    error: str | None
    created_at: datetime
    job: JobOut | None = None


class VoiceLabStatusOut(BaseModel):
    openai_configured: bool
    rvc_runtime_installed: bool
    ready_rvc_profiles: int
    tts_model: str
    tts_voices: list[str]


class VoiceLabVoicePreviewOut(BaseModel):
    voice: str
    model: str
    revision: str
    cached: bool


class OpenAiProviderStatusOut(BaseModel):
    configured: bool
    source: str | None
    model: str
    reachable: bool | None = None
    detail: str = ""


class EngineOut(BaseModel):
    id: str
    task: str
    display_name: str
    description: str
    local: bool
    available: bool
    reason: str
    guidance: list[str]
    is_default: bool


class SettingIn(BaseModel):
    key: str
    value: str | None


class ProcessingDefaultsIn(BaseModel):
    diarization_provider: Literal["local", "openai"]
    transcription_provider: Literal["local", "openai"]


class HealthOut(BaseModel):
    status: str
    version: str
    event_loop_lag_ms: float = 0.0
    db_pool_checked_out: int = 0
    db_pool_capacity: int = 0
