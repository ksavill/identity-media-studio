"""API response/request models (the OpenAPI surface the TS client is generated from)."""

import json
import re
import uuid
from datetime import datetime
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from studio.core.pipeline import ProjectPipelineSettings


class _Orm(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LoginIn(BaseModel):
    # `email` remains the wire name for existing clients; local usernames are
    # accepted as well.
    email: str = Field(
        min_length=3,
        max_length=320,
        description="Local username or email address",
    )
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
    email: str = Field(
        min_length=3,
        max_length=320,
        description="Local username or email address",
    )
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


class UserSessionOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    user_email: str
    user_agent: str
    network_hash: str
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    revoke_reason: str | None
    status: Literal["active", "revoked", "expired"]
    current: bool


NotificationEventType = Literal[
    "review_assignment",
    "review_mention",
    "review_comment",
    "review_status",
    "due_reminder",
]


class NotificationPreferenceIn(BaseModel):
    in_app_enabled: bool = True
    email_enabled: bool = False
    slack_enabled: bool = False
    teams_enabled: bool = False
    event_types: list[NotificationEventType] = Field(
        default_factory=lambda: [
            "review_assignment",
            "review_mention",
            "review_comment",
            "review_status",
            "due_reminder",
        ],
        max_length=20,
    )
    email_mode: Literal["immediate", "daily"] = "immediate"
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    digest_hour: int = Field(default=9, ge=0, le=23)
    mute_own_actions: bool = True


class NotificationPreferenceOut(NotificationPreferenceIn):
    email_transport: Literal["disabled", "smtp"]
    email_transport_configured: bool
    updated_at: datetime | None = None


class NotificationOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID | None
    event_type: NotificationEventType
    actor: str
    title: str
    body: str
    link_path: str
    entity_type: str
    entity_id: str
    payload: dict
    read_at: datetime | None
    created_at: datetime
    email_delivery_status: (
        Literal[
            "pending",
            "sending",
            "sent",
            "failed",
            "canceled",
        ]
        | None
    ) = None
    channel_delivery_statuses: dict[
        Literal["slack", "teams"],
        Literal["pending", "delivering", "delivered", "failed", "canceled"],
    ] = Field(default_factory=dict)


class NotificationListOut(BaseModel):
    items: list[NotificationOut]
    unread_count: int


class NotificationStatusOut(BaseModel):
    email_transport: Literal["disabled", "smtp"]
    email_transport_configured: bool
    pending_email_count: int
    failed_email_count: int
    pending_channel_count: int
    failed_channel_count: int


NotificationChannelPlatform = Literal["slack", "teams"]


class NotificationChannelEndpointIn(BaseModel):
    webhook_url: SecretStr = Field(min_length=1, max_length=4000)
    is_active: bool = True


class NotificationChannelEndpointPatch(BaseModel):
    is_active: bool


class NotificationChannelEndpointOut(BaseModel):
    platform: NotificationChannelPlatform
    configured: bool
    is_active: bool
    host: str | None
    secret_version: int | None
    last_delivery_at: datetime | None
    last_error: str
    updated_at: datetime | None


PresenceSurface = Literal["editor", "review"]
PresenceState = Literal["viewing", "editing", "reviewing"]


class PresenceHeartbeatIn(BaseModel):
    surface: PresenceSurface
    context_id: uuid.UUID | None = None
    state: PresenceState


class PresenceParticipantOut(BaseModel):
    user_id: uuid.UUID
    email: str
    surface: PresenceSurface
    context_id: uuid.UUID | None
    state: PresenceState
    tab_count: int = Field(ge=1)
    current: bool
    started_at: datetime
    last_seen_at: datetime
    expires_at: datetime


class PresenceListOut(BaseModel):
    items: list[PresenceParticipantOut]
    lease_seconds: int


class ApiTokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(
        default_factory=lambda: [
            "projects:read",
            "projects:write",
            "media:read",
            "media:write",
            "processing:write",
            "rendering:write",
            "identities:read",
            "identities:review",
            "identities:admin",
            "audit:read",
            "audit:admin",
            "storage:read",
            "storage:admin",
            "models:read",
            "models:admin",
            "automation:read",
            "automation:write",
        ]
    )
    expires_at: datetime | None = None
    service_account_id: uuid.UUID | None = None


class ApiTokenOut(_Orm):
    id: uuid.UUID
    name: str
    token_prefix: str
    scopes: list[str]
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime
    created_by_id: uuid.UUID | None
    service_account_id: uuid.UUID | None


class ApiTokenCreated(ApiTokenOut):
    token: str


class ServiceAccountCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(
        min_length=2,
        max_length=80,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    )
    description: str = Field(default="", max_length=2000)
    role: Literal["admin", "member"] = "member"


class ServiceAccountPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    role: Literal["admin", "member"] | None = None
    is_active: bool | None = None


class ServiceAccountOut(_Orm):
    id: uuid.UUID
    name: str
    slug: str
    description: str
    role: Literal["admin", "member"]
    is_active: bool
    created_by_id: uuid.UUID
    last_used_at: datetime | None
    created_at: datetime
    updated_at: datetime


class WebhookEndpointCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=2000)
    event_types: list[str] = Field(min_length=1, max_length=32)


class WebhookEndpointPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=1, max_length=2000)
    event_types: list[str] | None = Field(default=None, min_length=1, max_length=32)
    is_active: bool | None = None


class WebhookEndpointOut(_Orm):
    id: uuid.UUID
    name: str
    url: str
    event_types: list[str]
    is_active: bool
    secret_version: int
    created_by: str
    last_delivery_at: datetime | None
    created_at: datetime
    updated_at: datetime


class WebhookEndpointCreated(WebhookEndpointOut):
    secret: str


class WebhookDeliveryOut(_Orm):
    id: uuid.UUID
    event_id: uuid.UUID
    endpoint_id: uuid.UUID
    event_type: str
    payload: dict
    status: Literal["pending", "delivering", "delivered", "failed"]
    attempts: int
    next_attempt_at: datetime
    last_attempt_at: datetime | None
    response_status: int | None
    response_body: str
    error: str
    replay_of_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


WORKFLOW_MEDIA_PRESETS = {
    "isolate",
    "diarize",
    "transcribe",
    "diarize_transcribe",
    "denoise_audio",
    "dereverb_audio",
    "declip_audio",
    "remove_audio_hum",
    "cleanup_dialogue",
    "restore_audio",
    "normalize_podcast",
    "normalize_streaming",
    "normalize_broadcast",
    "normalize_dialogue",
    "analyze_audio_events",
    "analyze_transcript_safety",
    "translate_transcript",
    "export_speakers",
    "analyze_faces",
    "analyze_video_faces",
}
WORKFLOW_PROJECT_PRESETS = {"match_speakers"}


class WorkflowStepDefinition(BaseModel):
    key: str = Field(
        min_length=1,
        max_length=80,
        pattern=r"^[a-z0-9]+(?:[_-][a-z0-9]+)*$",
    )
    name: str = Field(min_length=1, max_length=160)
    action: Literal["process_media", "process_project"]
    preset: str = Field(min_length=1, max_length=64)
    params: dict = Field(default_factory=dict)
    continue_on_error: bool = False

    @model_validator(mode="after")
    def validate_action_preset(self):
        allowed = (
            WORKFLOW_MEDIA_PRESETS if self.action == "process_media" else WORKFLOW_PROJECT_PRESETS
        )
        if self.preset not in allowed:
            raise ValueError(f"{self.action} preset must be one of {sorted(allowed)}")
        return self


class WorkflowRecipeCreate(BaseModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4000)
    steps: list[WorkflowStepDefinition] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_step_keys(self):
        keys = [step.key for step in self.steps]
        if len(keys) != len(set(keys)):
            raise ValueError("workflow step keys must be unique")
        return self


class WorkflowRecipePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=4000)
    steps: list[WorkflowStepDefinition] | None = Field(
        default=None,
        min_length=1,
        max_length=20,
    )
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_step_keys(self):
        if self.steps is not None:
            keys = [step.key for step in self.steps]
            if len(keys) != len(set(keys)):
                raise ValueError("workflow step keys must be unique")
        return self


class WorkflowRecipeOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str
    version: int
    steps: list[WorkflowStepDefinition]
    is_active: bool
    created_by: str
    created_at: datetime
    updated_at: datetime


class WorkflowScheduleCreate(BaseModel):
    recipe_id: uuid.UUID
    name: str = Field(min_length=1, max_length=160)
    cron_expression: str = Field(min_length=5, max_length=120)
    timezone: str = Field(default="UTC", min_length=1, max_length=100)
    target_media_id: uuid.UUID | None = None
    is_active: bool = True


class WorkflowSchedulePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    cron_expression: str | None = Field(default=None, min_length=5, max_length=120)
    timezone: str | None = Field(default=None, min_length=1, max_length=100)
    target_media_id: uuid.UUID | None = None
    is_active: bool | None = None


class WorkflowScheduleOut(_Orm):
    id: uuid.UUID
    recipe_id: uuid.UUID
    name: str
    cron_expression: str
    timezone: str
    target_media_id: uuid.UUID | None
    is_active: bool
    next_run_at: datetime | None
    last_run_at: datetime | None
    last_status: str | None
    last_error: str
    consecutive_failures: int
    created_by: str
    created_at: datetime
    updated_at: datetime


class WorkflowRunCreate(BaseModel):
    target_media_id: uuid.UUID | None = None


class WorkflowRunStepOut(_Orm):
    id: uuid.UUID
    run_id: uuid.UUID
    step_order: int
    step_key: str
    name: str
    action: Literal["process_media", "process_project"]
    preset: str
    parameters: dict
    continue_on_error: bool
    status: Literal["pending", "running", "succeeded", "failed", "canceled"]
    job_id: uuid.UUID | None
    started_at: datetime | None
    finished_at: datetime | None
    error: str
    created_at: datetime
    updated_at: datetime


class WorkflowRunOut(_Orm):
    id: uuid.UUID
    recipe_id: uuid.UUID | None
    schedule_id: uuid.UUID | None
    project_id: uuid.UUID
    media_file_id: uuid.UUID | None
    trigger: Literal["manual", "scheduled", "retry"]
    status: Literal[
        "queued",
        "running",
        "succeeded",
        "completed_with_errors",
        "failed",
        "canceled",
    ]
    recipe_snapshot: dict
    created_by: str
    scheduled_for: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    error: str
    created_at: datetime
    updated_at: datetime
    steps: list[WorkflowRunStepOut] = Field(default_factory=list)


class CursorPage(BaseModel):
    items: list[dict]
    next_cursor: str | None = None
    count: int
    sort: str
    direction: Literal["asc", "desc"]


class MediaBulkIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    action: Literal["add_tags", "remove_tags", "set_favorite"]
    tags: list[str] = Field(default_factory=list, max_length=100)
    favorite: bool | None = None
    dry_run: bool = False

    @model_validator(mode="after")
    def validate_action_input(self):
        if len(self.ids) != len(set(self.ids)):
            raise ValueError("bulk ids must be unique")
        if self.action in {"add_tags", "remove_tags"} and not any(tag.strip() for tag in self.tags):
            raise ValueError("tag actions require at least one non-empty tag")
        if self.action == "set_favorite" and self.favorite is None:
            raise ValueError("set_favorite requires favorite")
        return self


class IdentityBulkIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    action: Literal["add_tags", "remove_tags", "archive", "activate"]
    tags: list[str] = Field(default_factory=list, max_length=100)
    confirmation: str | None = Field(default=None, max_length=100)
    dry_run: bool = False

    @model_validator(mode="after")
    def validate_action_input(self):
        if len(self.ids) != len(set(self.ids)):
            raise ValueError("bulk ids must be unique")
        if self.action in {"add_tags", "remove_tags"} and not any(tag.strip() for tag in self.tags):
            raise ValueError("tag actions require at least one non-empty tag")
        if self.action == "archive" and self.confirmation != "archive-identities":
            raise ValueError("archive requires confirmation exactly equal to 'archive-identities'")
        return self


class JobBulkIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    action: Literal["cancel"]
    confirmation: Literal["cancel-jobs"]
    dry_run: bool = False

    @model_validator(mode="after")
    def validate_unique_ids(self):
        if len(self.ids) != len(set(self.ids)):
            raise ValueError("bulk ids must be unique")
        return self


class BulkResult(BaseModel):
    action: str
    requested: int
    matched: int
    changed: int
    missing_ids: list[uuid.UUID]
    dry_run: bool


ProjectTemplateId = Literal[
    "general_media",
    "interview",
    "podcast",
    "archive",
    "casting",
    "localization",
    "brand_talent",
]


class ProjectTemplateOut(BaseModel):
    id: ProjectTemplateId
    version: int
    name: str
    description: str
    recommended_media: list[str]
    pipeline: ProjectPipelineSettings
    workflow_name: str | None
    workflow_description: str
    workflow_steps: list[WorkflowStepDefinition]
    review_focus: list[str]
    output_intents: list[str]


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    template_id: ProjectTemplateId | None = None


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None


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
    storage_backend: str = "local"
    encrypted: bool = False
    encryption_key_id: str | None = None
    integrity_status: Literal["pending", "verified", "missing", "corrupt"] = "pending"
    last_verified_at: datetime | None = None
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
    original_filename: str
    kind: Literal["unknown", "audio", "image", "video", "compound"]
    mime_type: str | None
    sha256: str
    size_bytes: int
    duration_ms: int | None
    captured_at: datetime | None
    orientation: int | None
    gps: dict
    source_metadata: dict
    privacy_mode: Literal["preserve", "strip_sensitive", "strip_all"]
    tags: list[str]
    favorite: bool
    external_ids: dict
    status: str
    error: str | None
    current_revision_id: uuid.UUID | None
    has_diarization: bool = False
    transcription: TranscriptionSummaryOut = Field(default_factory=TranscriptionSummaryOut)
    created_at: datetime


class MediaDuplicateOut(BaseModel):
    media: MediaOut
    visibility: Literal["project", "administrators", "workspace"]


class ProjectDeduplicationSettings(BaseModel):
    visibility: Literal["project_only", "administrators", "workspace"] = "project_only"


class SyntheticAudioDetectionOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_: Literal["identity-media-studio.synthetic-audio-detection.v1"] = Field(alias="schema")
    scheme: str
    status: Literal[
        "verified",
        "signal_detected_invalid_claim",
        "declared_marker_missing",
        "invalid_claim",
        "signal_detected_unclaimed",
        "no_marker",
    ]
    studio_scheme_only: bool
    declared: bool
    claim_valid: bool | None
    signal_detected: bool
    confidence: float
    correlation: float
    z_score: float
    phase: int | None
    analysis_frames: int
    sample_rate: int
    channels: int
    reason: str | None
    watermark_id: str | None
    disclosure: str | None
    limitations: list[str]
    asset_id: uuid.UUID
    asset_sha256: str
    integrity_verified: bool


class MediaStreamOut(_Orm):
    id: uuid.UUID
    media_file_id: uuid.UUID
    asset_id: uuid.UUID | None
    stream_index: int
    type: Literal["audio", "video", "caption", "data", "metadata", "timecode"]
    codec: str | None
    language: str | None
    duration_ms: int | None
    time_base_num: int | None
    time_base_den: int | None
    frame_rate_num: int | None
    frame_rate_den: int | None
    width: int | None
    height: int | None
    sample_rate: int | None
    channels: int | None
    color_space: str | None
    metadata_json: dict
    created_at: datetime
    updated_at: datetime


class MediaRenditionOut(_Orm):
    id: uuid.UUID
    media_file_id: uuid.UUID
    asset_id: uuid.UUID
    parent_rendition_id: uuid.UUID | None
    role: Literal[
        "original",
        "proxy",
        "thumbnail",
        "keyframe",
        "crop",
        "waveform",
        "caption",
        "analysis",
        "output",
    ]
    mime_type: str | None
    width: int | None
    height: int | None
    duration_ms: int | None
    start_ms: int | None
    end_ms: int | None
    region: dict
    transform: dict
    metadata_policy: Literal["preserve", "strip_sensitive", "strip_all"]
    created_at: datetime
    updated_at: datetime


class MediaDetailOut(MediaOut):
    assets: list[AssetOut] = Field(default_factory=list)
    streams: list[MediaStreamOut] = Field(default_factory=list)
    renditions: list[MediaRenditionOut] = Field(default_factory=list)


class MediaPatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=400)
    tags: list[str] | None = Field(default=None, max_length=200)
    favorite: bool | None = None
    external_ids: dict | None = None
    privacy_mode: Literal["preserve", "strip_sensitive", "strip_all"] | None = None


class MediaCollectionCreate(BaseModel):
    project_id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    kind: Literal["manual", "smart"] = "manual"
    query: dict = Field(default_factory=dict)


class MediaCollectionOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID | None
    name: str
    description: str
    kind: Literal["manual", "smart"]
    query: dict
    created_by: str
    created_at: datetime
    updated_at: datetime
    item_count: int = 0


class MediaCollectionItemIn(BaseModel):
    media_file_id: uuid.UUID


class MediaContactSheetItemOut(BaseModel):
    media: MediaOut
    preview_asset_id: uuid.UUID | None


class MediaContactSheetOut(BaseModel):
    collection: MediaCollectionOut
    items: list[MediaContactSheetItemOut]


ReviewStateValue = Literal["draft", "needs_review", "reviewed", "rejected", "published"]


class NormalizedMediaRegion(BaseModel):
    shape: Literal["rectangle"] = "rectangle"
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)
    label: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def stays_inside_media(self):
        if self.x + self.width > 1 or self.y + self.height > 1:
            raise ValueError("normalized region must stay inside the media bounds")
        return self


class ReviewThreadCreate(BaseModel):
    project_id: uuid.UUID
    media_file_id: uuid.UUID | None = None
    sequence_id: uuid.UUID | None = None
    identity_id: uuid.UUID | None = None
    subject_type: str = Field(default="project", min_length=1, max_length=64)
    subject_id: str | None = Field(default=None, max_length=200)
    title: str = Field(min_length=1, max_length=300)
    description: str = ""
    state: ReviewStateValue = "draft"
    assigned_to: str | None = Field(default=None, max_length=200)
    due_at: datetime | None = None
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, gt=0)
    region: NormalizedMediaRegion | None = None
    meta: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def annotation_targets_are_valid(self):
        if self.end_ms is not None and (self.start_ms is None or self.end_ms <= self.start_ms):
            raise ValueError("end_ms requires a smaller start_ms")
        if self.region is not None and self.media_file_id is None:
            raise ValueError("a normalized region requires media_file_id")
        return self


class ReviewThreadPatch(BaseModel):
    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = None
    state: ReviewStateValue | None = None
    assigned_to: str | None = Field(default=None, max_length=200)
    clear_assignment: bool = False
    due_at: datetime | None = None
    clear_due_at: bool = False
    region: NormalizedMediaRegion | None = None
    clear_region: bool = False
    meta: dict | None = None
    note: str = ""


class ReviewThreadOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID
    media_file_id: uuid.UUID | None
    sequence_id: uuid.UUID | None
    identity_id: uuid.UUID | None
    subject_type: str
    subject_id: str | None
    title: str
    description: str
    state: ReviewStateValue
    assigned_to: str | None
    due_at: datetime | None
    start_ms: int | None
    end_ms: int | None
    region: dict | None
    created_by: str
    version: int
    meta: dict
    created_at: datetime
    updated_at: datetime
    comment_count: int = 0
    activity_count: int = 0


class ReviewCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=20_000)
    mentions: list[str] = Field(default_factory=list, max_length=50)


class ReviewCommentOut(_Orm):
    id: uuid.UUID
    thread_id: uuid.UUID
    author: str
    body: str
    mentions: list[str]
    created_at: datetime


class ReviewActivityOut(_Orm):
    id: uuid.UUID
    thread_id: uuid.UUID
    actor: str
    action: str
    from_state: ReviewStateValue | None
    to_state: ReviewStateValue | None
    details: dict
    created_at: datetime


class SidecarImportOut(BaseModel):
    asset_id: uuid.UUID
    kind: Literal["caption_source", "metadata_sidecar"]
    filename: str


class MediaImportConflictOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    existing_media_id: uuid.UUID | None
    existing_media_name: str | None
    result_media_id: uuid.UUID | None
    type: Literal["exact_duplicate", "filename_collision"]
    status: Literal["pending", "resolved"]
    source_name: str
    source_path_digest: str
    incoming_sha256: str
    incoming_size_bytes: int
    sidecars: list[dict]
    import_options: dict
    detected_by: str
    resolution: Literal["keep_existing", "import_new", "attach_sidecars"] | None
    resolution_note: str
    resolved_by: str | None
    resolved_at: datetime | None
    allowed_resolutions: list[Literal["keep_existing", "import_new", "attach_sidecars"]]
    created_at: datetime
    updated_at: datetime


class MediaImportConflictResolveIn(BaseModel):
    resolution: Literal["keep_existing", "import_new", "attach_sidecars"]
    note: str = Field(min_length=3, max_length=2000)


class StorageObjectOut(BaseModel):
    uri: str
    sha256: str
    size_bytes: int | None


class StorageReportOut(BaseModel):
    backend: str
    project_id: str | None
    logical_asset_count: int
    logical_bytes: int
    physical_referenced_object_count: int
    physical_referenced_bytes: int
    source_asset_count: int
    source_bytes: int
    derivative_asset_count: int
    derivative_bytes: int
    orphan_object_count: int
    orphan_bytes: int
    quarantined_object_count: int
    integrity: dict[str, int]
    quota_bytes: int | None = None


class OperationsStorageOut(StorageReportOut):
    growth_24h_bytes: int
    growth_7d_bytes: int
    quota_utilization: float | None
    filesystem_total_bytes: int | None
    filesystem_free_bytes: int | None
    filesystem_free_ratio: float | None


class OperationsBackupOut(BaseModel):
    latest_attempt_status: Literal["never", "succeeded", "failed"]
    latest_attempt_at: datetime | None
    latest_success_at: datetime | None
    latest_success_age_seconds: float | None
    destination_name: str | None
    encrypted: bool | None
    archive_bytes: int | None
    object_count: int | None
    error: str | None


class OperationsEngineOut(BaseModel):
    id: str
    task: str
    status: Literal["ready", "unavailable"]
    default: bool
    reason: str
    guidance: list[str]


class OperationsAlertOut(BaseModel):
    code: str
    severity: Literal["warning", "critical"]
    title: str
    summary: str
    detected_at: datetime
    evidence: dict
    remediation: list[str]


class OperationsStatusOut(BaseModel):
    generated_at: datetime
    storage: OperationsStorageOut
    backup: OperationsBackupOut
    stuck_job_count: int
    engines: list[OperationsEngineOut]
    alerts: list[OperationsAlertOut]


class SecurityEventOut(BaseModel):
    action: str
    category: str
    severity: str
    actor: str
    entity_type: str
    entity_id: str | None
    created_at: datetime


class SecurityAlertOut(BaseModel):
    code: str
    severity: Literal["warning", "critical"]
    title: str
    summary: str
    detected_at: datetime
    evidence: dict
    remediation: list[str]


class SecurityReviewOut(BaseModel):
    generated_at: datetime
    window_hours: int
    totals_by_category: dict[str, int]
    totals_by_severity: dict[str, int]
    alerts: list[SecurityAlertOut]
    recent: list[SecurityEventOut]


