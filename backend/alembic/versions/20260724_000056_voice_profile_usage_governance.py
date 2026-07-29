"""Per-profile voice usage limits and required approval policy.

Revision ID: 20260724_000056
Revises: 20260724_000055
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260724_000056"
down_revision: str | None = "20260724_000055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "voice_profiles",
        sa.Column(
            "usage_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.create_table(
        "voice_profile_usages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("voice_profile_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column(
            "action",
            sa.Enum(
                "analyze",
                "identify",
                "train",
                "convert",
                "generate",
                "replace",
                "publish",
                "share",
                "export",
                "delete",
                name="rightsaction",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("mode", sa.String(length=64), nullable=False),
        sa.Column("actor", sa.String(length=200), nullable=False),
        sa.Column("subject_type", sa.String(length=64), nullable=False),
        sa.Column("subject_id", sa.String(length=64), nullable=False),
        sa.Column("policy_decision_id", sa.Uuid(), nullable=False),
        sa.Column("approval_request_id", sa.Uuid(), nullable=True),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "policy_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["approval_request_id"],
            ["approval_requests.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["policy_decision_id"],
            ["rights_policy_decisions.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["voice_profile_id"],
            ["voice_profiles.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "voice_profile_id",
            "subject_type",
            "subject_id",
            name="uq_voice_profile_usage_subject",
        ),
    )
    op.create_index(
        op.f("ix_voice_profile_usages_voice_profile_id"),
        "voice_profile_usages",
        ["voice_profile_id"],
    )
    op.create_index(
        op.f("ix_voice_profile_usages_project_id"),
        "voice_profile_usages",
        ["project_id"],
    )
    op.create_index(
        op.f("ix_voice_profile_usages_action"),
        "voice_profile_usages",
        ["action"],
    )
    op.create_index(
        op.f("ix_voice_profile_usages_mode"),
        "voice_profile_usages",
        ["mode"],
    )
    op.create_index(
        op.f("ix_voice_profile_usages_actor"),
        "voice_profile_usages",
        ["actor"],
    )
    op.create_index(
        op.f("ix_voice_profile_usages_policy_decision_id"),
        "voice_profile_usages",
        ["policy_decision_id"],
    )
    op.create_index(
        op.f("ix_voice_profile_usages_approval_request_id"),
        "voice_profile_usages",
        ["approval_request_id"],
    )
    op.create_index(
        op.f("ix_voice_profile_usages_input_hash"),
        "voice_profile_usages",
        ["input_hash"],
    )
    op.create_index(
        op.f("ix_voice_profile_usages_created_at"),
        "voice_profile_usages",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_table("voice_profile_usages")
    op.drop_column("voice_profiles", "usage_policy")
