"""Studio V4 data model (PLAN.md §4).

Conventions:
- UUID primary keys, timezone-aware timestamps.
- Enums stored as VARCHAR + CHECK (native_enum=False) for painless migrations.
- Embeddings are pgvector columns, 256-dim (WeSpeaker ResNet34-LM space).
"""

import enum
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from studio.db.base import Base

EMBEDDING_DIM = 256
SEMANTIC_EMBEDDING_DIM = 384


def _enum(e: type[enum.Enum]) -> sa.Enum:
    return sa.Enum(e, native_enum=False, length=32, values_callable=lambda x: [m.value for m in x])


class MediaStatus(enum.StrEnum):
    UPLOADED = "uploaded"
    INGESTING = "ingesting"
    READY = "ready"
    ERROR = "error"


class ImportConflictType(enum.StrEnum):
    EXACT_DUPLICATE = "exact_duplicate"
    FILENAME_COLLISION = "filename_collision"


class ImportConflictStatus(enum.StrEnum):
    PENDING = "pending"
    RESOLVED = "resolved"


class ImportConflictResolution(enum.StrEnum):
    KEEP_EXISTING = "keep_existing"
    IMPORT_NEW = "import_new"
    ATTACH_SIDECARS = "attach_sidecars"


class MediaKind(enum.StrEnum):
    UNKNOWN = "unknown"
    AUDIO = "audio"
    IMAGE = "image"
    VIDEO = "video"
    COMPOUND = "compound"


class CaptureKind(enum.StrEnum):
    PODCAST = "podcast"
    MEETING = "meeting"
    INTERVIEW = "interview"
    CAMERA = "camera"
    SCREEN = "screen"
    VOICE_NOTE = "voice_note"


class CaptureStatus(enum.StrEnum):
    DRAFT = "draft"
    RECORDING = "recording"
    PAUSED = "paused"
    STOPPED = "stopped"
    UPLOADING = "uploading"
    COMPLETED = "completed"
    FAILED = "failed"
    ABANDONED = "abandoned"


class MediaStreamType(enum.StrEnum):
    AUDIO = "audio"
    VIDEO = "video"
    CAPTION = "caption"
    DATA = "data"
    METADATA = "metadata"
    TIMECODE = "timecode"


class RenditionRole(enum.StrEnum):
    ORIGINAL = "original"
    PROXY = "proxy"
    THUMBNAIL = "thumbnail"
    KEYFRAME = "keyframe"
    CROP = "crop"
    WAVEFORM = "waveform"
    CAPTION = "caption"
    ANALYSIS = "analysis"
    OUTPUT = "output"


class PrivacyMode(enum.StrEnum):
    PRESERVE = "preserve"
    STRIP_SENSITIVE = "strip_sensitive"
    STRIP_ALL = "strip_all"


class IntegrityStatus(enum.StrEnum):
    PENDING = "pending"
    VERIFIED = "verified"
    MISSING = "missing"
    CORRUPT = "corrupt"


class CollectionKind(enum.StrEnum):
    MANUAL = "manual"
    SMART = "smart"


class QuarantineStatus(enum.StrEnum):
    QUARANTINED = "quarantined"
    RESTORED = "restored"
    DELETED = "deleted"


class ProviderDeployment(enum.StrEnum):
    LOCAL = "local"
    HOSTED = "hosted"
    CUSTOM = "custom"


class ProviderLifecycle(enum.StrEnum):
    DRAFT = "draft"
    EVALUATING = "evaluating"
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    DISABLED = "disabled"


class EvaluationRunStatus(enum.StrEnum):
    DRAFT = "draft"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"


class RoutingMode(enum.StrEnum):
    PREFERRED = "preferred"
    ORDERED_FALLBACK = "ordered_fallback"
    LOCAL_ONLY = "local_only"


class JobStatus(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"


class Lane(enum.StrEnum):
    GPU = "gpu"
    CPU = "cpu"


class JobType(enum.StrEnum):
    INGEST = "ingest"
    SEPARATE = "separate"
    DIARIZE = "diarize"
    TRANSCRIBE = "transcribe"
    RESTORE_AUDIO = "restore_audio"
    NORMALIZE_AUDIO = "normalize_audio"
    ANALYZE_AUDIO_EVENTS = "analyze_audio_events"
    ANALYZE_TRANSCRIPT_SAFETY = "analyze_transcript_safety"
    REDACT_TRANSCRIPT = "redact_transcript"
    TRANSLATE_TRANSCRIPT = "translate_transcript"
    DUB_MEDIA = "dub_media"
    ANALYZE_VOICE_TRAINING_DATA = "analyze_voice_training_data"
    BUILD_VOICE_REFERENCE = "build_voice_reference"
    DIARIZE_TRANSCRIBE = "diarize_transcribe"
    MATCH_SPEAKERS = "match_speakers"
    INDEX_SEMANTIC_SEARCH = "index_semantic_search"
    EXPORT_SPEAKERS = "export_speakers"
    REPLACE_VOICE = "replace_voice"
    TRAIN_VOICE = "train_voice"
    VOICE_LAB = "voice_lab"
    ANALYZE_PHOTO = "analyze_photo"
    REDACT_PHOTO = "redact_photo"
    ANALYZE_VIDEO = "analyze_video"
    RENDER_SEQUENCE = "render_sequence"
    RENDER_APPEARANCE_REEL = "render_appearance_reel"
    FACE_REPLACEMENT = "face_replacement"
    REDACT_VIDEO = "redact_video"
    PREWARM_MODEL = "prewarm_model"


class AssetKind(enum.StrEnum):
    SOURCE = "source"
    MASTER_WAV = "master_wav"
    PROXY_WAV = "proxy_wav"
    AUDIO_CHANNEL = "audio_channel"
    RESTORED_AUDIO = "restored_audio"
    NORMALIZED_AUDIO = "normalized_audio"
    AUDIO_EVENT_ANALYSIS = "audio_event_analysis"
    TRANSCRIPT_SAFETY_ANALYSIS = "transcript_safety_analysis"
    REDACTED_TRANSCRIPT = "redacted_transcript"
    TRANSLATED_TRANSCRIPT = "translated_transcript"
    DUBBED_AUDIO = "dubbed_audio"
    DUBBED_MEDIA = "dubbed_media"
    PEAKS = "peaks"
    VOCAL_STEM = "vocal_stem"
    INSTRUMENTAL_STEM = "instrumental_stem"
    TRANSCRIPT = "transcript"
    EXPORT_BUNDLE = "export_bundle"
    CLONE_MIX = "clone_mix"
    VOICE_REFERENCE = "voice_reference"
    VOICE_MODEL = "voice_model"
    VOICE_LAB_SOURCE = "voice_lab_source"
    VOICE_LAB_OUTPUT = "voice_lab_output"
    CAPTION_SOURCE = "caption_source"
    METADATA_SIDECAR = "metadata_sidecar"
    PHOTO_PREVIEW = "photo_preview"
    THUMBNAIL = "thumbnail"
    IDENTITY_CROP = "identity_crop"
    PHOTO_ANALYSIS = "photo_analysis"
    PHOTO_REDACTION = "photo_redaction"
    VIDEO_PROXY = "video_proxy"
    HLS_PLAYLIST = "hls_playlist"
    HLS_SEGMENT = "hls_segment"
    POSTER_FRAME = "poster_frame"
    FILMSTRIP = "filmstrip"
    VIDEO_THUMBNAIL = "video_thumbnail"
    KEYFRAME_INDEX = "keyframe_index"
    SCENE_INDEX = "scene_index"
    VIDEO_ANALYSIS = "video_analysis"
    SEQUENCE_RENDER = "sequence_render"
    APPEARANCE_REEL = "appearance_reel"
    FACE_REPLACEMENT_OUTPUT = "face_replacement_output"
    FACE_REPLACEMENT_PREVIEW = "face_replacement_preview"
    VIDEO_REDACTION = "video_redaction"
    REVIEW_PROXY = "review_proxy"


class SegmentSource(enum.StrEnum):
    AUTO = "auto"
    HUMAN = "human"


class VoiceProfileStatus(enum.StrEnum):
    ENROLLING = "enrolling"
    READY = "ready"
    DISABLED = "disabled"


class RenderStatus(enum.StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"


class VoiceLabMode(enum.StrEnum):
    UPLOAD = "upload"
    SCRIPT = "script"


class UserRole(enum.StrEnum):
    ADMIN = "admin"
    MEMBER = "member"


class IdentityStatus(enum.StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    MERGED = "merged"


class IdentityScope(enum.StrEnum):
    WORKSPACE = "workspace"
    PROJECT = "project"
    RESTRICTED = "restricted"
    PRIVATE = "private"


class ObservationModality(enum.StrEnum):
    AUDIO_SPEAKER = "audio_speaker"
    PHOTO_FACE = "photo_face"
    VIDEO_FACE_TRACK = "video_face_track"
    VOICE_REFERENCE = "voice_reference"
    MANUAL = "manual"


class ObservationStatus(enum.StrEnum):
    ACTIVE = "active"
    INVALIDATED = "invalidated"


class MatchDecision(enum.StrEnum):
    CANDIDATE = "candidate"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    NOT_SAME = "not_same"


class MatchSource(enum.StrEnum):
    AUTOMATIC = "automatic"
    HUMAN = "human"
    MIGRATION = "migration"


class IdentityReferenceStatus(enum.StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    REJECTED = "rejected"


class FaceNameSuggestionStatus(enum.StrEnum):
    PENDING = "pending"
    APPLIED = "applied"
    DISMISSED = "dismissed"
    ROLLED_BACK = "rolled_back"
    SUPERSEDED = "superseded"


class IdentityOperationType(enum.StrEnum):
    MERGE = "merge"
    SPLIT = "split"


class IdentityOperationStatus(enum.StrEnum):
    APPLIED = "applied"
    REVERSED = "reversed"


class ReviewState(enum.StrEnum):
    DRAFT = "draft"
    NEEDS_REVIEW = "needs_review"
    REVIEWED = "reviewed"
    REJECTED = "rejected"
    PUBLISHED = "published"


class TimestampMixin:
    # Python-side defaults populate the attributes at flush so a freshly created object
    # can be serialized without an async lazy-load of a server-computed value (which raises
    # MissingGreenlet during synchronous serialization). The server_default is retained for
    # non-ORM inserts, and the DB schema is unchanged.
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(sa.Uuid, primary_key=True, default=uuid.uuid4)


class Project(TimestampMixin, Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(sa.String(200), unique=True)
    description: Mapped[str] = mapped_column(sa.Text, default="")
    settings: Mapped[dict] = mapped_column(JSONB, default=dict)

    media_files: Mapped[list["MediaFile"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        sa.Index(
            "ix_projects_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
    )


class ResumableUploadSession(TimestampMixin, Base):
    """Owned, expiring upload reservation coordinated across API processes."""

    __tablename__ = "resumable_upload_sessions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
    )
    owner_key: Mapped[str] = mapped_column(sa.String(128), index=True)
    details: Mapped[dict] = mapped_column("metadata", JSONB, default=dict)
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger)
    uploaded_bytes: Mapped[int] = mapped_column(sa.BigInteger, default=0)
    chunk_size: Mapped[int] = mapped_column(sa.Integer)
    expires_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )

    __table_args__ = (
        sa.CheckConstraint(
            "size_bytes > 0",
            name="resumable_upload_size_positive",
        ),
        sa.CheckConstraint(
            "uploaded_bytes >= 0 AND uploaded_bytes <= size_bytes",
            name="resumable_upload_progress_valid",
        ),
        sa.CheckConstraint(
            "chunk_size > 0",
            name="resumable_upload_chunk_size_positive",
        ),
        sa.Index(
            "ix_resumable_upload_active_quota",
            "project_id",
            "expires_at",
        ),
    )


class CaptureSession(TimestampMixin, Base):
    """Browser recording control plane and immutable media linkage."""

    __tablename__ = "capture_sessions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
    )
    media_file_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="SET NULL"),
        index=True,
    )
    title: Mapped[str] = mapped_column(sa.String(300))
    kind: Mapped[CaptureKind] = mapped_column(_enum(CaptureKind), index=True)
    status: Mapped[CaptureStatus] = mapped_column(
        _enum(CaptureStatus),
        default=CaptureStatus.DRAFT,
        index=True,
    )
    participants: Mapped[list] = mapped_column(JSONB, default=list)
    sources: Mapped[dict] = mapped_column(JSONB, default=dict)
    capture_settings: Mapped[dict] = mapped_column(JSONB, default=dict)
    client_info: Mapped[dict] = mapped_column(JSONB, default=dict)
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by: Mapped[str] = mapped_column(sa.String(200), index=True)
    version: Mapped[int] = mapped_column(sa.Integer, default=1)
    started_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    stopped_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))

    __table_args__ = (
        sa.CheckConstraint("version >= 1", name="capture_session_version_positive"),
        sa.UniqueConstraint("media_file_id"),
    )