class DatabaseTableMonitoringOut(BaseModel):
    table: str
    sequential_scans: int
    index_scans: int
    live_rows: int
    dead_rows: int
    dead_tuple_ratio: float
    last_vacuum_at: datetime | None
    last_autovacuum_at: datetime | None
    last_analyze_at: datetime | None
    last_autoanalyze_at: datetime | None


class DatabaseIndexMonitoringOut(BaseModel):
    table: str
    index: str
    scans: int
    tuples_read: int
    tuples_fetched: int
    size_bytes: int
    unique: bool
    valid: bool
    ready: bool


class DatabaseQueryMonitoringOut(BaseModel):
    query_id: str
    calls: int
    total_exec_seconds: float
    mean_exec_ms: float
    rows: int
    shared_blocks_hit: int
    shared_blocks_read: int
    temp_blocks_written: int


class DatabaseMonitoringIssueOut(BaseModel):
    code: str
    severity: Literal["warning", "critical"]
    subject: str
    summary: str
    remediation: str


class DatabaseMonitoringOut(BaseModel):
    generated_at: datetime
    statistics_reset_at: datetime | None
    query_monitoring_available: bool
    query_limit: int
    tables: list[DatabaseTableMonitoringOut]
    indexes: list[DatabaseIndexMonitoringOut]
    queries: list[DatabaseQueryMonitoringOut]
    issues: list[DatabaseMonitoringIssueOut]


class StorageIntegrityOut(BaseModel):
    backend: str
    checked: int
    results: dict[str, int]


class StorageQuarantineIn(BaseModel):
    uris: list[str] = Field(min_length=1, max_length=1000)
    reason: str = Field(min_length=3, max_length=400)


class StorageQuarantineDeleteIn(BaseModel):
    reason: str = Field(min_length=3, max_length=400)
    confirmation: Literal["permanently-delete"]


class StorageQuarantineOut(_Orm):
    id: uuid.UUID
    original_uri: str
    quarantined_uri: str
    storage_backend: str
    sha256: str
    size_bytes: int | None
    reason: str
    actor: str
    status: Literal["quarantined", "restored", "deleted"]
    quarantined_at: datetime
    restored_at: datetime | None
    deleted_at: datetime | None


class ProjectStorageQuota(BaseModel):
    quota_bytes: int | None = Field(default=None, gt=0)


class ProjectProcessingQuotaIn(BaseModel):
    max_active_submissions: int | None = Field(default=None, ge=1, le=100_000)
    max_daily_submissions: int | None = Field(default=None, ge=1, le=1_000_000)


class ProjectProcessingQuotaOut(ProjectProcessingQuotaIn):
    effective_max_active_submissions: int
    effective_max_daily_submissions: int
    active_submissions: int
    daily_submissions: int
    daily_reset_at: datetime


class UploadSessionCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=400)
    filename: str = Field(min_length=1, max_length=400)
    content_type: str = Field(default="application/octet-stream", max_length=200)
    size_bytes: int = Field(gt=0)
    source_size_bytes: int = Field(gt=0)
    keep_video: bool = False
    client_audio_extracted: bool = False
    process_after_upload: bool = False
    privacy_mode: Literal["preserve", "strip_sensitive", "strip_all"] = "preserve"
    capture_session_id: uuid.UUID | None = None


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
    process_after_upload: bool = False
    privacy_mode: Literal["preserve", "strip_sensitive", "strip_all"]
    capture_session_id: uuid.UUID | None = None
    expires_at: datetime


class CaptureParticipantIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)
    role: str = Field(default="participant", min_length=1, max_length=100)


class CaptureSourcesIn(BaseModel):
    microphone: bool = True
    camera: bool = False
    display: bool = False
    system_audio: bool = False

    @model_validator(mode="after")
    def valid_source_topology(self):
        if not (self.microphone or self.camera or self.display):
            raise ValueError("at least one recording source is required")
        if self.system_audio and not self.display:
            raise ValueError("system audio requires display capture")
        return self


class CaptureSettingsIn(BaseModel):
    audio_quality: Literal["speech", "standard", "high"] = "high"
    video_quality: Literal["720p", "1080p"] = "1080p"
    echo_cancellation: bool = True
    noise_suppression: bool = True
    auto_gain_control: bool = False


class CaptureSessionCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    kind: Literal[
        "podcast",
        "meeting",
        "interview",
        "camera",
        "screen",
        "voice_note",
    ]
    participants: list[CaptureParticipantIn] = Field(
        default_factory=list,
        max_length=100,
    )
    sources: CaptureSourcesIn
    capture_settings: CaptureSettingsIn = Field(default_factory=CaptureSettingsIn)
    client_info: dict = Field(default_factory=dict)

    @field_validator("title")
    @classmethod
    def title_is_visible(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("title cannot be blank")
        return normalized

    @model_validator(mode="after")
    def bounded_capture_context(self):
        names = [participant.display_name.strip().casefold() for participant in self.participants]
        if len(names) != len(set(names)):
            raise ValueError("participant display names must be unique")
        encoded = json.dumps(
            self.client_info,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        if len(encoded.encode()) > 8_192:
            raise ValueError("client_info exceeds the 8 KiB limit")
        return self


class CaptureSessionEventIn(BaseModel):
    event: Literal[
        "start",
        "pause",
        "resume",
        "heartbeat",
        "stop",
        "upload_started",
        "upload_canceled",
        "fail",
        "abandon",
    ]
    expected_version: int = Field(ge=1)
    chunk_count: int | None = Field(default=None, ge=0)
    recorded_bytes: int | None = Field(default=None, ge=0)
    duration_ms: int | None = Field(default=None, ge=0)
    mime_type: str | None = Field(default=None, max_length=200)
    reason: str | None = Field(default=None, max_length=1000)


class CaptureSessionOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID
    media_file_id: uuid.UUID | None
    title: str
    kind: Literal[
        "podcast",
        "meeting",
        "interview",
        "camera",
        "screen",
        "voice_note",
    ]
    status: Literal[
        "draft",
        "recording",
        "paused",
        "stopped",
        "uploading",
        "completed",
        "failed",
        "abandoned",
    ]
    participants: list[CaptureParticipantIn]
    sources: CaptureSourcesIn
    capture_settings: CaptureSettingsIn
    client_info: dict
    stats: dict
    created_by: str
    version: int
    started_at: datetime | None
    stopped_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ObjectUploadSessionCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=400)
    filename: str = Field(min_length=1, max_length=400)
    content_type: str = Field(default="application/octet-stream", max_length=200)
    size_bytes: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    keep_video: bool = False
    process_after_upload: bool = False
    privacy_mode: Literal["preserve", "strip_sensitive", "strip_all"] = "preserve"


class ObjectUploadSessionOut(ObjectUploadSessionCreate):
    id: uuid.UUID
    project_id: uuid.UUID
    uri: str
    upload_url: str
    upload_fields: dict[str, str]
    expires_at: datetime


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
    available_at: datetime
    started_at: datetime | None
    heartbeat_at: datetime | None
    finished_at: datetime | None
    resolved_at: datetime | None = None
    resolution: str | None = None
    resolved_by_job_id: uuid.UUID | None = None
    retry_of_job_id: uuid.UUID | None = None
    route_decision_ids: list[uuid.UUID] = Field(default_factory=list)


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


IdentityStatusValue = Literal["active", "archived", "merged"]
IdentityScopeValue = Literal["workspace", "project", "restricted", "private"]
ObservationModalityValue = Literal[
    "audio_speaker", "photo_face", "video_face_track", "voice_reference", "manual"
]
MatchDecisionValue = Literal["candidate", "confirmed", "rejected", "not_same"]


class IdentityAliasOut(_Orm):
    id: uuid.UUID
    value: str
    normalized_value: str
    kind: str
    source: str | None
    is_primary: bool
    created_at: datetime


class IdentityAliasCreate(BaseModel):
    value: str = Field(min_length=1, max_length=300)
    kind: Literal["alias", "external_id"] = "alias"
    source: str | None = Field(default=None, max_length=100)


class IdentityExternalIdCreate(BaseModel):
    system: str = Field(
        min_length=1,
        max_length=80,
        pattern=r"^[a-z0-9][a-z0-9._-]*$",
    )
    namespace: str = Field(
        default="default",
        min_length=1,
        max_length=120,
        pattern=r"^[a-z0-9][a-z0-9._:-]*$",
    )
    value: str = Field(min_length=1, max_length=300)
    url: str | None = Field(default=None, max_length=1000)
    metadata_json: dict = Field(default_factory=dict)
    verified: bool = False

    @model_validator(mode="after")
    def external_id_is_valid(self):
        if not self.value.strip():
            raise ValueError("external identity value cannot be blank")
        if self.url is not None and not self.url.startswith(("https://", "http://")):
            raise ValueError("external identity URL must use http or https")
        return self


class IdentityExternalIdPatch(BaseModel):
    url: str | None = Field(default=None, max_length=1000)
    metadata_json: dict | None = None

    @model_validator(mode="after")
    def external_id_url_is_valid(self):
        if self.url is not None and not self.url.startswith(("https://", "http://")):
            raise ValueError("external identity URL must use http or https")
        return self


class IdentityExternalIdVerifyIn(BaseModel):
    verified: bool = True
    reason: str = Field(min_length=3, max_length=1000)


class IdentityExternalIdRemoveIn(BaseModel):
    confirmation: Literal["remove-external-identity-id"]
    reason: str = Field(min_length=3, max_length=1000)


class IdentityExternalIdOut(_Orm):
    id: uuid.UUID
    identity_id: uuid.UUID
    system: str
    namespace: str
    value: str
    normalized_value: str
    url: str | None
    metadata_json: dict
    verified_at: datetime | None
    verified_by: str | None
    created_by: str
    created_at: datetime
    updated_at: datetime


class IdentityQualityOut(BaseModel):
    grade: Literal["insufficient", "limited", "good", "strong"]
    observation_count: int
    reference_count: int
    modalities: list[ObservationModalityValue]
    project_count: int
    average_quality: float | None
    average_confirmation_confidence: float | None
    last_observed_at: datetime | None


class IdentityCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)
    description: str = ""
    scope: IdentityScopeValue = "workspace"
    tags: list[str] = Field(default_factory=list, max_length=100)
    meta: dict = Field(default_factory=dict)
    aliases: list[str] = Field(default_factory=list, max_length=100)


class IdentityPatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    status: Literal["active", "archived"] | None = None
    scope: IdentityScopeValue | None = None
    tags: list[str] | None = Field(default=None, max_length=100)
    meta: dict | None = None


class IdentityOut(_Orm):
    id: uuid.UUID
    display_name: str
    description: str
    status: IdentityStatusValue
    scope: IdentityScopeValue
    tags: list[str]
    meta: dict
    merged_into_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    aliases: list[IdentityAliasOut] = Field(default_factory=list)
    external_ids: list[IdentityExternalIdOut] = Field(default_factory=list)
    observation_count: int = 0
    reference_count: int = 0
    quality: IdentityQualityOut


class IdentityPage(BaseModel):
    items: list[IdentityOut]
    next_cursor: uuid.UUID | None = None


class IdentityPinOut(_Orm):
    id: uuid.UUID
    identity_id: uuid.UUID
    principal: str
    created_at: datetime


class IdentityObservationCreate(BaseModel):
    identity_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    media_file_id: uuid.UUID | None = None
    asset_id: uuid.UUID | None = None
    modality: ObservationModalityValue
    source_entity_type: str | None = Field(default=None, max_length=64)
    source_entity_id: uuid.UUID | None = None
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, gt=0)
    region: dict = Field(default_factory=dict)
    quality_score: float | None = Field(default=None, ge=0, le=1)
    engine_id: str | None = Field(default=None, max_length=100)
    engine_version: str | None = Field(default=None, max_length=50)
    meta: dict = Field(default_factory=dict)


