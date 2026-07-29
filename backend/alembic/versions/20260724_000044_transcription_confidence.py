"""Separate ASR confidence from diarization confidence.

Revision ID: 20260724_000044
Revises: 20260724_000043
"""

import sqlalchemy as sa
from alembic import op

revision = "20260724_000044"
down_revision = "20260724_000043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "segments",
        sa.Column("transcription_confidence", sa.Float(), nullable=True),
    )
    op.create_check_constraint(
        "segment_transcription_confidence_valid",
        "segments",
        "transcription_confidence IS NULL OR "
        "(transcription_confidence >= 0 AND transcription_confidence <= 1)",
    )
    op.create_index(
        "ix_segments_transcription_confidence",
        "segments",
        ["transcription_confidence"],
        postgresql_where=sa.text("transcription_confidence IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_segments_transcription_confidence",
        table_name="segments",
    )
    op.drop_constraint(
        "segment_transcription_confidence_valid",
        "segments",
        type_="check",
    )
    op.drop_column("segments", "transcription_confidence")
