"""governed voice conversion render batches

Revision ID: 20260724_000055
Revises: 20260724_000054
Create Date: 2026-07-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260724_000055"
down_revision: str | None = "20260724_000054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # `renderstatus` is a VARCHAR(32) (native_enum=False, no CHECK constraint), per the
    # schema-wide "enums as VARCHAR + CHECK" convention, so the `canceled` value stores
    # without any type change. A prior `ALTER TYPE renderstatus ADD VALUE` was incorrect
    # (there is no native enum type) and failed on a fresh database.
    op.create_table(
        "render_batches",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "length(input_hash) = 64",
            name="render_batch_input_hash_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_render_batches_project_id",
        "render_batches",
        ["project_id"],
    )
    op.create_index(
        "ix_render_batches_input_hash",
        "render_batches",
        ["input_hash"],
    )
    op.create_index(
        "ix_render_batches_created_by",
        "render_batches",
        ["created_by"],
    )

    op.create_table(
        "render_batch_items",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "batch_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("render_batches.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "media_file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("media_files.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("segment_revisions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "target_speaker_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("speakers.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "voice_profile_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("voice_profiles.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "render_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("clone_renders.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "attempt_count",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "position >= 0",
            name="render_batch_item_position_valid",
        ),
        sa.CheckConstraint(
            "attempt_count > 0",
            name="render_batch_item_attempt_count_positive",
        ),
        sa.CheckConstraint(
            "length(input_hash) = 64",
            name="render_batch_item_input_hash_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "batch_id",
            "position",
            name="uq_render_batch_item_position",
        ),
        sa.UniqueConstraint(
            "batch_id",
            "media_file_id",
            "target_speaker_id",
            name="uq_render_batch_item_target",
        ),
    )
    for column in ("batch_id", "media_file_id", "render_id", "input_hash"):
        op.create_index(
            f"ix_render_batch_items_{column}",
            "render_batch_items",
            [column],
        )


def downgrade() -> None:
    op.drop_table("render_batch_items")
    op.drop_table("render_batches")