class IdentityObservationOut(_Orm):
    id: uuid.UUID
    identity_id: uuid.UUID | None
    project_id: uuid.UUID | None
    media_file_id: uuid.UUID | None
    asset_id: uuid.UUID | None
    modality: ObservationModalityValue
    status: Literal["active", "invalidated"]
    source_entity_type: str | None
    source_entity_id: uuid.UUID | None
    start_ms: int | None
    end_ms: int | None
    region: dict
    quality_score: float | None
    engine_id: str | None
    engine_version: str | None
    review_tags: list[str]
    review_assigned_to: str | None
    meta: dict
    created_at: datetime
    updated_at: datetime


class IdentityObservationPage(BaseModel):
    items: list[IdentityObservationOut]
    next_cursor: uuid.UUID | None = None


class VideoIdentityCorrectionCreate(BaseModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    corrected_identity_id: uuid.UUID | None = None
    reason: str = Field(min_length=3, max_length=2000)

    @model_validator(mode="after")
    def validate_range(self):
        if self.end_ms <= self.start_ms:
            raise ValueError("end_ms must be greater than start_ms")
        return self


class VideoIdentityCorrectionRevertIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


class VideoIdentityCorrectionOut(_Orm):
    id: uuid.UUID
    source_observation_id: uuid.UUID
    project_id: uuid.UUID
    media_file_id: uuid.UUID
    previous_identity_id: uuid.UUID | None
    corrected_identity_id: uuid.UUID | None
    start_ms: int
    end_ms: int
    created_observation_ids: list[uuid.UUID]
    status: Literal["applied", "reverted"]
    reason: str
    actor: str
    reverted_by: str | None
    reverted_at: datetime | None
    created_at: datetime
    updated_at: datetime


class VideoIdentityCorrectionResult(BaseModel):
    correction: VideoIdentityCorrectionOut
    observations: list[IdentityObservationOut]


class CrossModalAssociationAnalyzeIn(BaseModel):
    minimum_overlap_ms: int = Field(default=250, ge=1, le=60000)
    minimum_temporal_coverage: float = Field(default=0.05, ge=0, le=1)
    minimum_confidence: float = Field(default=0.25, ge=0, le=1)


class CrossModalAssociationReviewIn(BaseModel):
    decision: Literal["confirmed", "rejected"]
    reason: str = Field(min_length=3, max_length=2000)


class CrossModalAssociationOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    media_file_id: uuid.UUID
    face_observation_id: uuid.UUID
    speaker_observation_id: uuid.UUID
    speaker_id: uuid.UUID
    speaker_label: str
    status: Literal["pending", "confirmed", "rejected"]
    temporal_overlap_ms: int
    temporal_coverage: float
    active_speaker_score: float
    confidence: float
    evidence: dict
    face_identity_id: uuid.UUID | None
    face_identity_name: str | None
    speaker_identity_id: uuid.UUID | None
    speaker_identity_name: str | None
    face_start_ms: int
    face_end_ms: int
    created_by: str
    reviewed_by: str | None
    reviewed_at: datetime | None
    review_reason: str
    created_at: datetime
    updated_at: datetime


class MatchAssertionCreate(BaseModel):
    candidate_identity_id: uuid.UUID
    decision: MatchDecisionValue
    score: float | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    threshold: float | None = Field(default=None, ge=0, le=1)
    model_id: str | None = Field(default=None, max_length=100)
    model_version: str | None = Field(default=None, max_length=50)
    reason: str = ""


class IdentityObservationBulkIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    action: Literal["confirm", "reject", "add_tags", "remove_tags", "assign"]
    candidate_identity_id: uuid.UUID | None = None
    tags: list[str] = Field(default_factory=list, max_length=100)
    assigned_to: str | None = Field(default=None, max_length=200)
    clear_assignment: bool = False
    reason: str = Field(default="", max_length=2000)
    confirmation: str | None = Field(default=None, max_length=100)
    dry_run: bool = False

    @model_validator(mode="after")
    def validate_bulk_observation_action(self):
        if len(self.ids) != len(set(self.ids)):
            raise ValueError("observation ids must be unique")
        if self.action in {"confirm", "reject"}:
            if self.candidate_identity_id is None:
                raise ValueError(f"{self.action} requires candidate_identity_id")
            if len(self.reason.strip()) < 3:
                raise ValueError(f"{self.action} requires a review reason")
            expected = f"{self.action}-identity-observations"
            if self.confirmation != expected:
                raise ValueError(f"confirmation must exactly equal '{expected}'")
        if self.action in {"add_tags", "remove_tags"} and not any(tag.strip() for tag in self.tags):
            raise ValueError("tag actions require at least one non-empty tag")
        if self.action == "assign":
            if self.clear_assignment == (self.assigned_to is not None):
                raise ValueError("assign requires assigned_to or clear_assignment, but not both")
            if self.assigned_to is not None and not self.assigned_to.strip():
                raise ValueError("assigned_to cannot be blank")
        return self


class IdentityNotSameCreate(BaseModel):
    other_identity_id: uuid.UUID
    reason: str = ""


class IdentityMatchAssertionOut(_Orm):
    id: uuid.UUID
    observation_id: uuid.UUID | None
    subject_identity_id: uuid.UUID | None
    candidate_identity_id: uuid.UUID
    decision: MatchDecisionValue
    source: Literal["automatic", "human", "migration"]
    score: float | None
    confidence: float | None
    threshold: float | None
    model_id: str | None
    model_version: str | None
    actor: str
    reason: str
    supersedes_id: uuid.UUID | None
    created_at: datetime


class IdentityCandidateOut(BaseModel):
    identity_id: uuid.UUID
    display_name: str
    distance: float
    confidence: float
    model_id: str
    model_version: str | None
    modality: ObservationModalityValue
    subject_observation_id: uuid.UUID
    subject_asset_id: uuid.UUID | None
    subject_media_file_id: uuid.UUID | None
    subject_start_ms: int | None
    subject_end_ms: int | None
    reference_observation_id: uuid.UUID
    reference_asset_id: uuid.UUID | None
    reference_media_file_id: uuid.UUID | None
    reference_start_ms: int | None
    reference_end_ms: int | None
    reference_quality_score: float | None


class IdentityObservationSimilarityOut(BaseModel):
    observation: IdentityObservationOut
    distance: float
    confidence: float
    model_id: str
    model_version: str | None
    assigned_identity_id: uuid.UUID | None
    assigned_display_name: str | None
    media_name: str
    source_route_decision_id: uuid.UUID
    candidate_route_decision_id: uuid.UUID
    provider_id: uuid.UUID
    evaluation_run_id: uuid.UUID
    candidate_provider_id: uuid.UUID
    candidate_evaluation_run_id: uuid.UUID


class VoiceAppearanceSimilarityOut(BaseModel):
    speaker_id: uuid.UUID
    media_file_id: uuid.UUID
    media_name: str
    identity_id: uuid.UUID | None
    identity_name: str | None
    start_ms: int | None
    end_ms: int | None
    distance: float
    confidence: float
    model_id: str
    model_version: str | None
    source_route_decision_id: uuid.UUID
    candidate_route_decision_id: uuid.UUID
    provider_id: uuid.UUID
    evaluation_run_id: uuid.UUID
    candidate_provider_id: uuid.UUID
    candidate_evaluation_run_id: uuid.UUID
    speech_seconds: float


class IdentityActivityOut(BaseModel):
    id: uuid.UUID
    action: str
    actor: str
    entity_type: str
    entity_id: str | None
    details: dict
    occurred_at: datetime


class IdentityReportOut(BaseModel):
    schema_version: Literal["identity-media-studio.identity-report.v1"]
    generated_at: datetime
    generated_by: str
    identity: IdentityOut
    observations: list[IdentityObservationOut]
    references: list[dict]
    voices: list[dict]
    activity: list[IdentityActivityOut]


class IdentityAppearanceReportCreate(BaseModel):
    project_id: uuid.UUID
    maximum_contact_sheet_items: int = Field(default=100, ge=1, le=200)


class IdentityAppearanceReelCreate(BaseModel):
    project_id: uuid.UUID
    context_ms: int = Field(default=750, ge=0, le=10_000)
    maximum_clips: int = Field(default=50, ge=1, le=100)
    maximum_clip_ms: int = Field(default=15_000, ge=500, le=120_000)
    maximum_total_ms: int = Field(default=600_000, ge=1_000, le=3_600_000)
    reason: str = Field(
        default="Identity appearance review reel",
        min_length=1,
        max_length=500,
    )


class IdentityEmbeddingCreate(BaseModel):
    model_id: str = Field(min_length=1, max_length=100)
    model_version: str | None = Field(default=None, max_length=50)
    vector: list[float] = Field(min_length=1, max_length=8192)
    normalized: bool = False
    meta: dict = Field(default_factory=dict)


class IdentityEmbeddingOut(_Orm):
    id: uuid.UUID
    observation_id: uuid.UUID
    modality: ObservationModalityValue
    model_id: str
    model_version: str | None
    dimension: int
    normalized: bool
    meta: dict
    created_at: datetime


class FaceNamingPolicyIn(BaseModel):
    enabled: bool = False
    minimum_confidence: float = Field(default=0.85, ge=0, le=1)
    clustering_distance: float = Field(default=0.35, ge=0, le=2)


class FaceNamingPolicyOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID
    enabled: bool
    minimum_confidence: float
    clustering_distance: float
    created_by: str
    created_at: datetime
    updated_at: datetime


class FaceNameSuggestionOut(_Orm):
    id: uuid.UUID
    observation_id: uuid.UUID
    candidate_identity_id: uuid.UUID
    status: Literal["pending", "applied", "dismissed", "rolled_back", "superseded"]
    distance: float
    confidence: float
    threshold: float
    model_id: str
    model_version: str | None
    route_decision_id: uuid.UUID | None
    evidence: dict
    reviewed_by: str | None
    reviewed_at: datetime | None
    rollback_reason: str
    rolled_back_at: datetime | None
    created_at: datetime
    updated_at: datetime


class FaceMatchMonitoringGroup(BaseModel):
    key: str
    label: str
    reviewed: int
    applied: int
    dismissed: int
    rolled_back: int
    proposal_dismissal_rate: float
    post_application_false_match_rate: float


class FaceMatchMonitoringOut(BaseModel):
    window_start: datetime
    window_end: datetime
    project_id: uuid.UUID | None
    total_suggestions: int
    pending: int
    reviewed: int
    applied: int
    dismissed: int
    rolled_back: int
    proposal_dismissal_rate: float
    post_application_false_match_rate: float
    alert_state: Literal["insufficient_data", "healthy", "warning", "critical"]
    minimum_sample: int
    warning_rate: float
    critical_rate: float
    by_model: list[FaceMatchMonitoringGroup]
    by_project: list[FaceMatchMonitoringGroup]
    by_confidence: list[FaceMatchMonitoringGroup]
    daily: list[FaceMatchMonitoringGroup]


class PhotoFaceOut(BaseModel):
    observation: IdentityObservationOut
    crop_asset_id: uuid.UUID | None
    assigned_identity_id: uuid.UUID | None = None
    assigned_display_name: str | None = None
    cluster: dict | None = None
    suggestions: list[FaceNameSuggestionOut] = Field(default_factory=list)


class PhotoFaceClusterMemberOut(BaseModel):
    observation_id: uuid.UUID
    media_file_id: uuid.UUID | None
    crop_asset_id: uuid.UUID | None
    quality_score: float | None
    distance_to_centroid: float
    representative: bool


class PhotoFaceClusterOut(BaseModel):
    id: uuid.UUID
    model_id: str
    model_version: str | None
    threshold: float
    member_count: int
    representative_observation_id: uuid.UUID
    members: list[PhotoFaceClusterMemberOut]


class FaceSuggestionRollbackIn(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class PhotoRedactionIn(BaseModel):
    observation_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    mode: Literal["blur", "pixelate", "black", "crop", "remove"] = "blur"
    reason: str = Field(default="", max_length=2000)


class VideoRedactionIn(BaseModel):
    observation_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    mode: Literal["blur", "pixelate", "black"] = "blur"
    reason: str = Field(default="", max_length=2000)


class TranscriptRedactionIn(BaseModel):
    analysis_asset_id: uuid.UUID
    finding_ids: list[str] = Field(min_length=1, max_length=5000)
    replacement_style: Literal["generic", "category"] = "category"
    allow_remaining_findings: bool = False
    redact_metadata: bool = False
    human_reviewed: Literal[True]
    reason: str = Field(min_length=3, max_length=2000)

    @field_validator("finding_ids")
    @classmethod
    def finding_ids_are_stable(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("finding IDs must be unique")
        if any(not re.fullmatch(r"tsf_[a-f0-9]{24}", item) for item in value):
            raise ValueError("finding IDs are invalid")
        return value


class FaceReplacementCreate(BaseModel):
    source_observation_id: uuid.UUID
    source_start_ms: int | None = Field(default=None, ge=0)
    source_end_ms: int | None = Field(default=None, gt=0)
    target_identity_id: uuid.UUID
    target_reference_id: uuid.UUID
    edit_sequence_id: uuid.UUID | None = None
    timeline_revision_id: uuid.UUID | None = None
    timeline_clip_id: uuid.UUID | None = None
    parameters: dict = Field(default_factory=dict)
    use_context: dict = Field(default_factory=dict)
    disclosure: str = Field(min_length=10, max_length=4000)
    parent_request_id: uuid.UUID | None = None
    revision_reason: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def replacement_scope_is_complete(self):
        if (self.source_start_ms is None) != (self.source_end_ms is None):
            raise ValueError("source range requires both start and end")
        if (
            self.source_start_ms is not None
            and self.source_end_ms is not None
            and self.source_end_ms <= self.source_start_ms
        ):
            raise ValueError("source range end must be greater than start")
        editor_values = (
            self.edit_sequence_id,
            self.timeline_revision_id,
            self.timeline_clip_id,
        )
        if any(value is not None for value in editor_values) and not all(
            value is not None for value in editor_values
        ):
            raise ValueError("editor binding requires sequence, revision, and clip")
        return self


class FaceReplacementPreviewOut(BaseModel):
    eligible: bool
    input_hash: str
    source_media_file_id: uuid.UUID
    source_observation_id: uuid.UUID
    source_crop_asset_id: uuid.UUID | None
    source_identity_id: uuid.UUID | None
    source_modality: Literal["photo_face", "video_face_track"]
    source_start_ms: int | None = None
    source_end_ms: int | None = None
    source_region: dict
    target_identity_id: uuid.UUID
    target_display_name: str
    target_reference_id: uuid.UUID
    target_reference_asset_id: uuid.UUID
    provider: dict | None
    blockers: list[str]
    warnings: list[str]
    disclosure: str
    parent_request_id: uuid.UUID | None = None
    revision_number: int = Field(default=1, ge=1)
    edit_sequence_id: uuid.UUID | None = None
    timeline_revision_id: uuid.UUID | None = None
    timeline_clip_id: uuid.UUID | None = None


class FaceReplacementExecuteIn(BaseModel):
    engine: str | None = Field(default=None, max_length=100)


class FaceReplacementEmergencyDisableIn(BaseModel):
    confirmation: Literal["DISABLE FACE REPLACEMENT"]
    reason: str = Field(min_length=10, max_length=2000)


class FaceReplacementOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID
    media_file_id: uuid.UUID
    source_asset_id: uuid.UUID
    source_observation_id: uuid.UUID
    source_modality: Literal["photo_face", "video_face_track"]
    source_start_ms: int | None
    source_end_ms: int | None
    source_identity_id: uuid.UUID | None
    target_identity_id: uuid.UUID
    target_reference_id: uuid.UUID
    job_id: uuid.UUID | None
    output_asset_id: uuid.UUID | None
    preview_asset_id: uuid.UUID | None
    review_thread_id: uuid.UUID | None
    edit_sequence_id: uuid.UUID | None
    timeline_revision_id: uuid.UUID | None
    timeline_clip_id: uuid.UUID | None
    integrated_timeline_revision_id: uuid.UUID | None
    editor_integration_status: Literal[
        "not_requested",
        "pending",
        "applied",
        "rebase_required",
    ]
    parent_request_id: uuid.UUID | None
    revision_number: int
    revision_reason: str
    status: Literal[
        "ready",
        "queued",
        "running",
        "succeeded",
        "failed",
        "canceled",
    ]
    parameters: dict
    use_context: dict
    disclosure: str
    requested_by: str
    error: str
    created_at: datetime
    updated_at: datetime


class PhotoSimilarOut(BaseModel):
    media: MediaOut
    relationship: Literal["near_duplicate", "burst_neighbor"]
    hash_distance: int | None
    captured_delta_ms: int | None


class IdentityReferenceCreate(BaseModel):
    observation_id: uuid.UUID
    quality_score: float | None = Field(default=None, ge=0, le=1)
    note: str = ""


class IdentityReferencePatch(BaseModel):
    status: Literal["active", "inactive", "rejected"]
    note: str | None = None


class IdentityReferenceOut(_Orm):
    id: uuid.UUID
    identity_id: uuid.UUID
    observation_id: uuid.UUID
    modality: ObservationModalityValue
    status: Literal["active", "inactive", "rejected"]
    quality_score: float | None
    confirmed_by: str
    confirmed_at: datetime
    note: str
    created_at: datetime
    updated_at: datetime


class IdentityMergeCreate(BaseModel):
    absorb_identity_id: uuid.UUID


class IdentitySplitCreate(BaseModel):
    observation_ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)
    display_name: str = Field(min_length=1, max_length=200)


class IdentityOperationOut(_Orm):
    id: uuid.UUID
    type: Literal["merge", "split"]
    status: Literal["applied", "reversed"]
    source_identity_id: uuid.UUID
    target_identity_id: uuid.UUID
    snapshot: dict
    actor: str
    created_at: datetime
    reversed_by: str | None
    reversed_at: datetime | None


class IdentityMergeOut(BaseModel):
    identity: IdentityOut
    operation: IdentityOperationOut


class IdentitySplitOut(BaseModel):
    source: IdentityOut
    created: IdentityOut
    operation: IdentityOperationOut


class AuditEventOut(_Orm):
    id: uuid.UUID
    actor: str
    action: str
    entity_type: str
    entity_id: str | None
    details: dict
    created_at: datetime


class AuditEventPage(BaseModel):
    items: list[AuditEventOut]
    next_cursor: uuid.UUID | None = None


class ExternalReviewLinkCreate(BaseModel):
    asset_id: uuid.UUID
    label: str = Field(default="External review", min_length=1, max_length=200)
    expires_in_hours: int = Field(default=72, ge=1, le=720)
    max_views: int = Field(default=25, ge=1, le=10_000)


class ExternalReviewLinkRevokeIn(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class ExternalReviewLinkOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID
    source_asset_id: uuid.UUID
    review_asset_id: uuid.UUID
    token_prefix: str
    label: str
    created_by: str
    expires_at: datetime
    max_views: int
    view_count: int
    revoked_at: datetime | None
    revoked_by: str | None
    revocation_reason: str
    created_at: datetime
    updated_at: datetime


class ExternalReviewLinkCreated(BaseModel):
    link: ExternalReviewLinkOut
    url_path: str


class AuditExportRecord(BaseModel):
    event: AuditEventOut
    previous_hash: str
    record_hash: str


class AuditExportManifest(BaseModel):
    format: Literal["identity-media-studio.audit.v1"]
    generated_at: datetime
    count: int
    first_event_id: uuid.UUID | None
    last_event_id: uuid.UUID | None
    chain_head: str
    payload_sha256: str
    signature_algorithm: Literal["hmac-sha256"]
    signature: str


class AuditExportOut(BaseModel):
    manifest: AuditExportManifest
    records: list[AuditExportRecord]


class AuditRetentionPruneIn(BaseModel):
    confirm: bool = False
    reason: str = Field(default="", max_length=2000)


class AuditRetentionOut(BaseModel):
    retention_days: int
    cutoff: datetime
    eligible_events: int
    legally_held_events: int
    deleted_events: int = 0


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
    overlap_status: Literal["none", "detected", "confirmed"] = "none"
    overlap_confidence: float | None = Field(default=None, ge=0, le=1)
    channel_index: int | None = Field(default=None, ge=0, lt=32)
    channel_label: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def overlap_confidence_requires_evidence(self):
        if self.overlap_status == "none" and self.overlap_confidence is not None:
            raise ValueError("overlap confidence requires detected or confirmed evidence")
        if (self.channel_index is None) != (self.channel_label is None):
            raise ValueError("channel index and label must be provided together")
        return self


class SegmentsSave(BaseModel):
    segments: list[SegmentIn]
    note: str = "manual edit"


class TranscriptWordOut(BaseModel):
    text: str
    start_ms: int
    end_ms: int
    confidence: float | None
    alignment: Literal["model_timestamp", "forced_alignment"]
    engine_id: str | None


class SegmentOut(_Orm):
    id: uuid.UUID
    start_ms: int
    end_ms: int
    confidence: float | None
    transcription_confidence: float | None
    overlap_status: Literal["none", "detected", "confirmed"]
    overlap_confidence: float | None
    channel_index: int | None
    channel_label: str | None
    source: str
    text: str | None
    words: list[TranscriptWordOut] = Field(default_factory=list)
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


class DiarizationOverlapIssueOut(BaseModel):
    code: Literal[
        "detected_overlap_needs_review",
        "unmarked_overlap",
        "same_speaker_overlap",
        "orphan_overlap_mark",
    ]
    segment_ids: list[str]
    speaker_labels: list[str]
    start_ms: int
    end_ms: int
    detail: str


class DiarizationOverlapQaOut(BaseModel):
    passed: bool
    issue_count: int
    overlap_pair_count: int
    detected_pair_count: int
    confirmed_pair_count: int
    total_overlap_ms: int
    issues: list[DiarizationOverlapIssueOut]


class CaptionQaIssueOut(BaseModel):
    code: Literal[
        "duration_too_short",
        "too_many_lines",
        "line_too_long",
        "reading_speed",
    ]
    segment_id: str
    start_ms: int
    end_ms: int
    detail: str
    measured: float
    limit: float


class CaptionQaOut(BaseModel):
    passed: bool
    checked_cues: int
    issue_count: int
    counts: dict[str, int]
    profile: dict[str, int | float]
    maximum_characters_per_second: float
    maximum_line_length: int
    issues: list[CaptionQaIssueOut]


class TranscriptionConfidenceQaIssueOut(BaseModel):
    code: Literal["low_transcription_confidence"]
    segment_id: str
    start_ms: int
    end_ms: int
    confidence: float
    threshold: float
    detail: str


class TranscriptionConfidenceQaOut(BaseModel):
    passed: bool
    threshold: float
    scored_segment_count: int
    unscored_segment_count: int
    issue_count: int
    issues: list[TranscriptionConfidenceQaIssueOut]


class VoiceProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""


class VoiceProfileOut(_Orm):
    id: uuid.UUID
    name: str
    description: str
    status: str
    engine_id: str | None
    has_reference_audio: bool
    global_speaker_id: uuid.UUID | None = None
    identity_id: uuid.UUID | None = None
    created_at: datetime


class VoiceTrainingSampleOut(_Orm):
    id: uuid.UUID
    voice_profile_id: uuid.UUID
    global_speaker_id: uuid.UUID
    segment_id: uuid.UUID | None
    source_revision_id: uuid.UUID | None
    media_file_id: uuid.UUID | None
    source_asset_id: uuid.UUID | None
    media_name: str | None = None
    speaker_label: str | None = None
    start_ms: int
    end_ms: int
    channel_index: int | None
    quality_score: float
    quality_grade: Literal["excellent", "good", "fair", "poor"]
    metrics: dict
    warnings: list[str]
    eligible: bool
    recommended: bool
    selection: Literal["auto", "included", "excluded"]
    selected: bool
    input_hash: str
    curated_by: str | None
    curation_note: str
    curated_at: datetime | None
    created_at: datetime
    updated_at: datetime


class VoiceTrainingSummaryOut(BaseModel):
    candidate_count: int
    eligible_count: int
    recommended_count: int
    selected_count: int
    selected_seconds: float
    average_selected_score: float | None
    grade_counts: dict[str, int]
    ready_to_train: bool
    ready_for_reference: bool
    scorer_version: str


class VoiceTrainingDataOut(BaseModel):
    profile_id: uuid.UUID
    global_speaker_id: uuid.UUID
    summary: VoiceTrainingSummaryOut
    samples: list[VoiceTrainingSampleOut]


class VoiceTrainingCurationIn(BaseModel):
    selection: Literal["auto", "included", "excluded"]
    note: str = Field(default="", max_length=2_000)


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
    provenance: dict
    created_at: datetime


class RenderWithContextOut(RenderOut):
    """A clone render annotated with where it happened, for cross-page listings."""

    media_name: str | None = None
    project_id: uuid.UUID | None = None
    project_name: str | None = None


class VoiceConversionParamsIn(BaseModel):
    pitch_shift_semitones: int = Field(default=0, ge=-24, le=24)
    index_rate: float = Field(default=0.5, ge=0, le=1)
    volume_envelope: float = Field(default=1, ge=0, le=1)
    protect: float = Field(default=0.5, ge=0, le=1)
    merge_gap_ms: int = Field(default=250, ge=0, le=2_000)
    pad_ms: int = Field(default=200, ge=0, le=1_000)
    min_span_ms: int = Field(default=300, ge=50, le=5_000)
    crossfade_ms: int = Field(default=40, ge=0, le=250)
    overlap_policy: Literal["skip", "convert_anyway"] = "skip"
    engine: str | None = Field(default=None, max_length=100)


class RenderBatchItemIn(BaseModel):
    media_file_id: uuid.UUID
    target_speaker_id: uuid.UUID
    voice_profile_id: uuid.UUID


class RenderBatchRequestIn(BaseModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    items: list[RenderBatchItemIn] = Field(min_length=1, max_length=100)
    params: VoiceConversionParamsIn = Field(default_factory=VoiceConversionParamsIn)
    expected_input_hash: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )

    @model_validator(mode="after")
    def unique_batch_targets(self):
        targets = [(item.media_file_id, item.target_speaker_id) for item in self.items]
        if len(set(targets)) != len(targets):
            raise ValueError("batch media/speaker targets must be unique")
        return self


class RenderBatchPreflightOut(BaseModel):
    ready: bool
    blockers: list[str]
    warnings: list[str]
    input_hash: str | None = None
    item_count: int = 0
    items: list[dict] = Field(default_factory=list)


class RenderBatchItemOut(BaseModel):
    id: uuid.UUID
    position: int
    media_file_id: uuid.UUID
    media_name: str
    revision_id: uuid.UUID
    target_speaker_id: uuid.UUID
    speaker_label: str
    voice_profile_id: uuid.UUID
    voice_profile_name: str
    render_id: uuid.UUID | None
    job_id: uuid.UUID | None
    output_asset_id: uuid.UUID | None
    input_hash: str
    attempt_count: int
    status: str
    progress: float
    progress_message: str
    error: str | None


class RenderBatchOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    input_hash: str
    params: dict
    created_by: str
    created_at: datetime
    updated_at: datetime
    aggregate: dict
    items: list[RenderBatchItemOut]


class SpeechControlsIn(BaseModel):
    pace: float | None = Field(default=None, ge=0.25, le=4.0)
    emotion: (
        Literal[
            "neutral",
            "calm",
            "warm",
            "joyful",
            "empathetic",
            "serious",
            "excited",
            "sad",
            "angry",
        ]
        | None
    ) = None
    style: (
        Literal[
            "conversational",
            "narration",
            "documentary",
            "commercial",
            "news",
            "audiobook",
            "character",
            "meditation",
        ]
        | None
    ) = None
    intonation: (
        Literal[
            "flat",
            "restrained",
            "natural",
            "expressive",
            "dramatic",
        ]
        | None
    ) = None
    tone: (
        Literal[
            "neutral",
            "soft",
            "warm",
            "bright",
            "dark",
            "authoritative",
        ]
        | None
    ) = None


class VoiceLabScriptIn(BaseModel):
    text: str = Field(min_length=1, max_length=4096)
    voice_profile_id: uuid.UUID
    project_id: uuid.UUID | None = None
    language: str = Field(default="en", min_length=2, max_length=35)
    voice: str = "marin"
    instructions: str = Field(default="", max_length=1000)
    speech_controls: SpeechControlsIn = Field(default_factory=SpeechControlsIn)
    pitch_shift_semitones: int = Field(default=0, ge=-24, le=24)


class VoiceLabRenderOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID | None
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
    provenance: dict
    created_at: datetime
    job: JobOut | None = None


class VoiceLabStatusOut(BaseModel):
    openai_configured: bool
    rvc_runtime_installed: bool
    ready_rvc_profiles: int
    tts_model: str
    tts_voices: list[str]
    tts_control_capabilities: dict


class VoiceLabVoicePreviewOut(BaseModel):
    voice: str
    model: str
    revision: str
    cached: bool


class VoiceModelCandidateRatingIn(BaseModel):
    label: str = Field(min_length=1, max_length=8)
    naturalness: int = Field(strict=True, ge=1, le=5)
    intelligibility: int = Field(strict=True, ge=1, le=5)
    identity_similarity: int = Field(strict=True, ge=1, le=5)
    artifact_freedom: int = Field(strict=True, ge=1, le=5)
    timing: int = Field(strict=True, ge=1, le=5)


class VoiceModelEvaluationRatingIn(BaseModel):
    ratings: list[VoiceModelCandidateRatingIn] = Field(min_length=2, max_length=4)
    preferred_label: str = Field(min_length=1, max_length=8)
    note: str = Field(default="", max_length=4_000)


class VoiceModelEvaluationRatingOut(_Orm):
    id: uuid.UUID
    reviewer: str
    blind: bool
    ratings: list[dict]
    preferred_label: str
    note: str
    created_at: datetime
    updated_at: datetime


class VoiceModelEvaluationCandidateOut(BaseModel):
    id: uuid.UUID
    label: str
    render_id: uuid.UUID
    status: str
    error: str | None
    output_asset_id: uuid.UUID | None
    automated_metrics: dict
    voice_profile_id: uuid.UUID | None = None
    profile_name: str | None = None
    engine_id: str | None = None
    model_fingerprint: str | None = None


class VoiceModelEvaluationOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID | None
    name: str
    source_asset_id: uuid.UUID
    input_hash: str
    params: dict
    status: Literal["running", "ready", "failed"]
    revealed_at: datetime | None
    revealed_by: str | None
    created_by: str
    created_at: datetime
    updated_at: datetime
    candidates: list[VoiceModelEvaluationCandidateOut]
    aggregate: dict
    provider_evidence: dict
    my_rating: VoiceModelEvaluationRatingOut | None


class DubbingAssignmentIn(BaseModel):
    speaker_id: uuid.UUID
    voice_profile_id: uuid.UUID
    carrier_voice: str = Field(default="marin", min_length=1, max_length=100)


class DubbingRequestIn(BaseModel):
    translation_asset_id: uuid.UUID
    assignments: list[DubbingAssignmentIn] = Field(min_length=1, max_length=100)
    background_mode: Literal["instrumental", "dub_only"] = "instrumental"
    background_gain: float = Field(default=1, ge=0, le=2)
    dialogue_gain: float = Field(default=1, ge=0, le=2)
    instructions: str = Field(default="", max_length=1000)
    speech_controls: SpeechControlsIn = Field(default_factory=SpeechControlsIn)
    tts_engine: str | None = Field(default=None, max_length=100)


class DubbingPreflightOut(BaseModel):
    ready: bool
    blockers: list[str]
    warnings: list[str]
    input_hash: str | None = None
    source_revision_id: uuid.UUID | None = None
    target_language: str | None = None
    translated_segment_count: int = 0
    assignments: list[dict] = Field(default_factory=list)
    pronunciation_revision: int = 0
    pronunciation_fingerprint: str | None = None


class DubbingRenderOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID
    media_file_id: uuid.UUID
    translation_asset_id: uuid.UUID
    source_revision_id: uuid.UUID
    target_language: str
    voice_assignments: list[dict]
    params: dict
    input_hash: str
    job_id: uuid.UUID | None
    output_asset_id: uuid.UUID | None
    status: str
    error: str | None
    provenance: dict
    created_at: datetime
    updated_at: datetime
    job: JobOut | None = None


PronunciationAlphabet = Literal["alias", "ipa", "arpabet", "x_sampa"]


class PronunciationEntryCreate(BaseModel):
    phrase: str = Field(min_length=1, max_length=300)
    pronunciation: str = Field(min_length=1, max_length=500)
    alphabet: PronunciationAlphabet = "alias"
    language: str = Field(default="und", min_length=2, max_length=35)
    case_sensitive: bool = False
    active: bool = True


class PronunciationEntryPatch(BaseModel):
    phrase: str | None = Field(default=None, min_length=1, max_length=300)
    pronunciation: str | None = Field(default=None, min_length=1, max_length=500)
    alphabet: PronunciationAlphabet | None = None
    language: str | None = Field(default=None, min_length=2, max_length=35)
    case_sensitive: bool | None = None
    active: bool | None = None


class PronunciationEntryOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID
    phrase: str
    pronunciation: str
    alphabet: PronunciationAlphabet
    language: str
    case_sensitive: bool
    active: bool
    revision: int
    created_by: str
    updated_by: str
    created_at: datetime
    updated_at: datetime


class PronunciationDictionaryOut(BaseModel):
    project_id: uuid.UUID
    revision: int
    fingerprint: str
    entries: list[PronunciationEntryOut]


class PronunciationPreviewIn(BaseModel):
    text: str = Field(min_length=1, max_length=4096)
    language: str = Field(default="en", min_length=2, max_length=35)


class PronunciationMatchOut(BaseModel):
    entry_id: uuid.UUID
    phrase: str
    pronunciation: str
    alphabet: PronunciationAlphabet
    language: str
    occurrences: int
    applied_to_text: bool


class PronunciationPreviewOut(BaseModel):
    project_id: uuid.UUID
    dictionary_revision: int
    dictionary_fingerprint: str
    language: str
    resolved_text: str
    matches: list[PronunciationMatchOut]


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


class ProviderOperationalLimits(BaseModel):
    max_attempts: int = Field(default=2, ge=1, le=10)
    retry_base_seconds: float = Field(default=2, ge=0.1, le=3600)
    retry_max_seconds: float = Field(default=300, ge=0.1, le=86400)
    retryable_error_codes: list[str] = Field(
        default_factory=lambda: [
            "service_temporarily_unavailable",
            "provider_rate_limited",
            "provider_unavailable",
            "worker_lost",
        ],
        max_length=50,
    )
    circuit_failure_threshold: int = Field(default=3, ge=1, le=100)
    circuit_open_seconds: int = Field(default=300, ge=1, le=86400)
    rate_limit_requests: int | None = Field(default=None, ge=1, le=1_000_000)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=86400)
    daily_budget: float | None = Field(default=None, ge=0)
    monthly_budget: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def provider_limits_are_valid(self):
        if self.retry_max_seconds < self.retry_base_seconds:
            raise ValueError("retry_max_seconds must be at least retry_base_seconds")
        if len(self.retryable_error_codes) != len(set(self.retryable_error_codes)):
            raise ValueError("retryable_error_codes must be unique")
        if any(
            not code
            or len(code) > 64
            or any(character not in "abcdefghijklmnopqrstuvwxyz0123456789_" for character in code)
            for code in self.retryable_error_codes
        ):
            raise ValueError("retryable_error_codes must use lower-case identifiers")
        return self


class ModelProviderCreate(BaseModel):
    key: str = Field(min_length=1, max_length=120, pattern=r"^[a-z0-9][a-z0-9._-]*$")
    name: str = Field(min_length=1, max_length=200)
    deployment: Literal["local", "hosted", "custom"]
    capabilities: list[str] = Field(min_length=1)
    modalities: list[str] = Field(default_factory=list)
    version: str = Field(min_length=1, max_length=100)
    checksum: str | None = Field(default=None, max_length=128)
    source: str = Field(default="", max_length=500)
    license: str = Field(default="", max_length=200)
    hardware: dict = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)
    model_card: dict = Field(default_factory=dict)
    setup_requirements: list[str] = Field(default_factory=list)
    latency_ms: float | None = Field(default=None, ge=0)
    cost_per_unit: float | None = Field(default=None, ge=0)
    quota: dict = Field(default_factory=dict)
    operational_limits: ProviderOperationalLimits = Field(default_factory=ProviderOperationalLimits)
    policy_eligibility: dict = Field(default_factory=dict)
    data_locations: list[str] = Field(default_factory=list)


class ModelProviderPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    lifecycle: Literal["draft", "evaluating", "active", "deprecated", "disabled"] | None = None
    capabilities: list[str] | None = None
    modalities: list[str] | None = None
    version: str | None = Field(default=None, min_length=1, max_length=100)
    checksum: str | None = Field(default=None, max_length=128)
    source: str | None = Field(default=None, max_length=500)
    license: str | None = Field(default=None, max_length=200)
    hardware: dict | None = None
    limitations: list[str] | None = None
    model_card: dict | None = None
    setup_requirements: list[str] | None = None
    readiness: str | None = Field(default=None, max_length=32)
    health: str | None = Field(default=None, max_length=32)
    latency_ms: float | None = Field(default=None, ge=0)
    cost_per_unit: float | None = Field(default=None, ge=0)
    quota: dict | None = None
    operational_limits: ProviderOperationalLimits | None = None
    policy_eligibility: dict | None = None
    data_locations: list[str] | None = None
    enabled: bool | None = None


class ModelProviderOut(_Orm):
    id: uuid.UUID
    key: str
    name: str
    deployment: Literal["local", "hosted", "custom"]
    lifecycle: Literal["draft", "evaluating", "active", "deprecated", "disabled"]
    capabilities: list[str]
    modalities: list[str]
    version: str
    checksum: str | None
    source: str
    license: str
    hardware: dict
    limitations: list[str]
    model_card: dict
    setup_requirements: list[str]
    readiness: str
    health: str
    latency_ms: float | None
    cost_per_unit: float | None
    quota: dict
    operational_limits: dict
    policy_eligibility: dict
    data_locations: list[str]
    enabled: bool
    consecutive_failures: int
    circuit_open_until: datetime | None
    promoted_evaluation_run_id: uuid.UUID | None
    created_by: str
    created_at: datetime
    updated_at: datetime


class EvaluationDatasetCreate(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    version: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    capabilities: list[str] = Field(min_length=1)
    modalities: list[str] = Field(default_factory=list)
    ground_truth_asset_id: uuid.UUID | None = None
    checksum: str | None = Field(default=None, max_length=128)
    source: str = Field(default="", max_length=500)
    license: str = Field(default="", max_length=200)
    cohorts: dict = Field(default_factory=dict)
    provenance: dict = Field(default_factory=dict)


class EvaluationDatasetOut(_Orm):
    id: uuid.UUID
    key: str
    version: str
    name: str
    description: str
    capabilities: list[str]
    modalities: list[str]
    ground_truth_asset_id: uuid.UUID | None
    checksum: str | None
    source: str
    license: str
    cohorts: dict
    provenance: dict
    created_by: str
    created_at: datetime
    updated_at: datetime


class EvaluationRunCreate(BaseModel):
    provider_id: uuid.UUID
    dataset_id: uuid.UUID
    capability: str = Field(min_length=1, max_length=100)
    thresholds: dict = Field(default_factory=dict)
    parameters: dict = Field(default_factory=dict)
    seed: int | None = None
    hardware: dict = Field(default_factory=dict)
    lineage: dict = Field(default_factory=dict)
    shadow: bool = False


class EvaluationAdversarialTest(BaseModel):
    category: Literal["bias", "false_match", "spoofing", "safety", "adversarial"]
    suite: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=100)
    samples: int = Field(ge=1)
    passed: bool
    metrics: dict = Field(default_factory=dict)
    findings: list[str] = Field(default_factory=list)


class EvaluationRunFinalize(BaseModel):
    metrics: dict
    cohort_metrics: dict = Field(default_factory=dict)
    human_rubric: dict = Field(default_factory=dict)
    calibration: dict = Field(default_factory=dict)
    adversarial_tests: list[EvaluationAdversarialTest] = Field(default_factory=list)


class EvaluationShadowGraduateIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


class EvaluationRunOut(_Orm):
    id: uuid.UUID
    provider_id: uuid.UUID
    dataset_id: uuid.UUID
    capability: str
    status: Literal["draft", "running", "passed", "failed"]
    metrics: dict
    cohort_metrics: dict
    thresholds: dict
    parameters: dict
    seed: int | None
    hardware: dict
    lineage: dict
    human_rubric: dict
    calibration: dict
    adversarial_tests: list[dict]
    evidence_status: Literal["pending", "complete", "incomplete", "conformance"]
    evidence_failures: list[str]
    evidence_warnings: list[str]
    shadow: bool
    reviewed_by: str | None
    reviewed_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    created_by: str
    created_at: datetime


class EvaluationRequirementOut(BaseModel):
    capability: str
    required_metrics: list[str]
    required_cohort_dimensions: list[str]
    requires_calibration: bool
    calibration_fields: list[str]
    required_adversarial_categories: list[str]
    required_human_rubric_dimensions: list[str]
    minimum_human_reviewers: int
    description: str


class EvaluationMetricComparison(BaseModel):
    metric: str
    left: float | None
    right: float | None
    delta: float | None
    preferred: Literal["left", "right", "tie", "unknown"]
    direction: Literal["higher", "lower", "unknown"]


class EvaluationComparisonOut(BaseModel):
    left_run_id: uuid.UUID
    right_run_id: uuid.UUID
    provider_ids: list[uuid.UUID]
    dataset_id: uuid.UUID
    capability: str
    metrics: list[EvaluationMetricComparison]
    left_cohort_metrics: dict
    right_cohort_metrics: dict
    left_human_rubric: dict
    right_human_rubric: dict
    warnings: list[str]


class ProviderPromoteIn(BaseModel):
    evaluation_run_id: uuid.UUID


class ProviderRollbackIn(BaseModel):
    evaluation_run_id: uuid.UUID
    reason: str = Field(min_length=3, max_length=1000)


class ProviderLifecycleChangeIn(BaseModel):
    lifecycle: Literal["deprecated", "disabled"]
    reason: str = Field(min_length=3, max_length=1000)


class ProviderCacheEvictIn(BaseModel):
    confirmation: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=3, max_length=1000)


