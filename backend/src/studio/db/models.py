"""Studio V4 data model (PLAN.md §4).

Conventions:
- UUID primary keys, timezone-aware timestamps.
- Enums stored as VARCHAR + CHECK (native_enum=False) for painless migrations.
- Embeddings are pgvector columns, 256-dim (WeSpeaker ResNet34-LM space).
"""

import enum
import uuid
from datetime import datetime

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from studio.db.base import Base

EMBEDDING_DIM = 256


def _enum(e: type[enum.Enum]) -> sa.Enum:
    return sa.Enum(e, native_enum=False, length=32, values_callable=lambda x: [m.value for m in x])


class MediaStatus(enum.StrEnum):
    UPLOADED = "uploaded"
    INGESTING = "ingesting"
    READY = "ready"
    ERROR = "error"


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
    DIARIZE_TRANSCRIBE = "diarize_transcribe"
    MATCH_SPEAKERS = "match_speakers"
    EXPORT_SPEAKERS = "export_speakers"
    REPLACE_VOICE = "replace_voice"
    TRAIN_VOICE = "train_voice"
    VOICE_LAB = "voice_lab"


class AssetKind(enum.StrEnum):
    SOURCE = "source"
    MASTER_WAV = "master_wav"
    PROXY_WAV = "proxy_wav"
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


class SegmentSource(enum.StrEnum):
    AUTO = "auto"
    HUMAN = "human"


class VoiceProfileStatus(enum.StrEnum):
    ENROLLING = "enrolling"
    READY = "ready"
    DISABLED = "disabled"


class ConsentType(enum.StrEnum):
    SELF = "self"
    WRITTEN_CONSENT = "written_consent"
    OWNED_CONTENT = "owned_content"


class RenderStatus(enum.StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class VoiceLabMode(enum.StrEnum):
    UPLOAD = "upload"
    SCRIPT = "script"


class UserRole(enum.StrEnum):
    ADMIN = "admin"
    MEMBER = "member"


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True),
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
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


class MediaFile(TimestampMixin, Base):
    __tablename__ = "media_files"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    display_name: Mapped[str] = mapped_column(sa.String(400))
    sha256: Mapped[str] = mapped_column(sa.String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger)
    probe: Mapped[dict] = mapped_column(JSONB, default=dict)
    duration_ms: Mapped[int | None] = mapped_column(sa.Integer)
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

    __table_args__ = (sa.UniqueConstraint("project_id", "sha256", name="uq_media_project_sha"),)


asset_parents = sa.Table(
    "asset_parents",
    Base.metadata,
    sa.Column("child_id", sa.Uuid, sa.ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("parent_id", sa.Uuid, sa.ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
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

    __table_args__ = (
        sa.Index(
            "ix_jobs_claim",
            "lane",
            "priority",
            "queued_at",
            postgresql_where=sa.text("status = 'queued'"),
        ),
        sa.Index(
            "ix_jobs_unresolved_failures",
            "finished_at",
            postgresql_where=sa.text("status = 'failed' AND resolved_at IS NULL"),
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
    source: Mapped[SegmentSource] = mapped_column(_enum(SegmentSource), default=SegmentSource.AUTO)
    text: Mapped[str | None] = mapped_column(sa.Text)

    revision: Mapped[SegmentRevision] = relationship(back_populates="segments")
    speaker: Mapped["Speaker | None"] = relationship()

    __table_args__ = (sa.CheckConstraint("end_ms > start_ms", name="segment_span_positive"),)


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

    speakers: Mapped[list[Speaker]] = relationship(back_populates="global_speaker")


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
    # Consent is a hard gate (PLAN.md §8) — a profile cannot be created without it.
    consent_type: Mapped[ConsentType] = mapped_column(_enum(ConsentType))
    consent_reference: Mapped[str] = mapped_column(sa.Text)
    consent_attested_by: Mapped[str] = mapped_column(sa.String(200))
    consent_attested_at: Mapped[datetime] = mapped_column(sa.TIMESTAMP(timezone=True))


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


class VoiceLabRender(TimestampMixin, Base):
    """A simple whole-file/script voice conversion outside the project workflow."""

    __tablename__ = "voice_lab_renders"

    id: Mapped[uuid.UUID] = _uuid_pk()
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


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(sa.String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(sa.String(200))
    role: Mapped[UserRole] = mapped_column(_enum(UserRole), default=UserRole.MEMBER)
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))


class ApiToken(TimestampMixin, Base):
    """One-time-revealed personal access token owned by an administrator."""

    __tablename__ = "api_tokens"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(sa.String(120))
    token_prefix: Mapped[str] = mapped_column(sa.String(24), unique=True, index=True)
    token_hash: Mapped[str] = mapped_column(sa.String(64), unique=True)
    scopes: Mapped[list] = mapped_column(JSONB, default=list)
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))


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