class PronunciationDictionary(TimestampMixin, Base):
    """Monotonic revision counter for a project's pronunciation entries."""

    __tablename__ = "pronunciation_dictionaries"

    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        primary_key=True,
    )
    revision: Mapped[int] = mapped_column(sa.Integer, default=0)
    created_by: Mapped[str] = mapped_column(sa.String(200))
    updated_by: Mapped[str] = mapped_column(sa.String(200))

    __table_args__ = (
        sa.CheckConstraint(
            "revision >= 0",
            name="pronunciation_dictionary_revision_nonnegative",
        ),
    )


class PronunciationEntry(TimestampMixin, Base):
    """A project-scoped alias or provider-native phoneme hint."""

    __tablename__ = "pronunciation_entries"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey(
            "pronunciation_dictionaries.project_id",
            ondelete="CASCADE",
        ),
        index=True,
    )
    phrase: Mapped[str] = mapped_column(sa.String(300))
    normalized_phrase: Mapped[str] = mapped_column(sa.String(300))
    pronunciation: Mapped[str] = mapped_column(sa.String(500))
    alphabet: Mapped[str] = mapped_column(sa.String(20), default="alias")
    language: Mapped[str] = mapped_column(sa.String(35), default="und")
    case_sensitive: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    active: Mapped[bool] = mapped_column(sa.Boolean, default=True, index=True)
    revision: Mapped[int] = mapped_column(sa.Integer, default=1)
    created_by: Mapped[str] = mapped_column(sa.String(200))
    updated_by: Mapped[str] = mapped_column(sa.String(200))

    __table_args__ = (
        sa.UniqueConstraint(
            "project_id",
            "language",
            "normalized_phrase",
            "alphabet",
            "case_sensitive",
            name="uq_pronunciation_entry_scope",
        ),
        sa.CheckConstraint(
            "alphabet IN ('alias', 'ipa', 'arpabet', 'x_sampa')",
            name="pronunciation_entry_alphabet_valid",
        ),
        sa.CheckConstraint(
            "revision > 0",
            name="pronunciation_entry_revision_positive",
        ),
    )


class EditProject(TimestampMixin, Base):
    __tablename__ = "edit_projects"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(sa.String(200))
    created_by: Mapped[str] = mapped_column(sa.String(200))
    settings: Mapped[dict] = mapped_column(JSONB, default=dict)

    sequences: Mapped[list["EditSequence"]] = relationship(
        back_populates="edit_project",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (sa.UniqueConstraint("project_id", "name", name="uq_edit_project_name"),)


class EditSequence(TimestampMixin, Base):
    __tablename__ = "edit_sequences"

    id: Mapped[uuid.UUID] = _uuid_pk()
    edit_project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("edit_projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(sa.String(200))
    width: Mapped[int] = mapped_column(sa.Integer, default=1920)
    height: Mapped[int] = mapped_column(sa.Integer, default=1080)
    frame_rate_num: Mapped[int] = mapped_column(sa.Integer, default=30000)
    frame_rate_den: Mapped[int] = mapped_column(sa.Integer, default=1001)
    audio_sample_rate: Mapped[int] = mapped_column(sa.Integer, default=48000)
    current_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey(
            "timeline_revisions.id",
            use_alter=True,
            name="fk_edit_sequence_current_revision",
            ondelete="SET NULL",
        )
    )

    edit_project: Mapped[EditProject] = relationship(back_populates="sequences")
    revisions: Mapped[list["TimelineRevision"]] = relationship(
        back_populates="sequence",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="TimelineRevision.sequence_id",
    )
    current_revision: Mapped["TimelineRevision | None"] = relationship(
        foreign_keys=[current_revision_id],
        post_update=True,
    )

    __table_args__ = (
        sa.UniqueConstraint("edit_project_id", "name", name="uq_edit_sequence_name"),
        sa.CheckConstraint(
            "width > 0 AND height > 0",
            name="edit_sequence_dimensions_positive",
        ),
        sa.CheckConstraint(
            "frame_rate_num > 0 AND frame_rate_den > 0",
            name="edit_sequence_frame_rate_positive",
        ),
        sa.CheckConstraint(
            "audio_sample_rate > 0",
            name="edit_sequence_audio_rate_positive",
        ),
    )


class TimelineRevision(Base):
    __tablename__ = "timeline_revisions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    sequence_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("edit_sequences.id", ondelete="CASCADE"), index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("timeline_revisions.id", ondelete="SET NULL"), index=True
    )
    revision: Mapped[int] = mapped_column(sa.Integer)
    author: Mapped[str] = mapped_column(sa.String(200))
    note: Mapped[str] = mapped_column(sa.Text, default="")
    input_hash: Mapped[str] = mapped_column(sa.String(64))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )

    sequence: Mapped[EditSequence] = relationship(
        back_populates="revisions",
        foreign_keys=[sequence_id],
    )
    parent: Mapped["TimelineRevision | None"] = relationship(
        remote_side="TimelineRevision.id",
        foreign_keys=[parent_id],
    )

    __table_args__ = (
        sa.UniqueConstraint(
            "sequence_id",
            "revision",
            name="uq_timeline_sequence_revision",
        ),
        sa.CheckConstraint("revision > 0", name="timeline_revision_positive"),
    )


class ReviewThread(TimestampMixin, Base):
    """A project-scoped production review task over media, identity, or timeline work."""

    __tablename__ = "review_threads"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    media_file_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"), index=True
    )
    sequence_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("edit_sequences.id", ondelete="CASCADE"), index=True
    )
    identity_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="SET NULL"), index=True
    )
    subject_type: Mapped[str] = mapped_column(sa.String(64), default="project")
    subject_id: Mapped[str | None] = mapped_column(sa.String(200))
    title: Mapped[str] = mapped_column(sa.String(300))
    description: Mapped[str] = mapped_column(sa.Text, default="")
    state: Mapped[ReviewState] = mapped_column(
        _enum(ReviewState), default=ReviewState.DRAFT, index=True
    )
    assigned_to: Mapped[str | None] = mapped_column(sa.String(200), index=True)
    due_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), index=True)
    start_ms: Mapped[int | None] = mapped_column(sa.Integer)
    end_ms: Mapped[int | None] = mapped_column(sa.Integer)
    region: Mapped[dict | None] = mapped_column(JSONB)
    created_by: Mapped[str] = mapped_column(sa.String(200), index=True)
    version: Mapped[int] = mapped_column(sa.Integer, default=1)
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)

    comments: Mapped[list["ReviewComment"]] = relationship(
        back_populates="thread",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    activity: Mapped[list["ReviewActivity"]] = relationship(
        back_populates="thread",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        sa.CheckConstraint("version > 0", name="review_thread_version_positive"),
        sa.CheckConstraint(
            "start_ms IS NULL OR start_ms >= 0",
            name="review_thread_start_nonnegative",
        ),
        sa.CheckConstraint(
            "end_ms IS NULL OR (start_ms IS NOT NULL AND end_ms > start_ms)",
            name="review_thread_span_valid",
        ),
    )


class ReviewComment(Base):
    __tablename__ = "review_comments"

    id: Mapped[uuid.UUID] = _uuid_pk()
    thread_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("review_threads.id", ondelete="CASCADE"), index=True
    )
    author: Mapped[str] = mapped_column(sa.String(200), index=True)
    body: Mapped[str] = mapped_column(sa.Text)
    mentions: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
    )

    thread: Mapped[ReviewThread] = relationship(back_populates="comments")


class ReviewActivity(Base):
    __tablename__ = "review_activity"

    id: Mapped[uuid.UUID] = _uuid_pk()
    thread_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("review_threads.id", ondelete="CASCADE"), index=True
    )
    actor: Mapped[str] = mapped_column(sa.String(200), index=True)
    action: Mapped[str] = mapped_column(sa.String(64), index=True)
    from_state: Mapped[ReviewState | None] = mapped_column(_enum(ReviewState))
    to_state: Mapped[ReviewState | None] = mapped_column(_enum(ReviewState))
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
    )

    thread: Mapped[ReviewThread] = relationship(back_populates="activity")


class MediaFile(TimestampMixin, Base):
    __tablename__ = "media_files"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    display_name: Mapped[str] = mapped_column(sa.String(400))
    original_filename: Mapped[str] = mapped_column(sa.String(400), default="")
    kind: Mapped[MediaKind] = mapped_column(_enum(MediaKind), default=MediaKind.UNKNOWN, index=True)
    mime_type: Mapped[str | None] = mapped_column(sa.String(200))
    sha256: Mapped[str] = mapped_column(sa.String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger)
    probe: Mapped[dict] = mapped_column(JSONB, default=dict)
    duration_ms: Mapped[int | None] = mapped_column(sa.Integer)
    captured_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), index=True)
    orientation: Mapped[int | None] = mapped_column(sa.Integer)
    gps: Mapped[dict] = mapped_column(JSONB, default=dict)
    source_metadata: Mapped[dict] = mapped_column(JSONB, default=dict)
    privacy_mode: Mapped[PrivacyMode] = mapped_column(
        _enum(PrivacyMode), default=PrivacyMode.PRESERVE
    )
    tags: Mapped[list] = mapped_column(JSONB, default=list)
    favorite: Mapped[bool] = mapped_column(sa.Boolean, default=False, index=True)
    external_ids: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[MediaStatus] = mapped_column(_enum(MediaStatus), default=MediaStatus.UPLOADED)
    error: Mapped[str | None] = mapped_column(sa.Text)
    current_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("segment_revisions.id", use_alter=True, ondelete="SET NULL")
    )

    project: Mapped[Project] = relationship(back_populates="media_files")
    assets: Mapped[list["Asset"]] = relationship(
        back_populates="media_file",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="Asset.media_file_id",
    )
    streams: Mapped[list["MediaStream"]] = relationship(
        back_populates="media_file",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    renditions: Mapped[list["MediaRendition"]] = relationship(
        back_populates="media_file",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        sa.UniqueConstraint("project_id", "sha256", name="uq_media_project_sha"),
        sa.Index(
            "ix_media_files_display_name_trgm",
            "display_name",
            postgresql_using="gin",
            postgresql_ops={"display_name": "gin_trgm_ops"},
        ),
    )


class MediaImportConflict(TimestampMixin, Base):
    """Durable human review for bulk-import duplicates and filename collisions."""

    __tablename__ = "media_import_conflicts"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    existing_media_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="SET NULL"), index=True
    )
    result_media_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="SET NULL"), index=True
    )
    type: Mapped[ImportConflictType] = mapped_column(
        _enum(ImportConflictType), index=True
    )
    status: Mapped[ImportConflictStatus] = mapped_column(
        _enum(ImportConflictStatus),
        default=ImportConflictStatus.PENDING,
        index=True,
    )
    source_path: Mapped[str] = mapped_column(sa.String(2000))
    source_name: Mapped[str] = mapped_column(sa.String(400))
    source_path_digest: Mapped[str] = mapped_column(sa.String(64), index=True)
    incoming_sha256: Mapped[str] = mapped_column(sa.String(64), index=True)
    incoming_size_bytes: Mapped[int] = mapped_column(sa.BigInteger)
    sidecars: Mapped[list] = mapped_column(JSONB, default=list)
    import_options: Mapped[dict] = mapped_column(JSONB, default=dict)
    detected_by: Mapped[str] = mapped_column(sa.String(200), index=True)
    resolution: Mapped[ImportConflictResolution | None] = mapped_column(
        _enum(ImportConflictResolution)
    )
    resolution_note: Mapped[str] = mapped_column(sa.Text, default="")
    resolved_by: Mapped[str | None] = mapped_column(sa.String(200), index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )

    __table_args__ = (
        sa.CheckConstraint(
            "length(source_path_digest) = 64 AND length(incoming_sha256) = 64",
            name="media_import_conflict_digests_valid",
        ),
        sa.CheckConstraint(
            "incoming_size_bytes >= 0",
            name="media_import_conflict_size_nonnegative",
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND resolution IS NULL AND resolved_by IS NULL "
            "AND resolved_at IS NULL) OR "
            "(status = 'resolved' AND resolution IS NOT NULL "
            "AND resolved_by IS NOT NULL AND resolved_at IS NOT NULL)",
            name="media_import_conflict_resolution_state_valid",
        ),
        sa.Index(
            "ix_media_import_conflicts_review",
            "project_id",
            "status",
            "created_at",
        ),
    )


asset_parents = sa.Table(
    "asset_parents",
    Base.metadata,
    sa.Column(
        "child_id", sa.Uuid, sa.ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True
    ),
    sa.Column(
        "parent_id", sa.Uuid, sa.ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True
    ),
)