class ProviderCachePrewarmIn(BaseModel):
    confirmation: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=3, max_length=1000)
    lane: Literal["cpu", "gpu"] = "gpu"
    params: dict = Field(default_factory=dict)

    @field_validator("params")
    @classmethod
    def validate_params(cls, value: dict) -> dict:
        if len(value) > 20:
            raise ValueError("prewarm params may contain at most 20 keys")
        sensitive = {
            str(key)
            for key in value
            if any(
                marker in str(key).casefold()
                for marker in ("secret", "token", "password", "api_key", "credential")
            )
        }
        if sensitive:
            raise ValueError(f"prewarm params may not contain credentials: {sorted(sensitive)}")
        try:
            encoded = json.dumps(value, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise ValueError("prewarm params must be JSON serializable") from exc
        if len(encoded.encode("utf-8")) > 8_192:
            raise ValueError("prewarm params may not exceed 8192 encoded bytes")
        return value


class ProviderCacheEvictionOut(BaseModel):
    provider_id: uuid.UUID
    provider_key: str
    evicted: bool
    scope: Literal["runtime_memory"]
    engine_version: str


class ProviderCircuitResetIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


def _validated_routing_constraints(constraints: dict) -> dict:
    """Validate the policy controls consumed by provider routing."""
    for key in ("max_latency_ms", "max_cost_per_unit", "daily_budget", "monthly_budget"):
        value = constraints.get(key)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0
        ):
            raise ValueError(f"{key} must be a non-negative number")
    rate_limit = constraints.get("rate_limit_requests")
    if rate_limit is not None and (
        isinstance(rate_limit, bool)
        or not isinstance(rate_limit, int)
        or not 1 <= rate_limit <= 1_000_000
    ):
        raise ValueError("rate_limit_requests must be an integer between 1 and 1000000")
    rate_window = constraints.get("rate_limit_window_seconds")
    if rate_window is not None and (
        isinstance(rate_window, bool)
        or not isinstance(rate_window, int)
        or not 1 <= rate_window <= 86400
    ):
        raise ValueError("rate_limit_window_seconds must be an integer between 1 and 86400")
    locations = constraints.get("allowed_data_locations")
    if locations is not None and (
        not isinstance(locations, list)
        or not locations
        or any(not isinstance(value, str) or not value.strip() for value in locations)
    ):
        raise ValueError("allowed_data_locations must be a non-empty list of strings")
    return constraints


class RoutingPolicyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    project_id: uuid.UUID | None = None
    capability: str = Field(min_length=1, max_length=100)
    mode: Literal["preferred", "ordered_fallback", "local_only"]
    preferred_provider_id: uuid.UUID | None = None
    fallback_provider_ids: list[uuid.UUID] = Field(default_factory=list)
    constraints: dict = Field(default_factory=dict)
    active: bool = True

    @model_validator(mode="after")
    def routing_constraints_are_valid(self):
        self.constraints = _validated_routing_constraints(self.constraints)
        return self


class RoutingPolicyPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    mode: Literal["preferred", "ordered_fallback", "local_only"] | None = None
    preferred_provider_id: uuid.UUID | None = None
    fallback_provider_ids: list[uuid.UUID] | None = None
    constraints: dict | None = None
    active: bool | None = None

    @model_validator(mode="after")
    def routing_constraints_are_valid(self):
        if self.constraints is not None:
            self.constraints = _validated_routing_constraints(self.constraints)
        return self


class RoutingPolicyOut(_Orm):
    id: uuid.UUID
    name: str
    project_id: uuid.UUID | None
    capability: str
    mode: Literal["preferred", "ordered_fallback", "local_only"]
    preferred_provider_id: uuid.UUID | None
    fallback_provider_ids: list[str]
    constraints: dict
    active: bool
    created_by: str
    created_at: datetime
    updated_at: datetime


