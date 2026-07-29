"""Add scored and human-curated voice training samples.

Revision ID: 20260724_000053
Revises: 20260724_000052
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260724_000053"
down_revision = "20260724_000052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "voice_training_samples",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("voice_profile_id", sa.Uuid(), nullable=False),
        sa.Column("global_speaker_id", sa.Uuid(), nullable=False),
        sa.Column("segment_id", sa.Uuid(), nullable=True),
        sa.Column("source_revision_id", sa.Uuid(), nullable=True),
        sa.Column("media_file_id", sa.Uuid(), nullable=True),
        sa.Column("source_asset_id", sa.Uuid(), nullable=True),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column("channel_index", sa.Integer(), nullable=True),
        sa.Column("quality_score", sa.Float(), nullable=False),
        sa.Column("quality_grade", sa.String(length=16), nullable=False),
        sa.Column(
            "metrics",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("eligible", sa.Boolean(), nullable=False),
        sa.Column("recommended", sa.Boolean(), nullable=False),
        sa.Column("selection", sa.String(length=16), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("curated_by", sa.String(length=200), nullable=True),
        sa.Column("curation_note", sa.Text(), nullable=False),
        sa.Column("curated_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "channel_index IS NULL OR (channel_index >= 0 AND channel_index < 32)",
            name=op.f(
                "ck_voice_training_samples_voice_training_sample_channel_valid"
            ),
        ),
        sa.CheckConstraint(
            "quality_grade IN ('excellent', 'good', 'fair', 'poor')",
            name=op.f(
                "ck_voice_training_samples_voice_training_sample_grade_valid"
            ),
        ),
        sa.CheckConstraint(
            "quality_score >= 0 AND quality_score <= 1",
            name=op.f(
                "ck_voice_training_samples_voice_training_sample_quality_valid"
            ),
        ),
        sa.CheckConstraint(
            "selection IN ('auto', 'included', 'excluded')",
            name=op.f(
                "ck_voice_training_samples_voice_training_sample_selection_valid"
            ),
        ),
        sa.CheckConstraint(
            "end_ms > start_ms",
            name=op.f(
                "ck_voice_training_samples_voice_training_sample_span_positive"
            ),
        ),
        sa.CheckConstraint(
            "length(input_hash) = 64",
            name=op.f(
                "ck_voice_training_samples_voice_training_sample_input_hash_valid"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["global_speaker_id"],
            ["global_speakers.id"],
            name=op.f(
                "fk_voice_training_samples_global_speaker_id_global_speakers"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["media_file_id"],
            ["media_files.id"],
            name=op.f("fk_voice_training_samples_media_file_id_media_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["segment_id"],
            ["segments.id"],
            name=op.f("fk_voice_training_samples_segment_id_segments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_asset_id"],
            ["assets.id"],
            name=op.f("fk_voice_training_samples_source_asset_id_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_revision_id"],
            ["segment_revisions.id"],
            name=op.f(
                "fk_voice_training_samples_source_revision_id_segment_revisions"
            ),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["voice_profile_id"],
            ["voice_profiles.id"],
            name=op.f(
                "fk_voice_training_samples_voice_profile_id_voice_profiles"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_voice_training_samples")),
        sa.UniqueConstraint(
            "voice_profile_id",
            "segment_id",
            name=op.f("uq_voice_training_sample_profile_segment"),
        ),
    )
    for column in (
        "active",
        "eligible",
        "global_speaker_id",
        "input_hash",
        "media_file_id",
        "quality_grade",
        "recommended",
        "segment_id",
        "selection",
        "source_asset_id",
        "source_revision_id",
        "voice_profile_id",
    ):
        op.create_index(
            op.f(f"ix_voice_training_samples_{column}"),
            "voice_training_samples",
            [column],
            unique=False,
        )


def downgrade() -> None:
    for column in (
        "voice_profile_id",
        "source_revision_id",
        "source_asset_id",
        "selection",
        "segment_id",
        "recommended",
        "quality_grade",
        "media_file_id",
        "input_hash",
        "global_speaker_id",
        "eligible",
        "active",
    ):
        op.drop_index(
            op.f(f"ix_voice_training_samples_{column}"),
            table_name="voice_training_samples",
        )
    op.drop_table("voice_training_samples")