class Asset(Base):
    __tablename__ = "assets"

    id: Mapped[uuid.UUID] = _uuid_pk()
    # Nullable: voice-profile reference audio is workspace-scoped, not project-scoped.
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    media_file_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[AssetKind] = mapped_column(_enum(AssetKind), index=True)
    uri: Mapped[str] = mapped_column(sa.String(500))
    storage_backend: Mapped[str] = mapped_column(sa.String(64), default="local", index=True)
    encrypted: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    encryption_key_id: Mapped[str | None] = mapped_column(sa.String(200))
    integrity_status: Mapped[IntegrityStatus] = mapped_column(
        _enum(IntegrityStatus), default=IntegrityStatus.PENDING, index=True
    )
    last_verified_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True), index=True
    )
    sha256: Mapped[str] = mapped_column(sa.String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger)
    params_hash: Mapped[str | None] = mapped_column(sa.String(64), index=True)
    engine_id: Mapped[str | None] = mapped_column(sa.String(100))
    engine_version: Mapped[str | None] = mapped_column(sa.String(50))
    producer_job_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("jobs.id", ondelete="SET NULL")
    )
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
    )

    media_file: Mapped[MediaFile | None] = relationship(
        back_populates="assets", foreign_keys=[media_file_id]
    )
    parents: Mapped[list["Asset"]] = relationship(
        secondary=asset_parents,
        primaryjoin=id == asset_parents.c.child_id,
        secondaryjoin=id == asset_parents.c.parent_id,
    )


class MediaStream(TimestampMixin, Base):
    """One typed stream discovered inside a media container."""

    __tablename__ = "media_streams"

    id: Mapped[uuid.UUID] = _uuid_pk()
    media_file_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="SET NULL"), index=True
    )
    stream_index: Mapped[int] = mapped_column(sa.Integer)
    type: Mapped[MediaStreamType] = mapped_column(_enum(MediaStreamType), index=True)
    codec: Mapped[str | None] = mapped_column(sa.String(100))
    language: Mapped[str | None] = mapped_column(sa.String(32), index=True)
    duration_ms: Mapped[int | None] = mapped_column(sa.Integer)
    time_base_num: Mapped[int | None] = mapped_column(sa.Integer)
    time_base_den: Mapped[int | None] = mapped_column(sa.Integer)
    frame_rate_num: Mapped[int | None] = mapped_column(sa.Integer)
    frame_rate_den: Mapped[int | None] = mapped_column(sa.Integer)
    width: Mapped[int | None] = mapped_column(sa.Integer)
    height: Mapped[int | None] = mapped_column(sa.Integer)
    sample_rate: Mapped[int | None] = mapped_column(sa.Integer)
    channels: Mapped[int | None] = mapped_column(sa.Integer)
    color_space: Mapped[str | None] = mapped_column(sa.String(100))
    metadata_json: Mapped[dict] = mapped_column("metadata", JSONB, default=dict)

    media_file: Mapped[MediaFile] = relationship(back_populates="streams")

    __table_args__ = (
        sa.UniqueConstraint(
            "media_file_id",
            "stream_index",
            name="uq_media_stream_file_index",
        ),
        sa.CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0",
            name="media_stream_duration_nonnegative",
        ),
    )


class MediaRendition(TimestampMixin, Base):
    """A typed, non-destructive representation derived from a media item."""

    __tablename__ = "media_renditions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    media_file_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="CASCADE"), index=True
    )
    parent_rendition_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_renditions.id", ondelete="SET NULL"), index=True
    )
    role: Mapped[RenditionRole] = mapped_column(_enum(RenditionRole), index=True)
    mime_type: Mapped[str | None] = mapped_column(sa.String(200))
    width: Mapped[int | None] = mapped_column(sa.Integer)
    height: Mapped[int | None] = mapped_column(sa.Integer)
    duration_ms: Mapped[int | None] = mapped_column(sa.Integer)
    start_ms: Mapped[int | None] = mapped_column(sa.Integer)
    end_ms: Mapped[int | None] = mapped_column(sa.Integer)
    region: Mapped[dict] = mapped_column(JSONB, default=dict)
    transform: Mapped[dict] = mapped_column(JSONB, default=dict)
    metadata_policy: Mapped[PrivacyMode] = mapped_column(
        _enum(PrivacyMode), default=PrivacyMode.PRESERVE
    )

    media_file: Mapped[MediaFile] = relationship(back_populates="renditions")

    __table_args__ = (
        sa.UniqueConstraint("asset_id", name="uq_media_renditions_asset_id"),
        sa.CheckConstraint(
            "start_ms IS NULL OR start_ms >= 0",
            name="media_rendition_start_nonnegative",
        ),
        sa.CheckConstraint(
            "end_ms IS NULL OR (start_ms IS NOT NULL AND end_ms > start_ms)",
            name="media_rendition_span_valid",
        ),
    )


media_collection_items = sa.Table(
    "media_collection_items",
    Base.metadata,
    sa.Column(
        "collection_id",
        sa.Uuid,
        sa.ForeignKey("media_collections.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "media_file_id",
        sa.Uuid,
        sa.ForeignKey("media_files.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column(
        "added_at",
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
)


class MediaCollection(TimestampMixin, Base):
    __tablename__ = "media_collections"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(sa.String(200))
    description: Mapped[str] = mapped_column(sa.Text, default="")
    kind: Mapped[CollectionKind] = mapped_column(
        _enum(CollectionKind), default=CollectionKind.MANUAL, index=True
    )
    query: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by: Mapped[str] = mapped_column(sa.String(200))

    __table_args__ = (
        sa.UniqueConstraint("project_id", "name", name="uq_media_collection_project_name"),
    )


class StorageQuarantine(Base):
    """Recoverable holding record for a blob found outside database lineage."""

    __tablename__ = "storage_quarantine"

    id: Mapped[uuid.UUID] = _uuid_pk()
    original_uri: Mapped[str] = mapped_column(sa.String(1000), index=True)
    quarantined_uri: Mapped[str] = mapped_column(sa.String(1000), unique=True)
    storage_backend: Mapped[str] = mapped_column(sa.String(64), index=True)
    sha256: Mapped[str] = mapped_column(sa.String(64), index=True)
    size_bytes: Mapped[int | None] = mapped_column(sa.BigInteger)
    reason: Mapped[str] = mapped_column(sa.String(400))
    actor: Mapped[str] = mapped_column(sa.String(200))
    status: Mapped[QuarantineStatus] = mapped_column(
        _enum(QuarantineStatus), default=QuarantineStatus.QUARANTINED, index=True
    )
    quarantined_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
    )
    restored_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))


class ModelProvider(TimestampMixin, Base):
    """Versioned operator record for a local model, hosted API, or custom deployment."""

    __tablename__ = "model_providers"

    id: Mapped[uuid.UUID] = _uuid_pk()
    key: Mapped[str] = mapped_column(sa.String(120), unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(200))
    deployment: Mapped[ProviderDeployment] = mapped_column(_enum(ProviderDeployment), index=True)
    lifecycle: Mapped[ProviderLifecycle] = mapped_column(
        _enum(ProviderLifecycle),
        default=ProviderLifecycle.DRAFT,
        index=True,
    )
    capabilities: Mapped[list] = mapped_column(JSONB, default=list)
    modalities: Mapped[list] = mapped_column(JSONB, default=list)
    version: Mapped[str] = mapped_column(sa.String(100))
    checksum: Mapped[str | None] = mapped_column(sa.String(128))
    source: Mapped[str] = mapped_column(sa.String(500), default="")
    license: Mapped[str] = mapped_column(sa.String(200), default="")
    hardware: Mapped[dict] = mapped_column(JSONB, default=dict)
    limitations: Mapped[list] = mapped_column(JSONB, default=list)
    model_card: Mapped[dict] = mapped_column(JSONB, default=dict)
    setup_requirements: Mapped[list] = mapped_column(JSONB, default=list)
    readiness: Mapped[str] = mapped_column(sa.String(32), default="unknown", index=True)
    health: Mapped[str] = mapped_column(sa.String(32), default="unknown", index=True)
    latency_ms: Mapped[float | None] = mapped_column(sa.Float)
    cost_per_unit: Mapped[float | None] = mapped_column(sa.Float)
    quota: Mapped[dict] = mapped_column(JSONB, default=dict)
    operational_limits: Mapped[dict] = mapped_column(JSONB, default=dict)
    policy_eligibility: Mapped[dict] = mapped_column(JSONB, default=dict)
    data_locations: Mapped[list] = mapped_column(JSONB, default=list)
    enabled: Mapped[bool] = mapped_column(sa.Boolean, default=False, index=True)
    consecutive_failures: Mapped[int] = mapped_column(sa.Integer, default=0)
    circuit_open_until: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True), index=True
    )
    promoted_evaluation_run_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    created_by: Mapped[str] = mapped_column(sa.String(200))


class EvaluationDataset(TimestampMixin, Base):
    __tablename__ = "evaluation_datasets"

    id: Mapped[uuid.UUID] = _uuid_pk()
    key: Mapped[str] = mapped_column(sa.String(120), index=True)
    version: Mapped[str] = mapped_column(sa.String(100))
    name: Mapped[str] = mapped_column(sa.String(200))
    description: Mapped[str] = mapped_column(sa.Text, default="")
    capabilities: Mapped[list] = mapped_column(JSONB, default=list)
    modalities: Mapped[list] = mapped_column(JSONB, default=list)
    ground_truth_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="SET NULL"), index=True
    )
    checksum: Mapped[str | None] = mapped_column(sa.String(128))
    source: Mapped[str] = mapped_column(sa.String(500), default="")
    license: Mapped[str] = mapped_column(sa.String(200), default="")
    cohorts: Mapped[dict] = mapped_column(JSONB, default=dict)
    provenance: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by: Mapped[str] = mapped_column(sa.String(200))

    __table_args__ = (
        sa.UniqueConstraint(
            "key",
            "version",
            name="uq_evaluation_dataset_key_version",
        ),
    )


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    provider_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("model_providers.id", ondelete="CASCADE"), index=True
    )
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("evaluation_datasets.id", ondelete="RESTRICT"), index=True
    )
    capability: Mapped[str] = mapped_column(sa.String(100), index=True)
    status: Mapped[EvaluationRunStatus] = mapped_column(
        _enum(EvaluationRunStatus),
        default=EvaluationRunStatus.DRAFT,
        index=True,
    )
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict)
    cohort_metrics: Mapped[dict] = mapped_column(JSONB, default=dict)
    thresholds: Mapped[dict] = mapped_column(JSONB, default=dict)
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict)
    seed: Mapped[int | None] = mapped_column(sa.BigInteger)
    hardware: Mapped[dict] = mapped_column(JSONB, default=dict)
    lineage: Mapped[dict] = mapped_column(JSONB, default=dict)
    human_rubric: Mapped[dict] = mapped_column(JSONB, default=dict)
    calibration: Mapped[dict] = mapped_column(JSONB, default=dict)
    adversarial_tests: Mapped[list] = mapped_column(JSONB, default=list)
    evidence_status: Mapped[str] = mapped_column(sa.String(20), default="pending", index=True)
    evidence_failures: Mapped[list] = mapped_column(JSONB, default=list)
    evidence_warnings: Mapped[list] = mapped_column(JSONB, default=list)
    shadow: Mapped[bool] = mapped_column(sa.Boolean, default=False, index=True)
    reviewed_by: Mapped[str | None] = mapped_column(sa.String(200))
    reviewed_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    created_by: Mapped[str] = mapped_column(sa.String(200))
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )


class RoutingPolicy(TimestampMixin, Base):
    __tablename__ = "routing_policies"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(sa.String(200))
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    capability: Mapped[str] = mapped_column(sa.String(100), index=True)
    mode: Mapped[RoutingMode] = mapped_column(_enum(RoutingMode), index=True)
    preferred_provider_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("model_providers.id", ondelete="SET NULL"), index=True
    )
    fallback_provider_ids: Mapped[list] = mapped_column(JSONB, default=list)
    constraints: Mapped[dict] = mapped_column(JSONB, default=dict)
    active: Mapped[bool] = mapped_column(sa.Boolean, default=True, index=True)
    created_by: Mapped[str] = mapped_column(sa.String(200))


class RouteDecision(Base):
    __tablename__ = "route_decisions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    request_id: Mapped[str] = mapped_column(sa.String(100), index=True)
    context_hash: Mapped[str] = mapped_column(sa.String(64), index=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )
    capability: Mapped[str] = mapped_column(sa.String(100), index=True)
    routing_policy_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("routing_policies.id", ondelete="SET NULL"), index=True
    )
    selected_provider_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("model_providers.id", ondelete="SET NULL"), index=True
    )
    evaluation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("evaluation_runs.id", ondelete="SET NULL"), index=True
    )
    mode: Mapped[str] = mapped_column(sa.String(32))
    candidates: Mapped[list] = mapped_column(JSONB, default=list)
    reasons: Mapped[list] = mapped_column(JSONB, default=list)
    context: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
        index=True,
    )