class RouteSimulationIn(BaseModel):
    capability: str = Field(min_length=1, max_length=100)
    project_id: uuid.UUID | None = None
    context: dict = Field(default_factory=dict)
    request_id: str | None = Field(default=None, max_length=100)
    persist: bool = True


class RouteDecisionOut(_Orm):
    id: uuid.UUID
    request_id: str
    context_hash: str
    project_id: uuid.UUID | None
    capability: str
    routing_policy_id: uuid.UUID | None
    selected_provider_id: uuid.UUID | None
    evaluation_run_id: uuid.UUID | None
    mode: str
    candidates: list[dict]
    reasons: list[str]
    context: dict
    created_at: datetime


class RouteSimulationOut(BaseModel):
    decision: RouteDecisionOut
    selected_provider: ModelProviderOut | None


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


class ReadinessDependencyOut(BaseModel):
    status: Literal["ready", "unavailable"]
    latency_ms: float
    backend: str | None = None


class EngineReadinessOut(BaseModel):
    id: str
    task: str
    status: Literal["ready", "unavailable"]


class ReadinessOut(BaseModel):
    status: Literal["ready", "not_ready"]
    version: str
    dependencies: dict[str, ReadinessDependencyOut]
    engines: list[EngineReadinessOut]
    capabilities: dict[str, bool]


