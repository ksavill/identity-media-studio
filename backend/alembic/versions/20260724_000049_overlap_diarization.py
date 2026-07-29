"""Add explicit overlapping-speaker evidence to transcript segments.

Revision ID: 20260724_000049
Revises: 20260724_000048
"""

import sqlalchemy as sa
from alembic import op

revision = "20260724_000049"
down_revision = "20260724_000048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "segments",
        sa.Column(
            "overlap_status",
            sa.String(length=16),
            server_default=sa.text("'none'"),
            nullable=False,
        ),
    )
    op.add_column(
        "segments",
        sa.Column("overlap_confidence", sa.Float(), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_segments_segment_overlap_status_valid"),
        "segments",
        "overlap_status IN ('none', 'detected', 'confirmed')",
    )
    op.create_check_constraint(
        op.f("ck_segments_segment_overlap_confidence_valid"),
        "segments",
        "overlap_confidence IS NULL OR "
        "(overlap_confidence >= 0 AND overlap_confidence <= 1)",
    )
    op.create_check_constraint(
        op.f("ck_segments_segment_overlap_none_has_no_confidence"),
        "segments",
        "overlap_status != 'none' OR overlap_confidence IS NULL",
    )
    op.create_index(
        "ix_segments_overlap_review",
        "segments",
        ["overlap_status"],
        unique=False,
        postgresql_where=sa.text("overlap_status != 'none'"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_segments_overlap_review",
        table_name="segments",
        postgresql_where=sa.text("overlap_status != 'none'"),
    )
    op.drop_constraint(
        op.f("ck_segments_segment_overlap_none_has_no_confidence"),
        "segments",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_segments_segment_overlap_confidence_valid"),
        "segments",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_segments_segment_overlap_status_valid"),
        "segments",
        type_="check",
    )
    op.drop_column("segments", "overlap_confidence")
    op.drop_column("segments", "overlap_status")