class ProviderUsage(Base):
    __tablename__ = "provider_usage"

    id: Mapped[uuid.UUID] = _uuid_pk()
    route_decision_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("route_decisions.id", ondelete="CASCADE"), index=True
    )
    provider_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("model_providers.id", ondelete="RESTRICT"), index=True
    )
    capability: Mapped[str] = mapped_column(sa.String(100), index=True)
    attempt: Mapped[int] = mapped_column(sa.Integer, default=1)
    units: Mapped[float] = mapped_column(sa.Float, default=0)
    cost: Mapped[float] = mapped_column(sa.Float, default=0)
    latency_ms: Mapped[float | None] = mapped_column(sa.Float)
    success: Mapped[bool] = mapped_column(sa.Boolean, default=True, index=True)
    error_code: Mapped[str | None] = mapped_column(sa.String(100))
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
        index=True,
    )

    __table_args__ = (
        sa.CheckConstraint("attempt > 0", name="provider_usage_attempt_positive"),
        sa.UniqueConstraint(
            "route_decision_id",
            "attempt",
            name="uq_provider_usage_route_attempt",
        ),
    )


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    type: Mapped[JobType] = mapped_column(_enum(JobType))
    status: Mapped[JobStatus] = mapped_column(_enum(JobStatus), default=JobStatus.QUEUED)
    lane: Mapped[Lane] = mapped_column(_enum(Lane), default=Lane.CPU)
    priority: Mapped[int] = mapped_column(sa.Integer, default=0)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    progress: Mapped[float] = mapped_column(sa.Float, default=0.0)
    progress_message: Mapped[str] = mapped_column(sa.String(400), default="")
    error: Mapped[str | None] = mapped_column(sa.Text)
    error_code: Mapped[str | None] = mapped_column(sa.String(64))
    error_remediation: Mapped[str | None] = mapped_column(sa.Text)
    error_is_transient: Mapped[bool | None] = mapped_column(sa.Boolean)
    attempts: Mapped[int] = mapped_column(sa.Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(sa.Integer, default=2, server_default="2")
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    media_file_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"), index=True
    )
    worker_id: Mapped[str | None] = mapped_column(sa.String(100))
    heartbeat_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    queued_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
    )
    available_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )
    started_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    resolution: Mapped[str | None] = mapped_column(sa.String(32))
    resolved_by_job_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("jobs.id", ondelete="SET NULL")
    )
    retry_of_job_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("jobs.id", ondelete="SET NULL")
    )
    route_decision_ids: Mapped[list] = mapped_column(JSONB, default=list)

    __table_args__ = (
        sa.Index(
            "ix_jobs_claim",
            "lane",
            "priority",
            "available_at",
            "queued_at",
            postgresql_where=sa.text("status = 'queued'"),
        ),
        sa.Index(
            "ix_jobs_unresolved_failures",
            "finished_at",
            postgresql_where=sa.text("status = 'failed' AND resolved_at IS NULL"),
        ),
    )


class WorkflowRecipe(TimestampMixin, Base):
    """Versioned, project-scoped sequence of allow-listed processing actions."""

    __tablename__ = "workflow_recipes"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
    )
    name: Mapped[str] = mapped_column(sa.String(160))
    description: Mapped[str] = mapped_column(sa.Text, default="")
    version: Mapped[int] = mapped_column(sa.Integer, default=1)
    steps: Mapped[list] = mapped_column(JSONB, default=list)
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True, index=True)
    created_by: Mapped[str] = mapped_column(sa.String(200))

    __table_args__ = (
        sa.UniqueConstraint(
            "project_id",
            "name",
            name="uq_workflow_recipe_project_name",
        ),
        sa.CheckConstraint("version > 0", name="workflow_recipe_version_positive"),
    )


class WorkflowSchedule(TimestampMixin, Base):
    """Cron schedule bound to a recipe and an optional project media target."""

    __tablename__ = "workflow_schedules"

    id: Mapped[uuid.UUID] = _uuid_pk()
    recipe_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("workflow_recipes.id", ondelete="CASCADE"),
        index=True,
    )
    name: Mapped[str] = mapped_column(sa.String(160))
    cron_expression: Mapped[str] = mapped_column(sa.String(120))
    timezone: Mapped[str] = mapped_column(sa.String(100), default="UTC")
    target_media_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"),
        index=True,
    )
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True, index=True)
    next_run_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    last_run_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    last_status: Mapped[str | None] = mapped_column(sa.String(32))
    last_error: Mapped[str] = mapped_column(sa.Text, default="")
    consecutive_failures: Mapped[int] = mapped_column(sa.Integer, default=0)
    created_by: Mapped[str] = mapped_column(sa.String(200))

    __table_args__ = (
        sa.UniqueConstraint(
            "recipe_id",
            "name",
            name="uq_workflow_schedule_recipe_name",
        ),
        sa.CheckConstraint(
            "consecutive_failures >= 0",
            name="workflow_schedule_failures_nonnegative",
        ),
    )


class WorkflowRun(TimestampMixin, Base):
    """Immutable recipe snapshot and durable lifecycle for one workflow execution."""

    __tablename__ = "workflow_runs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    recipe_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("workflow_recipes.id", ondelete="SET NULL"),
        index=True,
    )
    schedule_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("workflow_schedules.id", ondelete="SET NULL"),
        index=True,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
    )
    media_file_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="SET NULL"),
        index=True,
    )
    trigger: Mapped[str] = mapped_column(sa.String(16))
    status: Mapped[str] = mapped_column(sa.String(32), default="queued", index=True)
    recipe_snapshot: Mapped[dict] = mapped_column(JSONB)
    created_by: Mapped[str] = mapped_column(sa.String(200))
    scheduled_for: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    started_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    error: Mapped[str] = mapped_column(sa.Text, default="")

    __table_args__ = (
        sa.UniqueConstraint(
            "schedule_id",
            "scheduled_for",
            name="uq_workflow_run_schedule_occurrence",
        ),
        sa.CheckConstraint(
            "trigger IN ('manual', 'scheduled', 'retry')",
            name="workflow_run_trigger_valid",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', "
            "'completed_with_errors', 'failed', 'canceled')",
            name="workflow_run_status_valid",
        ),
    )


class WorkflowRunStep(TimestampMixin, Base):
    """Per-step state with a link to the ordinary Studio job."""

    __tablename__ = "workflow_run_steps"

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"),
        index=True,
    )
    step_order: Mapped[int] = mapped_column(sa.Integer)
    step_key: Mapped[str] = mapped_column(sa.String(80))
    name: Mapped[str] = mapped_column(sa.String(160))
    action: Mapped[str] = mapped_column(sa.String(32))
    preset: Mapped[str] = mapped_column(sa.String(64))
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict)
    continue_on_error: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    status: Mapped[str] = mapped_column(sa.String(16), default="pending", index=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("jobs.id", ondelete="SET NULL"),
        index=True,
    )
    started_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    error: Mapped[str] = mapped_column(sa.Text, default="")

    __table_args__ = (
        sa.UniqueConstraint(
            "run_id",
            "step_order",
            name="uq_workflow_run_step_order",
        ),
        sa.UniqueConstraint(
            "run_id",
            "step_key",
            name="uq_workflow_run_step_key",
        ),
        sa.CheckConstraint("step_order >= 0", name="workflow_step_order_nonnegative"),
        sa.CheckConstraint(
            "action IN ('process_media', 'process_project')",
            name="workflow_step_action_valid",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'canceled')",
            name="workflow_step_status_valid",
        ),
    )


class SegmentRevision(Base):
    __tablename__ = "segment_revisions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    media_file_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"), index=True
    )
    rev: Mapped[int] = mapped_column(sa.Integer)
    author: Mapped[str] = mapped_column(sa.String(200), default="system")
    note: Mapped[str] = mapped_column(sa.String(400), default="")
    has_diarization: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    has_transcription: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    transcription_mode: Mapped[str | None] = mapped_column(sa.String(32))
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
    )

    segments: Mapped[list["Segment"]] = relationship(
        back_populates="revision", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (sa.UniqueConstraint("media_file_id", "rev", name="uq_revision_media_rev"),)


class Segment(Base):
    __tablename__ = "segments"

    id: Mapped[uuid.UUID] = _uuid_pk()
    revision_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("segment_revisions.id", ondelete="CASCADE"), index=True
    )
    start_ms: Mapped[int] = mapped_column(sa.Integer)
    end_ms: Mapped[int] = mapped_column(sa.Integer)
    speaker_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("speakers.id", ondelete="SET NULL"), index=True
    )
    confidence: Mapped[float | None] = mapped_column(sa.Float)
    transcription_confidence: Mapped[float | None] = mapped_column(sa.Float)
    overlap_status: Mapped[str] = mapped_column(
        sa.String(16),
        default="none",
        server_default="none",
    )
    overlap_confidence: Mapped[float | None] = mapped_column(sa.Float)
    channel_index: Mapped[int | None] = mapped_column(sa.Integer)
    channel_label: Mapped[str | None] = mapped_column(sa.String(100))
    source: Mapped[SegmentSource] = mapped_column(_enum(SegmentSource), default=SegmentSource.AUTO)
    text: Mapped[str | None] = mapped_column(sa.Text)
    words: Mapped[list] = mapped_column(JSONB, default=list)

    revision: Mapped[SegmentRevision] = relationship(back_populates="segments")
    speaker: Mapped["Speaker | None"] = relationship()

    __table_args__ = (
        sa.CheckConstraint("end_ms > start_ms", name="segment_span_positive"),
        sa.CheckConstraint(
            "transcription_confidence IS NULL OR "
            "(transcription_confidence >= 0 AND transcription_confidence <= 1)",
            name="segment_transcription_confidence_valid",
        ),
        sa.CheckConstraint(
            "overlap_status IN ('none', 'detected', 'confirmed')",
            name="segment_overlap_status_valid",
        ),
        sa.CheckConstraint(
            "overlap_confidence IS NULL OR (overlap_confidence >= 0 AND overlap_confidence <= 1)",
            name="segment_overlap_confidence_valid",
        ),
        sa.CheckConstraint(
            "overlap_status != 'none' OR overlap_confidence IS NULL",
            name="segment_overlap_none_has_no_confidence",
        ),
        sa.CheckConstraint(
            "channel_index IS NULL OR (channel_index >= 0 AND channel_index < 32)",
            name="segment_channel_index_valid",
        ),
        sa.CheckConstraint(
            "(channel_index IS NULL) = (channel_label IS NULL)",
            name="segment_channel_evidence_complete",
        ),
        sa.Index("ix_segments_channel_index", "channel_index"),
        sa.Index(
            "ix_segments_overlap_review",
            "overlap_status",
            postgresql_where=sa.text("overlap_status != 'none'"),
        ),
        sa.Index(
            "ix_segments_transcription_confidence",
            "transcription_confidence",
            postgresql_where=sa.text("transcription_confidence IS NOT NULL"),
        ),
        sa.Index(
            "ix_segments_text_fts",
            sa.text("to_tsvector('simple', coalesce(text, ''))"),
            postgresql_using="gin",
        ),
    )


class Speaker(TimestampMixin, Base):
    __tablename__ = "speakers"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    # Diarization labels are local to one media file: SPEAKER_00 in two files
    # is not evidence that both appearances belong to the same person. Empty
    # manually-created project rails remain nullable for API compatibility.
    media_file_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"), index=True
    )
    label: Mapped[str] = mapped_column(sa.String(200))
    color: Mapped[str | None] = mapped_column(sa.String(16))
    notes: Mapped[str] = mapped_column(sa.Text, default="")
    global_speaker_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("global_speakers.id", ondelete="SET NULL"), index=True
    )

    global_speaker: Mapped["GlobalSpeaker | None"] = relationship(back_populates="speakers")

    __table_args__ = (
        sa.UniqueConstraint("media_file_id", "label", name="uq_speaker_media_label"),
        sa.Index(
            "uq_speaker_project_manual_label",
            "project_id",
            "label",
            unique=True,
            postgresql_where=sa.text("media_file_id IS NULL"),
        ),
    )


class GlobalSpeaker(TimestampMixin, Base):
    __tablename__ = "global_speakers"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(sa.String(200))
    notes: Mapped[str] = mapped_column(sa.Text, default="")
    centroid: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    embedding_model_id: Mapped[str | None] = mapped_column(sa.String(100))
    sample_seconds: Mapped[float] = mapped_column(sa.Float, default=0.0)
    identity_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="SET NULL"), unique=True, index=True
    )

    speakers: Mapped[list[Speaker]] = relationship(back_populates="global_speaker")
    identity: Mapped["Identity | None"] = relationship(back_populates="legacy_global_speaker")


class SpeakerEmbedding(Base):
    __tablename__ = "speaker_embeddings"

    id: Mapped[uuid.UUID] = _uuid_pk()
    speaker_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("speakers.id", ondelete="CASCADE"), index=True
    )
    media_file_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"), index=True
    )
    global_speaker_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("global_speakers.id", ondelete="SET NULL"), index=True
    )
    vector: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    model_id: Mapped[str] = mapped_column(sa.String(100))
    model_version: Mapped[str | None] = mapped_column(sa.String(50))
    producer_job_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("jobs.id", ondelete="SET NULL"), index=True
    )
    route_decision_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("route_decisions.id", ondelete="SET NULL"), index=True
    )
    speech_seconds: Mapped[float] = mapped_column(sa.Float, default=0.0)
    stale: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
    )

    __table_args__ = (
        sa.UniqueConstraint(
            "media_file_id", "speaker_id", "model_id", name="uq_embedding_media_speaker_model"
        ),
    )


