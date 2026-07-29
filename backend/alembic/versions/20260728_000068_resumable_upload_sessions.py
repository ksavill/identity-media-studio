"""Add owned, expiring resumable upload reservations.

Revision ID: 20260728_000068
Revises: 20260727_000067
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260728_000068"
down_revision: str | None = "20260727_000067"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "resumable_upload_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("owner_key", sa.String(length=128), nullable=False),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("uploaded_bytes", sa.BigInteger(), nullable=False),
        sa.Column("chunk_size", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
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
            "chunk_size > 0",
            name=op.f(
                "ck_resumable_upload_sessions_resumable_upload_chunk_size_positive"
            ),
        ),
        sa.CheckConstraint(
            "size_bytes > 0",
            name=op.f("ck_resumable_upload_sessions_resumable_upload_size_positive"),
        ),
        sa.CheckConstraint(
            "uploaded_bytes >= 0 AND uploaded_bytes <= size_bytes",
            name=op.f("ck_resumable_upload_sessions_resumable_upload_progress_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_resumable_upload_sessions_project_id",
        "resumable_upload_sessions",
        ["project_id"],
    )
    op.create_index(
        "ix_resumable_upload_sessions_owner_key",
        "resumable_upload_sessions",
        ["owner_key"],
    )
    op.create_index(
        "ix_resumable_upload_sessions_expires_at",
        "resumable_upload_sessions",
        ["expires_at"],
    )
    op.create_index(
        "ix_resumable_upload_active_quota",
        "resumable_upload_sessions",
        ["project_id", "expires_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_resumable_upload_active_quota",
        table_name="resumable_upload_sessions",
    )
    op.drop_index(
        "ix_resumable_upload_sessions_expires_at",
        table_name="resumable_upload_sessions",
    )
    op.drop_index(
        "ix_resumable_upload_sessions_owner_key",
        table_name="resumable_upload_sessions",
    )
    op.drop_index(
        "ix_resumable_upload_sessions_project_id",
        table_name="resumable_upload_sessions",
    )
    op.drop_table("resumable_upload_sessions")
