"""Encrypted Slack and Teams notification destinations and outbox.

Revision ID: 20260724_000059
Revises: 20260724_000058
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260724_000059"
down_revision: str | None = "20260724_000058"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "notification_preferences",
        sa.Column(
            "slack_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "notification_preferences",
        sa.Column(
            "teams_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.create_table(
        "notification_channel_endpoints",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("platform", sa.String(length=16), nullable=False),
        sa.Column("encrypted_url", sa.Text(), nullable=False),
        sa.Column("display_host", sa.String(length=255), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "secret_version",
            sa.Integer(),
            server_default="1",
            nullable=False,
        ),
        sa.Column("last_delivery_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "last_error",
            sa.String(length=500),
            server_default="",
            nullable=False,
        ),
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
            "platform IN ('slack', 'teams')",
            name="notification_channel_endpoint_platform_valid",
        ),
        sa.CheckConstraint(
            "secret_version > 0",
            name="notification_channel_endpoint_secret_version_positive",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "platform",
            name="uq_notification_channel_endpoint_user_platform",
        ),
    )
    for column in ("user_id", "platform", "is_active"):
        op.create_index(
            op.f(f"ix_notification_channel_endpoints_{column}"),
            "notification_channel_endpoints",
            [column],
        )
    op.create_table(
        "notification_channel_deliveries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("notification_id", sa.Uuid(), nullable=False),
        sa.Column("endpoint_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("platform", sa.String(length=16), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("scheduled_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column(
            "attempts",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("last_attempt_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("sent_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column(
            "error",
            sa.String(length=500),
            server_default="",
            nullable=False,
        ),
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
        sa.ForeignKeyConstraint(
            ["endpoint_id"],
            ["notification_channel_endpoints.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["notification_id"],
            ["notifications.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "notification_id",
            "platform",
            name="uq_notification_channel_delivery_notification_platform",
        ),
    )
    for column in (
        "notification_id",
        "endpoint_id",
        "user_id",
        "platform",
        "status",
        "scheduled_at",
    ):
        op.create_index(
            op.f(f"ix_notification_channel_deliveries_{column}"),
            "notification_channel_deliveries",
            [column],
        )


def downgrade() -> None:
    op.drop_table("notification_channel_deliveries")
    op.drop_table("notification_channel_endpoints")
    op.drop_column("notification_preferences", "teams_enabled")
    op.drop_column("notification_preferences", "slack_enabled")