class Identity(TimestampMixin, Base):
    """Canonical person/identity shared by audio, photo, video, and generated media."""

    __tablename__ = "identities"

    id: Mapped[uuid.UUID] = _uuid_pk()
    display_name: Mapped[str] = mapped_column(sa.String(200))
    description: Mapped[str] = mapped_column(sa.Text, default="")
    status: Mapped[IdentityStatus] = mapped_column(
        _enum(IdentityStatus), default=IdentityStatus.ACTIVE, index=True
    )
    scope: Mapped[IdentityScope] = mapped_column(
        _enum(IdentityScope), default=IdentityScope.WORKSPACE, index=True
    )
    tags: Mapped[list] = mapped_column(JSONB, default=list)
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="RESTRICT"), index=True
    )

    merged_into: Mapped["Identity | None"] = relationship(
        remote_side="Identity.id", foreign_keys=[merged_into_id]
    )
    aliases: Mapped[list["IdentityAlias"]] = relationship(
        back_populates="identity", cascade="all, delete-orphan", passive_deletes=True
    )
    observations: Mapped[list["IdentityObservation"]] = relationship(
        back_populates="identity", cascade="save-update, merge"
    )
    references: Mapped[list["IdentityReference"]] = relationship(
        back_populates="identity", cascade="all, delete-orphan", passive_deletes=True
    )
    legacy_global_speaker: Mapped[GlobalSpeaker | None] = relationship(
        back_populates="identity", uselist=False
    )

    __table_args__ = (
        sa.CheckConstraint(
            "(status = 'merged' AND merged_into_id IS NOT NULL) OR "
            "(status <> 'merged' AND merged_into_id IS NULL)",
            name="identity_merge_state_valid",
        ),
        sa.CheckConstraint(
            "merged_into_id IS NULL OR merged_into_id <> id", name="identity_no_self_merge"
        ),
        sa.Index(
            "ix_identities_display_name_trgm",
            "display_name",
            postgresql_using="gin",
            postgresql_ops={"display_name": "gin_trgm_ops"},
        ),
    )


class IdentityAlias(TimestampMixin, Base):
    __tablename__ = "identity_aliases"

    id: Mapped[uuid.UUID] = _uuid_pk()
    identity_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="CASCADE"), index=True
    )
    value: Mapped[str] = mapped_column(sa.String(300))
    normalized_value: Mapped[str] = mapped_column(sa.String(300), index=True)
    kind: Mapped[str] = mapped_column(sa.String(32), default="alias")
    source: Mapped[str | None] = mapped_column(sa.String(100))
    is_primary: Mapped[bool] = mapped_column(sa.Boolean, default=False)

    identity: Mapped[Identity] = relationship(back_populates="aliases")

    __table_args__ = (
        sa.UniqueConstraint(
            "identity_id", "kind", "normalized_value", name="uq_identity_alias_kind_value"
        ),
        sa.Index(
            "ix_identity_aliases_value_trgm",
            "value",
            postgresql_using="gin",
            postgresql_ops={"value": "gin_trgm_ops"},
        ),
    )


class IdentityPin(Base):
    """Per-principal identity shortcut without changing shared identity metadata."""

    __tablename__ = "identity_pins"

    id: Mapped[uuid.UUID] = _uuid_pk()
    identity_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="CASCADE"),
        index=True,
    )
    principal: Mapped[str] = mapped_column(sa.String(320), index=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )

    __table_args__ = (
        sa.CheckConstraint("btrim(principal) <> ''", name="identity_pin_principal_present"),
        sa.UniqueConstraint(
            "identity_id",
            "principal",
            name="uq_identity_pin_principal",
        ),
    )


class IdentityExternalId(TimestampMixin, Base):
    """Resolvable binding to a CRM, casting, archive, or other source system."""

    __tablename__ = "identity_external_ids"

    id: Mapped[uuid.UUID] = _uuid_pk()
    identity_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="CASCADE"),
        index=True,
    )
    system: Mapped[str] = mapped_column(sa.String(80))
    namespace: Mapped[str] = mapped_column(sa.String(120))
    value: Mapped[str] = mapped_column(sa.String(300))
    normalized_value: Mapped[str] = mapped_column(sa.String(300))
    url: Mapped[str | None] = mapped_column(sa.String(1000))
    metadata_json: Mapped[dict] = mapped_column(JSONB, default=dict)
    verified_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    verified_by: Mapped[str | None] = mapped_column(sa.String(200))
    created_by: Mapped[str] = mapped_column(sa.String(200))

    __table_args__ = (
        sa.CheckConstraint("btrim(system) <> ''", name="identity_external_id_system_present"),
        sa.CheckConstraint(
            "btrim(namespace) <> ''",
            name="identity_external_id_namespace_present",
        ),
        sa.CheckConstraint("btrim(value) <> ''", name="identity_external_id_value_present"),
        sa.UniqueConstraint(
            "system",
            "namespace",
            "normalized_value",
            name="uq_identity_external_id_binding",
        ),
        sa.Index(
            "ix_identity_external_ids_system_namespace",
            "system",
            "namespace",
        ),
        sa.Index(
            "ix_identity_external_ids_value_trgm",
            "value",
            postgresql_using="gin",
            postgresql_ops={"value": "gin_trgm_ops"},
        ),
    )


class IdentityObservation(TimestampMixin, Base):
    """One modality-specific occurrence that may be assigned to a canonical identity."""

    __tablename__ = "identity_observations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    identity_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="SET NULL"), index=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    media_file_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="SET NULL"), index=True
    )
    modality: Mapped[ObservationModality] = mapped_column(_enum(ObservationModality), index=True)
    status: Mapped[ObservationStatus] = mapped_column(
        _enum(ObservationStatus), default=ObservationStatus.ACTIVE, index=True
    )
    source_entity_type: Mapped[str | None] = mapped_column(sa.String(64))
    source_entity_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    start_ms: Mapped[int | None] = mapped_column(sa.Integer)
    end_ms: Mapped[int | None] = mapped_column(sa.Integer)
    region: Mapped[dict] = mapped_column(JSONB, default=dict)
    quality_score: Mapped[float | None] = mapped_column(sa.Float)
    engine_id: Mapped[str | None] = mapped_column(sa.String(100))
    engine_version: Mapped[str | None] = mapped_column(sa.String(50))
    review_tags: Mapped[list[str]] = mapped_column(JSONB, default=list)
    review_assigned_to: Mapped[str | None] = mapped_column(sa.String(200), index=True)
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)

    identity: Mapped[Identity | None] = relationship(back_populates="observations")
    references: Mapped[list["IdentityReference"]] = relationship(
        back_populates="observation", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        sa.CheckConstraint(
            "start_ms IS NULL OR start_ms >= 0", name="identity_observation_start_nonnegative"
        ),
        sa.CheckConstraint(
            "end_ms IS NULL OR (start_ms IS NOT NULL AND end_ms > start_ms)",
            name="identity_observation_span_valid",
        ),
        sa.CheckConstraint(
            "quality_score IS NULL OR (quality_score >= 0 AND quality_score <= 1)",
            name="identity_observation_quality_valid",
        ),
        sa.UniqueConstraint(
            "source_entity_type",
            "source_entity_id",
            "modality",
            name="uq_identity_observation_source",
        ),
    )


class IdentityMatchAssertion(Base):
    """Versioned evidence that an observation or identity does or does not match a candidate."""

    __tablename__ = "identity_match_assertions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    observation_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("identity_observations.id", ondelete="CASCADE"), index=True
    )
    subject_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="CASCADE"), index=True
    )
    candidate_identity_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="CASCADE"), index=True
    )
    decision: Mapped[MatchDecision] = mapped_column(_enum(MatchDecision), index=True)
    source: Mapped[MatchSource] = mapped_column(_enum(MatchSource))
    score: Mapped[float | None] = mapped_column(sa.Float)
    confidence: Mapped[float | None] = mapped_column(sa.Float)
    threshold: Mapped[float | None] = mapped_column(sa.Float)
    model_id: Mapped[str | None] = mapped_column(sa.String(100))
    model_version: Mapped[str | None] = mapped_column(sa.String(50))
    actor: Mapped[str] = mapped_column(sa.String(200), default="system")
    reason: Mapped[str] = mapped_column(sa.Text, default="")
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("identity_match_assertions.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False, index=True
    )

    __table_args__ = (
        sa.CheckConstraint(
            "(observation_id IS NOT NULL AND subject_identity_id IS NULL) OR "
            "(observation_id IS NULL AND subject_identity_id IS NOT NULL)",
            name="identity_match_subject_valid",
        ),
        sa.CheckConstraint(
            "subject_identity_id IS NULL OR subject_identity_id <> candidate_identity_id",
            name="identity_match_no_self_candidate",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="identity_match_confidence_valid",
        ),
        sa.CheckConstraint(
            "threshold IS NULL OR (threshold >= 0 AND threshold <= 1)",
            name="identity_match_threshold_valid",
        ),
    )


class IdentityReference(TimestampMixin, Base):
    __tablename__ = "identity_references"

    id: Mapped[uuid.UUID] = _uuid_pk()
    identity_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="CASCADE"), index=True
    )
    observation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identity_observations.id", ondelete="CASCADE"), unique=True, index=True
    )
    modality: Mapped[ObservationModality] = mapped_column(_enum(ObservationModality), index=True)
    status: Mapped[IdentityReferenceStatus] = mapped_column(
        _enum(IdentityReferenceStatus), default=IdentityReferenceStatus.ACTIVE, index=True
    )
    quality_score: Mapped[float | None] = mapped_column(sa.Float)
    confirmed_by: Mapped[str] = mapped_column(sa.String(200))
    confirmed_at: Mapped[datetime] = mapped_column(sa.TIMESTAMP(timezone=True))
    note: Mapped[str] = mapped_column(sa.Text, default="")

    identity: Mapped[Identity] = relationship(back_populates="references")
    observation: Mapped[IdentityObservation] = relationship(back_populates="references")

    __table_args__ = (
        sa.CheckConstraint(
            "quality_score IS NULL OR (quality_score >= 0 AND quality_score <= 1)",
            name="identity_reference_quality_valid",
        ),
    )


class IdentityObservationEmbedding(Base):
    """Model-versioned features; dimensions may differ between modalities/models."""

    __tablename__ = "identity_observation_embeddings"

    id: Mapped[uuid.UUID] = _uuid_pk()
    observation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identity_observations.id", ondelete="CASCADE"), index=True
    )
    modality: Mapped[ObservationModality] = mapped_column(_enum(ObservationModality), index=True)
    model_id: Mapped[str] = mapped_column(sa.String(100), index=True)
    model_version: Mapped[str | None] = mapped_column(sa.String(50))
    dimension: Mapped[int] = mapped_column(sa.Integer)
    vector: Mapped[list[float]] = mapped_column(Vector())
    normalized: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
    )

    __table_args__ = (
        sa.CheckConstraint("dimension > 0", name="identity_embedding_dimension_positive"),
        sa.UniqueConstraint(
            "observation_id",
            "model_id",
            "model_version",
            name="uq_identity_observation_embedding_model",
        ),
    )


class FaceNamingPolicy(TimestampMixin, Base):
    """Project opt-in and thresholds for automatic face naming."""

    __tablename__ = "face_naming_policies"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), unique=True, index=True
    )
    enabled: Mapped[bool] = mapped_column(sa.Boolean, default=False, index=True)
    minimum_confidence: Mapped[float] = mapped_column(sa.Float, default=0.85)
    clustering_distance: Mapped[float] = mapped_column(sa.Float, default=0.35)
    created_by: Mapped[str] = mapped_column(sa.String(200))

    __table_args__ = (
        sa.CheckConstraint(
            "minimum_confidence >= 0 AND minimum_confidence <= 1",
            name="face_naming_confidence_valid",
        ),
        sa.CheckConstraint(
            "clustering_distance >= 0 AND clustering_distance <= 2",
            name="face_naming_clustering_distance_valid",
        ),
    )


