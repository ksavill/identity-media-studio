"""Durable review queue for media import conflicts.

Revision ID: 20260724_000064
Revises: 20260724_000063
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260724_000064"
down_revision: str | None = "20260724_000063"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "media_import_conflicts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("existing_media_id", sa.Uuid(), nullable=True),
        sa.Column("result_media_id", sa.Uuid(), nullable=True),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("source_path", sa.String(length=2000), nullable=False),
        sa.Column("source_name", sa.String(length=400), nullable=False),
        sa.Column("source_path_digest", sa.String(length=64), nullable=False),
        sa.Column("incoming_sha256", sa.String(length=64), nullable=False),
        sa.Column("incoming_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column(
            "sidecars",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "import_options",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("detected_by", sa.String(length=200), nullable=False),
        sa.Column("resolution", sa.String(length=32), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=False),
        sa.Column("resolved_by", sa.String(length=200), nullable=True),
        sa.Column("resolved_at", sa.TIMESTAMP(timezone=True), nullable=True),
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
            "type IN ('exact_duplicate', 'filename_collision')",
            name="ck_media_import_conflicts_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'resolved')",
            name="ck_media_import_conflicts_status",
        ),
        sa.CheckConstraint(
            "resolution IS NULL OR resolution IN "
            "('keep_existing', 'import_new', 'attach_sidecars')",
            name="ck_media_import_conflicts_resolution",
        ),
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
        sa.ForeignKeyConstraint(
            ["existing_media_id"],
            ["media_files.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["result_media_id"],
            ["media_files.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "project_id",
        "existing_media_id",
        "result_media_id",
        "type",
        "status",
        "source_path_digest",
        "incoming_sha256",
        "detected_by",
        "resolved_by",
        "resolved_at",
    ):
        op.create_index(
            op.f(f"ix_media_import_conflicts_{column}"),
            "media_import_conflicts",
            [column],
        )
    op.create_index(
        "ix_media_import_conflicts_review",
        "media_import_conflicts",
        ["project_id", "status", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("media_import_conflicts")