class TimelineEffect(BaseModel):
    type: Literal[
        "transform",
        "crop",
        "opacity",
        "speed",
        "blur",
        "pixelate",
        "volume",
        "pan",
        "fade",
        "title",
        "speech_mute",
    ]
    parameters: dict = Field(default_factory=dict)
    enabled: bool = True


class TimelineTransition(BaseModel):
    type: Literal["cut", "dissolve", "dip_to_black", "audio_crossfade"] = "cut"
    duration_ms: int = Field(default=0, ge=0, le=10000)


class TimelineClip(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    media_file_id: uuid.UUID
    asset_id: uuid.UUID | None = None
    name: str = Field(default="", max_length=400)
    source_start_frame: int | None = Field(default=None, ge=0)
    source_end_frame: int | None = Field(default=None, gt=0)
    timeline_start_frame: int | None = Field(default=None, ge=0)
    # Version 1 compatibility. New revisions are normalized to integer frames.
    source_start_ms: int | None = Field(default=None, ge=0)
    source_end_ms: int | None = Field(default=None, gt=0)
    timeline_start_ms: int | None = Field(default=None, ge=0)
    enabled: bool = True
    effects: list[TimelineEffect] = Field(default_factory=list)
    transition_in: TimelineTransition = Field(default_factory=TimelineTransition)
    transition_out: TimelineTransition = Field(default_factory=TimelineTransition)
    metadata: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def source_range_is_valid(self):
        frame_values = (
            self.source_start_frame,
            self.source_end_frame,
            self.timeline_start_frame,
        )
        millisecond_values = (
            self.source_start_ms,
            self.source_end_ms,
            self.timeline_start_ms,
        )
        if not all(value is not None for value in frame_values) and not all(
            value is not None for value in millisecond_values
        ):
            raise ValueError("clip must include a complete frame or millisecond position set")
        if all(value is not None for value in frame_values):
            if self.source_end_frame <= self.source_start_frame:
                raise ValueError("clip source_end_frame must be greater than source_start_frame")
        elif self.source_end_ms <= self.source_start_ms:
            raise ValueError("clip source_end_ms must be greater than source_start_ms")
        return self


class TimelineTrack(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    kind: Literal["video", "audio", "caption", "overlay", "automation"]
    name: str = Field(min_length=1, max_length=200)
    order: int = Field(default=0, ge=0)
    muted: bool = False
    locked: bool = False
    clips: list[TimelineClip] = Field(default_factory=list)
    automation: list[dict] = Field(default_factory=list)


class TimelineCaption(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    start_frame: int = Field(ge=0)
    end_frame: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=4000)
    language: str | None = Field(default=None, max_length=32)
    speaker_identity_id: uuid.UUID | None = None
    position: Literal["bottom", "top"] = "bottom"
    metadata: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def frame_range_is_valid(self):
        if self.end_frame <= self.start_frame:
            raise ValueError("caption end_frame must be greater than start_frame")
        return self


class TimelineChapter(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    start_frame: int = Field(ge=0)
    end_frame: int = Field(gt=0)
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=4000)
    metadata: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def frame_range_is_valid(self):
        if self.end_frame <= self.start_frame:
            raise ValueError("chapter end_frame must be greater than start_frame")
        self.title = self.title.strip()
        if not self.title:
            raise ValueError("chapter title cannot be blank")
        return self


class TimelineSnapshot(BaseModel):
    schema_version: Literal[1, 2] = 2
    frame_rate_num: int | None = Field(default=None, ge=1, le=240000)
    frame_rate_den: int | None = Field(default=None, ge=1, le=100000)
    tracks: list[TimelineTrack] = Field(default_factory=list, max_length=128)
    markers: list[dict] = Field(default_factory=list)
    captions: list[TimelineCaption] = Field(default_factory=list, max_length=10000)
    chapters: list[TimelineChapter] = Field(default_factory=list, max_length=1000)
    comments: list[dict] = Field(default_factory=list)
    safe_areas: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def clip_ids_are_unique(self):
        if (self.frame_rate_num is None) != (self.frame_rate_den is None):
            raise ValueError("timeline frame rate requires both numerator and denominator")
        if self.schema_version == 2 and self.frame_rate_num is None:
            raise ValueError("timeline schema v2 requires a frame rate")
        clip_ids = [clip.id for track in self.tracks for clip in track.clips]
        if len(clip_ids) != len(set(clip_ids)):
            raise ValueError("timeline clip ids must be unique")
        chapter_ids = [chapter.id for chapter in self.chapters]
        if len(chapter_ids) != len(set(chapter_ids)):
            raise ValueError("timeline chapter ids must be unique")
        ordered_chapters = sorted(
            self.chapters,
            key=lambda chapter: (chapter.start_frame, chapter.end_frame, chapter.id),
        )
        for previous, current in pairwise(ordered_chapters):
            if current.start_frame < previous.end_frame:
                raise ValueError("timeline chapters cannot overlap")
        return self


class EditProjectCreate(BaseModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    sequence_name: str = Field(default="Main sequence", min_length=1, max_length=200)
    width: int = Field(default=1920, ge=16, le=8192)
    height: int = Field(default=1080, ge=16, le=8192)
    frame_rate_num: int = Field(default=30000, ge=1, le=240000)
    frame_rate_den: int = Field(default=1001, ge=1, le=100000)
    audio_sample_rate: int = Field(default=48000, ge=8000, le=192000)


class EditProjectOut(_Orm):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    created_by: str
    settings: dict
    created_at: datetime
    updated_at: datetime


class EditSequenceOut(_Orm):
    id: uuid.UUID
    edit_project_id: uuid.UUID
    name: str
    width: int
    height: int
    frame_rate_num: int
    frame_rate_den: int
    audio_sample_rate: int
    current_revision_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class TimelineRevisionOut(_Orm):
    id: uuid.UUID
    sequence_id: uuid.UUID
    parent_id: uuid.UUID | None
    revision: int
    author: str
    note: str
    input_hash: str
    snapshot: TimelineSnapshot
    created_at: datetime


class TimelineRevisionSummaryOut(BaseModel):
    id: uuid.UUID
    revision: int
    author: str
    note: str
    input_hash: str
    created_at: datetime


class TimelineRevisionChangeOut(BaseModel):
    category: Literal[
        "track",
        "clip",
        "caption",
        "chapter",
        "marker",
        "comment",
        "safe_area",
    ]
    action: Literal["added", "removed", "modified"]
    entity_id: str | None
    label: str
    fields: dict
    track_id: str | None = None
    track_name: str | None = None


class TimelineRevisionComparisonOut(BaseModel):
    sequence_id: uuid.UUID
    base: TimelineRevisionSummaryOut
    target: TimelineRevisionSummaryOut
    change_count: int
    added: int
    removed: int
    modified: int
    categories: dict[str, int]
    changes: list[TimelineRevisionChangeOut]


class EditProjectDetailOut(BaseModel):
    edit_project: EditProjectOut
    sequences: list[EditSequenceOut]
    current_revisions: dict[uuid.UUID, TimelineRevisionOut | None]
    latest_render_assets: dict[uuid.UUID, AssetOut | None]


class TimelineRevisionCreate(BaseModel):
    expected_revision: int = Field(ge=1)
    snapshot: TimelineSnapshot
    note: str = Field(default="", max_length=2000)


class TimelineRestoreIn(BaseModel):
    revision: int = Field(ge=1)
    note: str = Field(default="Restore timeline revision", max_length=2000)


class EdlImportIn(BaseModel):
    expected_revision: int = Field(ge=1)
    edl: str = Field(min_length=1, max_length=2_000_000)
    note: str = Field(default="Import CMX 3600 EDL", max_length=2000)


class FcpxmlImportIn(BaseModel):
    expected_revision: int = Field(ge=1)
    fcpxml: str = Field(min_length=1, max_length=2_000_000)
    source_map: dict[str, uuid.UUID] = Field(default_factory=dict)
    note: str = Field(default="Import FCPXML", max_length=2000)

    @model_validator(mode="after")
    def source_map_is_bounded(self):
        if len(self.source_map) > 1000:
            raise ValueError("FCPXML source_map cannot exceed 1,000 assets")
        if any(not key or len(key) > 1000 for key in self.source_map):
            raise ValueError("FCPXML source_map keys must contain 1–1,000 characters")
        return self


class SequenceRenderIn(BaseModel):
    revision_id: uuid.UUID | None = None
    preset: Literal[
        "review_720p",
        "web_1080p",
        "source_size",
        "archive_master",
        "social_vertical_1080",
        "social_square_1080",
        "proxy_540p",
        "audio_only",
    ] = "web_1080p"
    caption_mode: Literal["none", "sidecar", "burn_in"] = "sidecar"
    scope_type: Literal["full", "clip", "chapter"] = "full"
    scope_id: uuid.UUID | None = None
    reason: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def scope_is_consistent(self):
        if self.scope_type == "full" and self.scope_id is not None:
            raise ValueError("full sequence renders cannot include a scope_id")
        if self.scope_type != "full" and self.scope_id is None:
            raise ValueError("clip and chapter renders require a scope_id")
        return self


class SequenceRenderPresetOut(BaseModel):
    id: str
    label: str
    category: Literal["master", "review", "web", "archive", "social", "proxy", "audio"]
    description: str
    output_kind: Literal["video", "audio"]
    width: int | None
    height: int | None
    extension: str
    content_type: str
    video_codec: str
    audio_codec: str


class SemanticIndexCreate(BaseModel):
    project_id: uuid.UUID
    engine: str | None = Field(default=None, min_length=1, max_length=120)
    max_documents: int = Field(default=20_000, ge=1, le=100_000)
    external_processing_allowed: bool = False
    allowed_data_locations: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("allowed_data_locations")
    @classmethod
    def semantic_locations_are_bounded(cls, value: list[str]) -> list[str]:
        normalized = [item.strip().casefold() for item in value if item.strip()]
        if len(normalized) != len(set(normalized)):
            raise ValueError("allowed_data_locations must be unique")
        if any(len(item) > 100 for item in normalized):
            raise ValueError("allowed_data_locations entries must be at most 100 characters")
        return normalized


class SemanticIndexEntryOut(BaseModel):
    provider_id: uuid.UUID
    provider_key: str
    evaluation_run_id: uuid.UUID
    engine_id: str
    engine_version: str
    embedding_count: int
    indexed_at: datetime | None


class SemanticIndexStatusOut(BaseModel):
    project_id: uuid.UUID
    document_count: int
    fresh_document_count: int
    stale_document_count: int
    indexes: list[SemanticIndexEntryOut]


class SearchFeedbackIn(BaseModel):
    token: str = Field(min_length=20, max_length=2000)
    action: Literal["opened", "useful", "not_useful"]


class SearchFeedbackOut(BaseModel):
    recorded: bool
    opened: bool
    judgment: Literal["useful", "not_useful"] | None


class SearchQualityBreakdownOut(BaseModel):
    opened: int
    useful: int
    not_useful: int


class SearchQualityOut(BaseModel):
    days: int
    query_pages: int
    zero_result_pages: int
    result_impressions: int
    opened_results: int
    judged_results: int
    useful_results: int
    not_useful_results: int
    click_through_rate: float | None
    useful_rate: float | None
    mean_reciprocal_open_rank: float | None
    by_kind: dict[str, SearchQualityBreakdownOut]