class FaceReplacementRequest(TimestampMixin, Base):
    """A generative replacement request with exact source and target bindings."""

    __tablename__ = "face_replacement_requests"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    media_file_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"), index=True
    )
    source_asset_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="RESTRICT")
    )
    source_observation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identity_observations.id", ondelete="RESTRICT"), index=True
    )
    source_modality: Mapped[str] = mapped_column(
        sa.String(32),
        default=ObservationModality.PHOTO_FACE.value,
        index=True,
    )
    source_start_ms: Mapped[int | None] = mapped_column(sa.BigInteger)
    source_end_ms: Mapped[int | None] = mapped_column(sa.BigInteger)
    source_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="SET NULL"), index=True
    )
    target_identity_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="RESTRICT"), index=True
    )
    target_reference_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identity_references.id", ondelete="RESTRICT")
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("jobs.id", ondelete="SET NULL"), index=True
    )
    output_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="SET NULL")
    )
    preview_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="SET NULL"), index=True
    )
    review_thread_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("review_threads.id", ondelete="SET NULL"), index=True
    )
    edit_sequence_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("edit_sequences.id", ondelete="RESTRICT"),
        index=True,
    )
    timeline_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("timeline_revisions.id", ondelete="RESTRICT"),
        index=True,
    )
    timeline_clip_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    integrated_timeline_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("timeline_revisions.id", ondelete="SET NULL"),
        index=True,
    )
    editor_integration_status: Mapped[str] = mapped_column(
        sa.String(24),
        default="not_requested",
        index=True,
    )
    parent_request_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("face_replacement_requests.id", ondelete="RESTRICT"),
        index=True,
    )
    revision_number: Mapped[int] = mapped_column(sa.Integer, default=1)
    revision_reason: Mapped[str] = mapped_column(sa.Text, default="")
    status: Mapped[str] = mapped_column(
        sa.String(32),
        default="ready",
        index=True,
    )
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict)
    use_context: Mapped[dict] = mapped_column(JSONB, default=dict)
    disclosure: Mapped[str] = mapped_column(sa.Text)
    requested_by: Mapped[str] = mapped_column(sa.String(200))
    error: Mapped[str] = mapped_column(sa.Text, default="")

    __table_args__ = (
        sa.CheckConstraint(
            "source_identity_id IS NULL OR source_identity_id <> target_identity_id",
            name="face_replacement_distinct_identities",
        ),
        sa.CheckConstraint(
            "status IN ('ready', 'queued', 'running', 'succeeded', 'failed', 'canceled')",
            name="face_replacement_status_valid",
        ),
        sa.CheckConstraint(
            "revision_number > 0",
            name="face_replacement_revision_positive",
        ),
        sa.CheckConstraint(
            "(source_modality = 'photo_face' AND source_start_ms IS NULL "
            "AND source_end_ms IS NULL) OR "
            "(source_modality = 'video_face_track' AND source_start_ms IS NOT NULL "
            "AND source_end_ms IS NOT NULL AND source_end_ms > source_start_ms)",
            name="face_replacement_source_scope_valid",
        ),
        sa.CheckConstraint(
            "(edit_sequence_id IS NULL AND timeline_revision_id IS NULL "
            "AND timeline_clip_id IS NULL) OR "
            "(edit_sequence_id IS NOT NULL AND timeline_revision_id IS NOT NULL "
            "AND timeline_clip_id IS NOT NULL)",
            name="face_replacement_editor_binding_complete",
        ),
        sa.CheckConstraint(
            "editor_integration_status IN "
            "('not_requested', 'pending', 'applied', 'rebase_required')",
            name="face_replacement_editor_status_valid",
        ),
    )


class FaceNameSuggestion(TimestampMixin, Base):
    """A model-proposed identity assignment."""

    __tablename__ = "face_name_suggestions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    observation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identity_observations.id", ondelete="CASCADE"), index=True
    )
    candidate_identity_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[FaceNameSuggestionStatus] = mapped_column(
        _enum(FaceNameSuggestionStatus),
        default=FaceNameSuggestionStatus.PENDING,
        index=True,
    )
    distance: Mapped[float] = mapped_column(sa.Float)
    confidence: Mapped[float] = mapped_column(sa.Float)
    threshold: Mapped[float] = mapped_column(sa.Float)
    model_id: Mapped[str] = mapped_column(sa.String(100))
    model_version: Mapped[str | None] = mapped_column(sa.String(50))
    route_decision_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("route_decisions.id", ondelete="SET NULL"), index=True
    )
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict)
    reviewed_by: Mapped[str | None] = mapped_column(sa.String(200))
    reviewed_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    rollback_reason: Mapped[str] = mapped_column(sa.Text, default="")
    rolled_back_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))

    __table_args__ = (
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="face_name_suggestion_confidence_valid",
        ),
        sa.CheckConstraint(
            "threshold >= 0 AND threshold <= 1",
            name="face_name_suggestion_threshold_valid",
        ),
        sa.UniqueConstraint(
            "observation_id",
            "candidate_identity_id",
            "model_id",
            "model_version",
            name="uq_face_name_suggestion_candidate_model",
        ),
    )


class VideoIdentityCorrection(TimestampMixin, Base):
    """Reversible split/reassignment of one bounded video face-track range."""

    __tablename__ = "video_identity_corrections"

    id: Mapped[uuid.UUID] = _uuid_pk()
    source_observation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identity_observations.id", ondelete="RESTRICT"),
        index=True,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
    )
    media_file_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"),
        index=True,
    )
    previous_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="SET NULL"),
        index=True,
    )
    corrected_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="SET NULL"),
        index=True,
    )
    start_ms: Mapped[int] = mapped_column(sa.Integer)
    end_ms: Mapped[int] = mapped_column(sa.Integer)
    created_observation_ids: Mapped[list] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(sa.String(16), default="applied", index=True)
    reason: Mapped[str] = mapped_column(sa.Text)
    actor: Mapped[str] = mapped_column(sa.String(200))
    reverted_by: Mapped[str | None] = mapped_column(sa.String(200))
    reverted_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))

    __table_args__ = (
        sa.CheckConstraint(
            "start_ms >= 0 AND end_ms > start_ms",
            name="video_identity_correction_range_valid",
        ),
        sa.CheckConstraint(
            "status IN ('applied', 'reverted')",
            name="video_identity_correction_status_valid",
        ),
        sa.CheckConstraint(
            "(status = 'reverted' AND reverted_by IS NOT NULL AND reverted_at IS NOT NULL) "
            "OR (status = 'applied' AND reverted_by IS NULL AND reverted_at IS NULL)",
            name="video_identity_correction_reversal_valid",
        ),
    )


class CrossModalIdentityAssociation(TimestampMixin, Base):
    """Reviewable temporal/active-speaker link between one face track and speaker rail."""

    __tablename__ = "cross_modal_identity_associations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
    )
    media_file_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"),
        index=True,
    )
    face_observation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identity_observations.id", ondelete="CASCADE"),
        index=True,
    )
    speaker_observation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identity_observations.id", ondelete="CASCADE"),
        index=True,
    )
    speaker_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("speakers.id", ondelete="CASCADE"),
        index=True,
    )
    status: Mapped[str] = mapped_column(sa.String(16), default="pending", index=True)
    temporal_overlap_ms: Mapped[int] = mapped_column(sa.Integer)
    temporal_coverage: Mapped[float] = mapped_column(sa.Float)
    active_speaker_score: Mapped[float] = mapped_column(sa.Float)
    confidence: Mapped[float] = mapped_column(sa.Float)
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by: Mapped[str] = mapped_column(sa.String(200))
    reviewed_by: Mapped[str | None] = mapped_column(sa.String(200))
    reviewed_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    review_reason: Mapped[str] = mapped_column(sa.Text, default="")

    __table_args__ = (
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'rejected')",
            name="cross_modal_identity_association_status_valid",
        ),
        sa.CheckConstraint(
            "temporal_overlap_ms > 0",
            name="cross_modal_identity_association_overlap_positive",
        ),
        sa.CheckConstraint(
            "temporal_coverage >= 0 AND temporal_coverage <= 1",
            name="cross_modal_identity_association_coverage_valid",
        ),
        sa.CheckConstraint(
            "active_speaker_score >= 0 AND active_speaker_score <= 1",
            name="cross_modal_identity_association_activity_valid",
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="cross_modal_identity_association_confidence_valid",
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND reviewed_by IS NULL AND reviewed_at IS NULL) OR "
            "(status <> 'pending' AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)",
            name="cross_modal_identity_association_review_state_valid",
        ),
        sa.CheckConstraint(
            "face_observation_id <> speaker_observation_id",
            name="cross_modal_identity_association_distinct_observations",
        ),
        sa.UniqueConstraint(
            "face_observation_id",
            "speaker_observation_id",
            name="uq_cross_modal_identity_association_pair",
        ),
    )


class IdentityOperation(Base):
    """Reversible identity merge/split with the exact moved records snapshotted."""

    __tablename__ = "identity_operations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    type: Mapped[IdentityOperationType] = mapped_column(_enum(IdentityOperationType), index=True)
    status: Mapped[IdentityOperationStatus] = mapped_column(
        _enum(IdentityOperationStatus), default=IdentityOperationStatus.APPLIED, index=True
    )
    source_identity_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="RESTRICT"), index=True
    )
    target_identity_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="RESTRICT"), index=True
    )
    snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)
    actor: Mapped[str] = mapped_column(sa.String(200))
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False, index=True
    )
    reversed_by: Mapped[str | None] = mapped_column(sa.String(200))
    reversed_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))

    __table_args__ = (
        sa.CheckConstraint(
            "source_identity_id <> target_identity_id", name="identity_operation_distinct"
        ),
        sa.CheckConstraint(
            "(status = 'reversed' AND reversed_by IS NOT NULL AND reversed_at IS NOT NULL) OR "
            "(status = 'applied' AND reversed_by IS NULL AND reversed_at IS NULL)",
            name="identity_operation_reversal_valid",
        ),
    )


class VoiceProfile(TimestampMixin, Base):
    __tablename__ = "voice_profiles"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(sa.String(200), unique=True)
    description: Mapped[str] = mapped_column(sa.Text, default="")
    status: Mapped[VoiceProfileStatus] = mapped_column(
        _enum(VoiceProfileStatus), default=VoiceProfileStatus.ENROLLING
    )
    engine_id: Mapped[str | None] = mapped_column(sa.String(100))
    artifacts: Mapped[dict] = mapped_column(JSONB, default=dict)
    reference_asset_ids: Mapped[list] = mapped_column(JSONB, default=list)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    # Where this voice came from, when enrolled from the Speaker Hub.
    global_speaker_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("global_speakers.id", ondelete="SET NULL"), index=True
    )
    identity_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="SET NULL"), index=True
    )

    @property
    def has_reference_audio(self) -> bool:
        return bool(self.reference_asset_ids)


class VoiceTrainingSample(TimestampMixin, Base):
    """Scored, human-curatable evidence used to build voice references and models."""

    __tablename__ = "voice_training_samples"

    id: Mapped[uuid.UUID] = _uuid_pk()
    voice_profile_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("voice_profiles.id", ondelete="CASCADE"), index=True
    )
    global_speaker_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("global_speakers.id", ondelete="CASCADE"), index=True
    )
    segment_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("segments.id", ondelete="SET NULL"), index=True
    )
    source_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("segment_revisions.id", ondelete="SET NULL"), index=True
    )
    media_file_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="SET NULL"), index=True
    )
    source_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="SET NULL"), index=True
    )
    start_ms: Mapped[int] = mapped_column(sa.Integer)
    end_ms: Mapped[int] = mapped_column(sa.Integer)
    channel_index: Mapped[int | None] = mapped_column(sa.Integer)
    quality_score: Mapped[float] = mapped_column(sa.Float)
    quality_grade: Mapped[str] = mapped_column(sa.String(16), index=True)
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict)
    warnings: Mapped[list] = mapped_column(JSONB, default=list)
    eligible: Mapped[bool] = mapped_column(sa.Boolean, default=True, index=True)
    recommended: Mapped[bool] = mapped_column(sa.Boolean, default=False, index=True)
    selection: Mapped[str] = mapped_column(sa.String(16), default="auto", index=True)
    active: Mapped[bool] = mapped_column(sa.Boolean, default=True, index=True)
    input_hash: Mapped[str] = mapped_column(sa.String(64), index=True)
    snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)
    curated_by: Mapped[str | None] = mapped_column(sa.String(200))
    curation_note: Mapped[str] = mapped_column(sa.Text, default="")
    curated_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))

    __table_args__ = (
        sa.UniqueConstraint(
            "voice_profile_id",
            "segment_id",
            name="uq_voice_training_sample_profile_segment",
        ),
        sa.CheckConstraint(
            "end_ms > start_ms",
            name="voice_training_sample_span_positive",
        ),
        sa.CheckConstraint(
            "quality_score >= 0 AND quality_score <= 1",
            name="voice_training_sample_quality_valid",
        ),
        sa.CheckConstraint(
            "quality_grade IN ('excellent', 'good', 'fair', 'poor')",
            name="voice_training_sample_grade_valid",
        ),
        sa.CheckConstraint(
            "selection IN ('auto', 'included', 'excluded')",
            name="voice_training_sample_selection_valid",
        ),
        sa.CheckConstraint(
            "length(input_hash) = 64",
            name="voice_training_sample_input_hash_valid",
        ),
        sa.CheckConstraint(
            "channel_index IS NULL OR (channel_index >= 0 AND channel_index < 32)",
            name="voice_training_sample_channel_valid",
        ),
    )


