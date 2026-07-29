"""Add reviewable face-track and diarized-speaker associations.

Revision ID: 20260724_000042
Revises: 20260724_000041
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260724_000042"
down_revision = "20260724_000041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cross_modal_identity_associations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("media_file_id", sa.Uuid(), nullable=False),
        sa.Column("face_observation_id", sa.Uuid(), nullable=False),
        sa.Column("speaker_observation_id", sa.Uuid(), nullable=False),
        sa.Column("speaker_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("temporal_overlap_ms", sa.Integer(), nullable=False),
        sa.Column("temporal_coverage", sa.Float(), nullable=False),
        sa.Column("active_speaker_score", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column(
            "evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("reviewed_by", sa.String(length=200), nullable=True),
        sa.Column("reviewed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("review_reason", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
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
            "temporal_coverage >= 0 AND temporal_coverage <= 1",
            name="cross_modal_identity_association_coverage_valid",
        ),
        sa.CheckConstraint(
            "face_observation_id <> speaker_observation_id",
            name="cross_modal_identity_association_distinct_observations",
        ),
        sa.CheckConstraint(
            "temporal_overlap_ms > 0",
            name="cross_modal_identity_association_overlap_positive",
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND reviewed_by IS NULL AND reviewed_at IS NULL) OR "
            "(status <> 'pending' AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)",
            name="cross_modal_identity_association_review_state_valid",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'rejected')",
            name="cross_modal_identity_association_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["face_observation_id"],
            ["identity_observations.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["media_file_id"],
            ["media_files.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["speaker_id"],
            ["speakers.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["speaker_observation_id"],
            ["identity_observations.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "face_observation_id",
            "speaker_observation_id",
            name="uq_cross_modal_identity_association_pair",
        ),
    )
    for column in (
        "face_observation_id",
        "media_file_id",
        "project_id",
        "speaker_id",
        "speaker_observation_id",
        "status",
    ):
        op.create_index(
            f"ix_cross_modal_identity_associations_{column}",
            "cross_modal_identity_associations",
            [column],
        )


def downgrade() -> None:
    for column in (
        "status",
        "speaker_observation_id",
        "speaker_id",
        "project_id",
        "media_file_id",
        "face_observation_id",
    ):
        op.drop_index(
            f"ix_cross_modal_identity_associations_{column}",
            table_name="cross_modal_identity_associations",
        )
    op.drop_table("cross_modal_identity_associations")
