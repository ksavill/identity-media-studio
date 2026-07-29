"""Add source-channel evidence to diarized segments.

Revision ID: 20260724_000050
Revises: 20260724_000049
"""

import sqlalchemy as sa
from alembic import op

revision = "20260724_000050"
down_revision = "20260724_000049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "segments",
        sa.Column("channel_index", sa.Integer(), nullable=True),
    )
    op.add_column(
        "segments",
        sa.Column("channel_label", sa.String(length=100), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_segments_segment_channel_index_valid"),
        "segments",
        "channel_index IS NULL OR (channel_index >= 0 AND channel_index < 32)",
    )
    op.create_check_constraint(
        op.f("ck_segments_segment_channel_evidence_complete"),
        "segments",
        "(channel_index IS NULL) = (channel_label IS NULL)",
    )
    op.create_index(
        "ix_segments_channel_index",
        "segments",
        ["channel_index"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_segments_channel_index", table_name="segments")
    op.drop_constraint(
        op.f("ck_segments_segment_channel_evidence_complete"),
        "segments",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_segments_segment_channel_index_valid"),
        "segments",
        type_="check",
    )
    op.drop_column("segments", "channel_label")
    op.drop_column("segments", "channel_index")
