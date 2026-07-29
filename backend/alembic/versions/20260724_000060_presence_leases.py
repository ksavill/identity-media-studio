"""Ephemeral project editor and reviewer presence leases.

Revision ID: 20260724_000060
Revises: 20260724_000059
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260724_000060"
down_revision: str | None = "20260724_000059"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "presence_leases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("surface", sa.String(length=16), nullable=False),
        sa.Column("context_id", sa.Uuid(), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column(
            "started_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_seen_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["user_sessions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "session_id",
            "client_id",
            name="uq_presence_lease_session_client",
        ),
    )
    for column in (
        "user_id",
        "session_id",
        "client_id",
        "project_id",
        "surface",
        "context_id",
        "last_seen_at",
        "expires_at",
    ):
        op.create_index(
            op.f(f"ix_presence_leases_{column}"),
            "presence_leases",
            [column],
        )


def downgrade() -> None:
    op.drop_table("presence_leases")