class CloneRender(TimestampMixin, Base):
    __tablename__ = "clone_renders"

    id: Mapped[uuid.UUID] = _uuid_pk()
    media_file_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"), index=True
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("segment_revisions.id", ondelete="CASCADE")
    )
    target_speaker_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("speakers.id", ondelete="CASCADE")
    )
    voice_profile_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("voice_profiles.id", ondelete="CASCADE")
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("jobs.id", ondelete="SET NULL"))
    engine_id: Mapped[str | None] = mapped_column(sa.String(100))
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    output_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="SET NULL")
    )
    status: Mapped[RenderStatus] = mapped_column(_enum(RenderStatus), default=RenderStatus.PENDING)
    error: Mapped[str | None] = mapped_column(sa.Text)
    provenance: Mapped[dict] = mapped_column(JSONB, default=dict)


class RenderBatch(TimestampMixin, Base):
    """One exact-input set of voice conversions."""

    __tablename__ = "render_batches"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
    )
    name: Mapped[str] = mapped_column(sa.String(200))
    input_hash: Mapped[str] = mapped_column(sa.String(64), index=True)
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by: Mapped[str] = mapped_column(sa.String(200), index=True)

    __table_args__ = (
        sa.CheckConstraint(
            "length(input_hash) = 64",
            name="render_batch_input_hash_valid",
        ),
    )


class RenderBatchItem(TimestampMixin, Base):
    __tablename__ = "render_batch_items"

    id: Mapped[uuid.UUID] = _uuid_pk()
    batch_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("render_batches.id", ondelete="CASCADE"),
        index=True,
    )
    position: Mapped[int] = mapped_column(sa.Integer)
    media_file_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="RESTRICT"),
        index=True,
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("segment_revisions.id", ondelete="RESTRICT")
    )
    target_speaker_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("speakers.id", ondelete="RESTRICT")
    )
    voice_profile_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("voice_profiles.id", ondelete="RESTRICT")
    )
    render_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("clone_renders.id", ondelete="SET NULL"),
        index=True,
    )
    input_hash: Mapped[str] = mapped_column(sa.String(64), index=True)
    snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)
    attempt_count: Mapped[int] = mapped_column(sa.Integer, default=1)

    __table_args__ = (
        sa.UniqueConstraint("batch_id", "position", name="uq_render_batch_item_position"),
        sa.UniqueConstraint(
            "batch_id",
            "media_file_id",
            "target_speaker_id",
            name="uq_render_batch_item_target",
        ),
        sa.CheckConstraint("position >= 0", name="render_batch_item_position_valid"),
        sa.CheckConstraint(
            "attempt_count > 0",
            name="render_batch_item_attempt_count_positive",
        ),
        sa.CheckConstraint(
            "length(input_hash) = 64",
            name="render_batch_item_input_hash_valid",
        ),
    )


class VoiceLabRender(TimestampMixin, Base):
    """A simple whole-file/script voice conversion outside the project workflow."""

    __tablename__ = "voice_lab_renders"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="SET NULL"),
        index=True,
    )
    mode: Mapped[VoiceLabMode] = mapped_column(_enum(VoiceLabMode))
    display_name: Mapped[str] = mapped_column(sa.String(400))
    voice_profile_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("voice_profiles.id", ondelete="CASCADE"), index=True
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("jobs.id", ondelete="SET NULL"))
    source_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="SET NULL")
    )
    output_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="SET NULL")
    )
    engine_id: Mapped[str | None] = mapped_column(sa.String(100))
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[RenderStatus] = mapped_column(_enum(RenderStatus), default=RenderStatus.PENDING)
    error: Mapped[str | None] = mapped_column(sa.Text)
    provenance: Mapped[dict] = mapped_column(JSONB, default=dict)


class VoiceModelEvaluation(TimestampMixin, Base):
    """One exact-input, optionally blind comparison of voice conversion models."""

    __tablename__ = "voice_model_evaluations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="SET NULL"),
        index=True,
    )
    name: Mapped[str] = mapped_column(sa.String(200))
    source_asset_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="RESTRICT"),
        index=True,
    )
    input_hash: Mapped[str] = mapped_column(sa.String(64), index=True)
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by: Mapped[str] = mapped_column(sa.String(200), index=True)
    revealed_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    revealed_by: Mapped[str | None] = mapped_column(sa.String(200))

    __table_args__ = (
        sa.CheckConstraint(
            "length(input_hash) = 64",
            name="voice_model_evaluation_input_hash_valid",
        ),
    )


class VoiceModelEvaluationCandidate(TimestampMixin, Base):
    __tablename__ = "voice_model_evaluation_candidates"

    id: Mapped[uuid.UUID] = _uuid_pk()
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("voice_model_evaluations.id", ondelete="CASCADE"),
        index=True,
    )
    label: Mapped[str] = mapped_column(sa.String(8))
    render_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("voice_lab_renders.id", ondelete="CASCADE"),
        unique=True,
        index=True,
    )
    voice_profile_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("voice_profiles.id", ondelete="RESTRICT"),
        index=True,
    )
    model_snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)
    automated_metrics: Mapped[dict] = mapped_column(JSONB, default=dict)

    __table_args__ = (
        sa.UniqueConstraint(
            "evaluation_id",
            "label",
            name="uq_voice_model_evaluation_candidate_label",
        ),
        sa.UniqueConstraint("render_id"),
    )


class VoiceModelEvaluationRating(TimestampMixin, Base):
    __tablename__ = "voice_model_evaluation_ratings"

    id: Mapped[uuid.UUID] = _uuid_pk()
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("voice_model_evaluations.id", ondelete="CASCADE"),
        index=True,
    )
    reviewer: Mapped[str] = mapped_column(sa.String(200), index=True)
    blind: Mapped[bool] = mapped_column(sa.Boolean, default=True, index=True)
    ratings: Mapped[list] = mapped_column(JSONB, default=list)
    preferred_label: Mapped[str] = mapped_column(sa.String(8))
    note: Mapped[str] = mapped_column(sa.Text, default="")

    __table_args__ = (
        sa.UniqueConstraint(
            "evaluation_id",
            "reviewer",
            name="uq_voice_model_evaluation_rating_reviewer",
        ),
    )


class DubbingRender(TimestampMixin, Base):
    """A multilingual synthetic voice render."""

    __tablename__ = "dubbing_renders"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
    )
    media_file_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"),
        index=True,
    )
    translation_asset_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="RESTRICT"),
        index=True,
    )
    source_revision_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("segment_revisions.id", ondelete="RESTRICT"),
        index=True,
    )
    target_language: Mapped[str] = mapped_column(sa.String(35))
    voice_assignments: Mapped[list] = mapped_column(JSONB, default=list)
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    input_hash: Mapped[str] = mapped_column(sa.String(64), index=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("jobs.id", ondelete="SET NULL"),
        index=True,
    )
    output_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="SET NULL"),
    )
    status: Mapped[RenderStatus] = mapped_column(
        _enum(RenderStatus),
        default=RenderStatus.PENDING,
        index=True,
    )
    error: Mapped[str | None] = mapped_column(sa.Text)
    provenance: Mapped[dict] = mapped_column(JSONB, default=dict)

    __table_args__ = (
        sa.CheckConstraint(
            "length(input_hash) = 64",
            name="dubbing_render_input_hash_valid",
        ),
    )


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(sa.String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(sa.String(200))
    role: Mapped[UserRole] = mapped_column(_enum(UserRole), default=UserRole.MEMBER)
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))


class NotificationPreference(TimestampMixin, Base):
    __tablename__ = "notification_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    in_app_enabled: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    email_enabled: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    slack_enabled: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    teams_enabled: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    event_types: Mapped[list] = mapped_column(JSONB, default=list)
    email_mode: Mapped[str] = mapped_column(sa.String(32), default="immediate")
    timezone: Mapped[str] = mapped_column(sa.String(64), default="UTC")
    digest_hour: Mapped[int] = mapped_column(sa.SmallInteger, default=9)
    mute_own_actions: Mapped[bool] = mapped_column(sa.Boolean, default=True)

    __table_args__ = (
        sa.CheckConstraint(
            "email_mode IN ('immediate', 'daily')",
            name="notification_preference_email_mode_valid",
        ),
        sa.CheckConstraint(
            "digest_hour >= 0 AND digest_hour <= 23",
            name="notification_preference_digest_hour_valid",
        ),
    )


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="SET NULL"),
        index=True,
    )
    event_type: Mapped[str] = mapped_column(sa.String(64), index=True)
    actor: Mapped[str] = mapped_column(sa.String(200))
    title: Mapped[str] = mapped_column(sa.String(300))
    body: Mapped[str] = mapped_column(sa.Text)
    link_path: Mapped[str] = mapped_column(sa.String(500))
    entity_type: Mapped[str] = mapped_column(sa.String(64), index=True)
    entity_id: Mapped[str] = mapped_column(sa.String(64), index=True)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    dedupe_key: Mapped[str] = mapped_column(sa.String(300), unique=True)
    visible_in_app: Mapped[bool] = mapped_column(sa.Boolean, default=True, index=True)
    read_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
        index=True,
    )


class NotificationEmailDelivery(TimestampMixin, Base):
    __tablename__ = "notification_email_deliveries"

    id: Mapped[uuid.UUID] = _uuid_pk()
    notification_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("notifications.id", ondelete="CASCADE"),
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    recipient_email: Mapped[str] = mapped_column(sa.String(320), index=True)
    delivery_mode: Mapped[str] = mapped_column(sa.String(32), default="immediate")
    status: Mapped[str] = mapped_column(sa.String(32), default="pending", index=True)
    scheduled_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    attempts: Mapped[int] = mapped_column(sa.Integer, default=0)
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True)
    )
    sent_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    error: Mapped[str] = mapped_column(sa.Text, default="")

    __table_args__ = (
        sa.UniqueConstraint("notification_id"),
        sa.CheckConstraint(
            "delivery_mode IN ('immediate', 'daily')",
            name="notification_email_delivery_mode_valid",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'sending', 'sent', 'failed', 'canceled')",
            name="notification_email_delivery_status_valid",
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name="notification_email_delivery_attempts_nonnegative",
        ),
    )


class NotificationChannelEndpoint(TimestampMixin, Base):
    """Per-user, encrypted Slack or Teams notification destination."""

    __tablename__ = "notification_channel_endpoints"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    platform: Mapped[str] = mapped_column(sa.String(16), index=True)
    encrypted_url: Mapped[str] = mapped_column(sa.Text)
    display_host: Mapped[str] = mapped_column(sa.String(255))
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True, index=True)
    secret_version: Mapped[int] = mapped_column(sa.Integer, default=1)
    last_delivery_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True)
    )
    last_error: Mapped[str] = mapped_column(sa.String(500), default="")

    __table_args__ = (
        sa.UniqueConstraint(
            "user_id",
            "platform",
            name="uq_notification_channel_endpoint_user_platform",
        ),
        sa.CheckConstraint(
            "platform IN ('slack', 'teams')",
            name="notification_channel_endpoint_platform_valid",
        ),
        sa.CheckConstraint(
            "secret_version > 0",
            name="notification_channel_endpoint_secret_version_positive",
        ),
    )


class NotificationChannelDelivery(TimestampMixin, Base):
    """Retryable delivery state for a private platform notification."""

    __tablename__ = "notification_channel_deliveries"

    id: Mapped[uuid.UUID] = _uuid_pk()
    notification_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("notifications.id", ondelete="CASCADE"),
        index=True,
    )
    endpoint_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("notification_channel_endpoints.id", ondelete="SET NULL"),
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    platform: Mapped[str] = mapped_column(sa.String(16), index=True)
    status: Mapped[str] = mapped_column(
        sa.String(32),
        default="pending",
        index=True,
    )
    scheduled_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    attempts: Mapped[int] = mapped_column(sa.Integer, default=0)
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True)
    )
    sent_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    response_status: Mapped[int | None] = mapped_column(sa.Integer)
    error: Mapped[str] = mapped_column(sa.String(500), default="")

    __table_args__ = (
        sa.UniqueConstraint(
            "notification_id",
            "platform",
            name="uq_notification_channel_delivery_notification_platform",
        ),
        sa.CheckConstraint(
            "platform IN ('slack', 'teams')",
            name="notification_channel_delivery_platform_valid",
        ),
        sa.CheckConstraint(
            "status IN "
            "('pending', 'delivering', 'delivered', 'failed', 'canceled')",
            name="notification_channel_delivery_status_valid",
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name="notification_channel_delivery_attempts_nonnegative",
        ),
    )


class UserSession(TimestampMixin, Base):
    """Revocable server-side record for a signed human access-token family."""

    __tablename__ = "user_sessions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    expires_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    revoked_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"),
    )
    revoke_reason: Mapped[str | None] = mapped_column(sa.String(500))
    user_agent: Mapped[str] = mapped_column(sa.String(500), default="")
    network_hash: Mapped[str] = mapped_column(sa.String(32), default="")

    __table_args__ = (
        sa.Index(
            "ix_user_sessions_active",
            "user_id",
            "expires_at",
            postgresql_where=sa.text("revoked_at IS NULL"),
        ),
    )


