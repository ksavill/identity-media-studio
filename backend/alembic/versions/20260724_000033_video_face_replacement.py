"""Add track-bounded video and editor face-replacement scope.

Revision ID: 20260724_000033
Revises: 20260724_000032
"""

import sqlalchemy as sa
from alembic import op

revision = "20260724_000033"
down_revision = "20260724_000032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "face_replacement_requests",
        sa.Column(
            "source_modality",
            sa.String(length=32),
            nullable=False,
            server_default="photo_face",
        ),
    )
    op.add_column(
        "face_replacement_requests",
        sa.Column("source_start_ms", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "face_replacement_requests",
        sa.Column("source_end_ms", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "face_replacement_requests",
        sa.Column(
            "edit_sequence_id",
            sa.Uuid(),
            sa.ForeignKey("edit_sequences.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.add_column(
        "face_replacement_requests",
        sa.Column(
            "timeline_revision_id",
            sa.Uuid(),
            sa.ForeignKey("timeline_revisions.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.add_column(
        "face_replacement_requests",
        sa.Column("timeline_clip_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "face_replacement_requests",
        sa.Column(
            "integrated_timeline_revision_id",
            sa.Uuid(),
            sa.ForeignKey("timeline_revisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "face_replacement_requests",
        sa.Column(
            "editor_integration_status",
            sa.String(length=24),
            nullable=False,
            server_default="not_requested",
        ),
    )
    for column in (
        "source_modality",
        "edit_sequence_id",
        "timeline_revision_id",
        "timeline_clip_id",
        "integrated_timeline_revision_id",
        "editor_integration_status",
    ):
        op.create_index(
            f"ix_face_replacement_requests_{column}",
            "face_replacement_requests",
            [column],
        )
    op.create_check_constraint(
        "face_replacement_source_scope_valid",
        "face_replacement_requests",
        "(source_modality = 'photo_face' AND source_start_ms IS NULL "
        "AND source_end_ms IS NULL) OR "
        "(source_modality = 'video_face_track' AND source_start_ms IS NOT NULL "
        "AND source_end_ms IS NOT NULL AND source_end_ms > source_start_ms)",
    )
    op.create_check_constraint(
        "face_replacement_editor_binding_complete",
        "face_replacement_requests",
        "(edit_sequence_id IS NULL AND timeline_revision_id IS NULL "
        "AND timeline_clip_id IS NULL) OR "
        "(edit_sequence_id IS NOT NULL AND timeline_revision_id IS NOT NULL "
        "AND timeline_clip_id IS NOT NULL)",
    )
    op.create_check_constraint(
        "face_replacement_editor_status_valid",
        "face_replacement_requests",
        "editor_integration_status IN ('not_requested', 'pending', 'applied', 'rebase_required')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "face_replacement_editor_status_valid",
        "face_replacement_requests",
        type_="check",
    )
    op.drop_constraint(
        "face_replacement_editor_binding_complete",
        "face_replacement_requests",
        type_="check",
    )
    op.drop_constraint(
        "face_replacement_source_scope_valid",
        "face_replacement_requests",
        type_="check",
    )
    for column in reversed(
        (
            "source_modality",
            "edit_sequence_id",
            "timeline_revision_id",
            "timeline_clip_id",
            "integrated_timeline_revision_id",
            "editor_integration_status",
        )
    ):
        op.drop_index(
            f"ix_face_replacement_requests_{column}",
            table_name="face_replacement_requests",
        )
    for column in (
        "editor_integration_status",
        "integrated_timeline_revision_id",
        "timeline_clip_id",
        "timeline_revision_id",
        "edit_sequence_id",
        "source_end_ms",
        "source_start_ms",
        "source_modality",
    ):
        op.drop_column("face_replacement_requests", column)
