"""Add reversible video identity range corrections.

Revision ID: 20260724_000041
Revises: 20260724_000040
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260724_000041"
down_revision = "20260724_000040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "video_identity_corrections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_observation_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("media_file_id", sa.Uuid(), nullable=False),
        sa.Column("previous_identity_id", sa.Uuid(), nullable=True),
        sa.Column("corrected_identity_id", sa.Uuid(), nullable=True),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column(
            "created_observation_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("actor", sa.String(length=200), nullable=False),
        sa.Column("reverted_by", sa.String(length=200), nullable=True),
        sa.Column("reverted_at", sa.TIMESTAMP(timezone=True), nullable=True),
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
            "start_ms >= 0 AND end_ms > start_ms",
            name="video_identity_correction_range_valid",
        ),
        sa.CheckConstraint(
            "(status = 'reverted' AND reverted_by IS NOT NULL AND reverted_at IS NOT NULL) "
            "OR (status = 'applied' AND reverted_by IS NULL AND reverted_at IS NULL)",
            name="video_identity_correction_reversal_valid",
        ),
        sa.CheckConstraint(
            "status IN ('applied', 'reverted')",
            name="video_identity_correction_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["corrected_identity_id"],
            ["identities.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["media_file_id"],
            ["media_files.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["previous_identity_id"],
            ["identities.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_observation_id"],
            ["identity_observations.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "corrected_identity_id",
        "media_file_id",
        "previous_identity_id",
        "project_id",
        "source_observation_id",
        "status",
    ):
        op.create_index(
            f"ix_video_identity_corrections_{column}",
            "video_identity_corrections",
            [column],
        )


def downgrade() -> None:
    for column in (
        "status",
        "source_observation_id",
        "project_id",
        "previous_identity_id",
        "media_file_id",
        "corrected_identity_id",
    ):
        op.drop_index(
            f"ix_video_identity_corrections_{column}",
            table_name="video_identity_corrections",
        )
    op.drop_table("video_identity_corrections")