class PresenceLease(Base):
    """Short-lived, content-free indication of an active project surface."""

    __tablename__ = "presence_leases"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("user_sessions.id", ondelete="CASCADE"),
        index=True,
    )
    client_id: Mapped[uuid.UUID] = mapped_column(index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
    )
    surface: Mapped[str] = mapped_column(sa.String(16), index=True)
    context_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    state: Mapped[str] = mapped_column(sa.String(16))
    started_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    expires_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )

    __table_args__ = (
        sa.UniqueConstraint(
            "session_id",
            "client_id",
            name="uq_presence_lease_session_client",
        ),
        sa.CheckConstraint(
            "surface IN ('editor', 'review')",
            name="presence_lease_surface_valid",
        ),
        sa.CheckConstraint(
            "state IN ('viewing', 'editing', 'reviewing')",
            name="presence_lease_state_valid",
        ),
        sa.CheckConstraint(
            "expires_at > last_seen_at",
            name="presence_lease_expiry_valid",
        ),
    )


class RateLimitBucket(Base):
    """Privacy-bounded fixed-window counters shared by every API process."""

    __tablename__ = "rate_limit_buckets"

    scope_hash: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    category: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    window_start_epoch: Mapped[int] = mapped_column(sa.BigInteger, primary_key=True)
    count: Mapped[int] = mapped_column(sa.Integer, default=1, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
        nullable=False,
    )

    __table_args__ = (
        sa.CheckConstraint("count > 0", name="rate_limit_bucket_count_positive"),
        sa.Index("ix_rate_limit_buckets_window", "window_start_epoch"),
    )


class ServiceAccount(TimestampMixin, Base):
    """Non-human automation principal with explicit lifecycle and token ownership."""

    __tablename__ = "service_accounts"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(sa.String(120))
    slug: Mapped[str] = mapped_column(sa.String(80), unique=True, index=True)
    description: Mapped[str] = mapped_column(sa.Text, default="")
    role: Mapped[UserRole] = mapped_column(
        _enum(UserRole),
        default=UserRole.MEMBER,
    )
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True, index=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
    )
    last_used_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))


class ApiToken(TimestampMixin, Base):
    """One-time-revealed token owned by a human or service account."""

    __tablename__ = "api_tokens"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(sa.String(120))
    token_prefix: Mapped[str] = mapped_column(sa.String(24), unique=True, index=True)
    token_hash: Mapped[str] = mapped_column(sa.String(64), unique=True)
    scopes: Mapped[list] = mapped_column(JSONB, default=list)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    service_account_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("service_accounts.id", ondelete="CASCADE"),
        index=True,
    )
    expires_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))

    __table_args__ = (
        sa.CheckConstraint(
            "(created_by_id IS NOT NULL AND service_account_id IS NULL) OR "
            "(created_by_id IS NULL AND service_account_id IS NOT NULL)",
            name="api_token_exactly_one_owner",
        ),
    )


class IdempotencyRecord(TimestampMixin, Base):
    """Durable replay record for authenticated JSON mutations."""

    __tablename__ = "idempotency_records"

    id: Mapped[uuid.UUID] = _uuid_pk()
    principal_hash: Mapped[str] = mapped_column(sa.String(64), index=True)
    key: Mapped[str] = mapped_column(sa.String(200))
    method: Mapped[str] = mapped_column(sa.String(8))
    path: Mapped[str] = mapped_column(sa.String(1000))
    request_hash: Mapped[str] = mapped_column(sa.String(64))
    state: Mapped[str] = mapped_column(sa.String(16), default="processing")
    response_status: Mapped[int | None] = mapped_column(sa.Integer)
    response_headers: Mapped[dict] = mapped_column(JSONB, default=dict)
    response_body: Mapped[str | None] = mapped_column(sa.Text)
    expires_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )

    __table_args__ = (
        sa.UniqueConstraint(
            "principal_hash",
            "key",
            name="uq_idempotency_principal_key",
        ),
        sa.CheckConstraint(
            "state IN ('processing', 'completed')",
            name="idempotency_state_valid",
        ),
    )


class ExternalReviewLink(TimestampMixin, Base):
    """Revocable public access to a dedicated, visibly watermarked review proxy."""

    __tablename__ = "external_review_links"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
    )
    source_asset_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="RESTRICT"),
        index=True,
    )
    review_asset_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("assets.id", ondelete="RESTRICT"),
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(sa.String(64), unique=True)
    token_prefix: Mapped[str] = mapped_column(sa.String(16), index=True)
    label: Mapped[str] = mapped_column(sa.String(200), default="External review")
    created_by: Mapped[str] = mapped_column(sa.String(200))
    expires_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    max_views: Mapped[int] = mapped_column(sa.Integer, default=25)
    view_count: Mapped[int] = mapped_column(sa.Integer, default=0)
    revoked_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    revoked_by: Mapped[str | None] = mapped_column(sa.String(200))
    revocation_reason: Mapped[str] = mapped_column(sa.Text, default="")

    __table_args__ = (
        sa.CheckConstraint("max_views > 0", name="external_review_link_max_views_positive"),
        sa.CheckConstraint(
            "view_count >= 0 AND view_count <= max_views",
            name="external_review_link_view_count_valid",
        ),
    )


class WebhookEndpoint(TimestampMixin, Base):
    """Administrator-managed destination for signed lifecycle events."""

    __tablename__ = "webhook_endpoints"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(sa.String(120))
    url: Mapped[str] = mapped_column(sa.String(2000))
    event_types: Mapped[list] = mapped_column(JSONB, default=list)
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True, index=True)
    secret_version: Mapped[int] = mapped_column(sa.Integer, default=1)
    created_by: Mapped[str] = mapped_column(sa.String(200))
    last_delivery_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))

    __table_args__ = (
        sa.CheckConstraint(
            "secret_version > 0",
            name="webhook_secret_version_positive",
        ),
    )


class WebhookDelivery(TimestampMixin, Base):
    """Durable signed-delivery attempt state and replay lineage."""

    __tablename__ = "webhook_deliveries"

    id: Mapped[uuid.UUID] = _uuid_pk()
    event_id: Mapped[uuid.UUID] = mapped_column(index=True)
    endpoint_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("webhook_endpoints.id", ondelete="CASCADE"),
        index=True,
    )
    event_type: Mapped[str] = mapped_column(sa.String(100), index=True)
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(
        sa.String(16),
        default="pending",
        index=True,
    )
    attempts: Mapped[int] = mapped_column(sa.Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    response_status: Mapped[int | None] = mapped_column(sa.Integer)
    response_body: Mapped[str] = mapped_column(sa.Text, default="")
    error: Mapped[str] = mapped_column(sa.Text, default="")
    replay_of_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("webhook_deliveries.id", ondelete="SET NULL"),
        index=True,
    )

    __table_args__ = (
        sa.CheckConstraint(
            "status IN ('pending', 'delivering', 'delivered', 'failed')",
            name="webhook_delivery_status_valid",
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name="webhook_delivery_attempts_nonnegative",
        ),
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = _uuid_pk()
    actor: Mapped[str] = mapped_column(sa.String(200), default="local")
    action: Mapped[str] = mapped_column(sa.String(100), index=True)
    entity_type: Mapped[str] = mapped_column(sa.String(100))
    entity_id: Mapped[str | None] = mapped_column(sa.String(64))
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False, index=True
    )


class SearchQueryEvent(Base):
    """Privacy-bounded search impression; raw queries and result text are never retained."""

    __tablename__ = "search_query_events"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
    )
    query_digest: Mapped[str] = mapped_column(sa.String(64), index=True)
    match_count: Mapped[int] = mapped_column(sa.Integer)
    returned_count: Mapped[int] = mapped_column(sa.Integer)
    page_offset: Mapped[int] = mapped_column(sa.Integer, default=0)
    result_kinds: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
        index=True,
    )

    __table_args__ = (
        sa.CheckConstraint(
            "length(query_digest) = 64",
            name="search_query_event_digest_valid",
        ),
        sa.CheckConstraint(
            "match_count >= 0 AND returned_count >= 0 AND page_offset >= 0",
            name="search_query_event_counts_nonnegative",
        ),
        sa.CheckConstraint(
            "returned_count <= match_count",
            name="search_query_event_returned_bounded",
        ),
    )


class SearchResultFeedback(Base):
    """One human's open/usefulness signal for one result impression."""

    __tablename__ = "search_result_feedback"

    id: Mapped[uuid.UUID] = _uuid_pk()
    query_event_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("search_query_events.id", ondelete="CASCADE"),
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    result_kind: Mapped[str] = mapped_column(sa.String(32), index=True)
    result_entity_id: Mapped[str] = mapped_column(sa.String(64))
    rank: Mapped[int] = mapped_column(sa.Integer)
    opened_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    judgment: Mapped[str | None] = mapped_column(sa.String(16), index=True)
    judged_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
        nullable=False,
    )

    __table_args__ = (
        sa.UniqueConstraint(
            "query_event_id",
            "result_kind",
            "result_entity_id",
            name="uq_search_feedback_event_result",
        ),
        sa.CheckConstraint(
            "result_kind IN ('project', 'media', 'transcript', 'identity', 'appearance', "
            "'metadata', 'caption', 'provenance')",
            name="search_feedback_kind_valid",
        ),
        sa.CheckConstraint("rank > 0", name="search_feedback_rank_positive"),
        sa.CheckConstraint(
            "judgment IS NULL OR judgment IN ('useful', 'not_useful')",
            name="search_feedback_judgment_valid",
        ),
        sa.CheckConstraint(
            "(judgment IS NULL AND judged_at IS NULL) OR "
            "(judgment IS NOT NULL AND judged_at IS NOT NULL)",
            name="search_feedback_judgment_time_valid",
        ),
    )


class SemanticSearchDocument(TimestampMixin, Base):
    """Allow-listed text representation of one currently searchable source."""

    __tablename__ = "semantic_search_documents"

    id: Mapped[uuid.UUID] = _uuid_pk()
    source_key: Mapped[str] = mapped_column(sa.String(64), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
    )
    media_file_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_files.id", ondelete="CASCADE"),
        index=True,
    )
    segment_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("segments.id", ondelete="CASCADE"),
        index=True,
    )
    identity_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("identities.id", ondelete="CASCADE"),
        index=True,
    )
    timeline_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("timeline_revisions.id", ondelete="CASCADE"),
        index=True,
    )
    result_kind: Mapped[str] = mapped_column(sa.String(32), index=True)
    semantic_type: Mapped[str] = mapped_column(sa.String(48), index=True)
    entity_id: Mapped[str] = mapped_column(sa.String(128))
    title: Mapped[str] = mapped_column(sa.String(500))
    content: Mapped[str] = mapped_column(sa.Text)
    content_hash: Mapped[str] = mapped_column(sa.String(64), index=True)
    source_revision_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    source_updated_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        index=True,
    )
    start_ms: Mapped[int | None] = mapped_column(sa.Integer)
    end_ms: Mapped[int | None] = mapped_column(sa.Integer)
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)

    __table_args__ = (
        sa.UniqueConstraint("source_key"),
        sa.CheckConstraint(
            "result_kind IN ('project', 'media', 'transcript', 'identity', "
            "'metadata', 'caption')",
            name="semantic_search_document_kind_valid",
        ),
        sa.CheckConstraint(
            "length(source_key) = 64 AND length(content_hash) = 64",
            name="semantic_search_document_hashes_valid",
        ),
        sa.CheckConstraint(
            "(start_ms IS NULL OR start_ms >= 0) AND "
            "(end_ms IS NULL OR end_ms >= start_ms)",
            name="semantic_search_document_range_valid",
        ),
    )


class SemanticSearchEmbedding(Base):
    """One evaluated provider/evaluation vector for one exact document hash."""

    __tablename__ = "semantic_search_embeddings"

    id: Mapped[uuid.UUID] = _uuid_pk()
    document_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("semantic_search_documents.id", ondelete="CASCADE"),
        index=True,
    )
    provider_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("model_providers.id", ondelete="CASCADE"),
        index=True,
    )
    evaluation_run_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
        index=True,
    )
    engine_id: Mapped[str] = mapped_column(sa.String(120))
    engine_version: Mapped[str] = mapped_column(sa.String(100))
    dimension: Mapped[int] = mapped_column(sa.Integer)
    embedding: Mapped[list[float]] = mapped_column(Vector(SEMANTIC_EMBEDDING_DIM))
    content_hash: Mapped[str] = mapped_column(sa.String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )

    __table_args__ = (
        sa.UniqueConstraint(
            "document_id",
            "provider_id",
            "evaluation_run_id",
            name="uq_semantic_search_embedding_document_provider_evaluation",
        ),
        sa.CheckConstraint(
            f"dimension = {SEMANTIC_EMBEDDING_DIM}",
            name="semantic_search_embedding_dimension_valid",
        ),
        sa.CheckConstraint(
            "length(content_hash) = 64",
            name="semantic_search_embedding_hash_valid",
        ),
        sa.Index(
            "ix_semantic_search_embeddings_provider_evaluation",
            "provider_id",
            "evaluation_run_id",
        ),
        sa.Index(
            "ix_semantic_search_embeddings_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(sa.String(100), primary_key=True)
    value: Mapped[str] = mapped_column(sa.Text)
    is_secret: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
        nullable=False,
    )
