"""Add immutable nonlinear edit projects, sequences, and revisions.

Revision ID: 20260723_000023
Revises: 20260723_000022
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260723_000023"
down_revision = "20260723_000022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "edit_projects",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column(
            "settings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "name", name="uq_edit_project_name"),
    )
    op.create_index("ix_edit_projects_project_id", "edit_projects", ["project_id"])

    op.create_table(
        "edit_sequences",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "edit_project_id",
            sa.Uuid(),
            sa.ForeignKey("edit_projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("width", sa.Integer(), server_default=sa.text("1920"), nullable=False),
        sa.Column("height", sa.Integer(), server_default=sa.text("1080"), nullable=False),
        sa.Column(
            "frame_rate_num",
            sa.Integer(),
            server_default=sa.text("30000"),
            nullable=False,
        ),
        sa.Column(
            "frame_rate_den",
            sa.Integer(),
            server_default=sa.text("1001"),
            nullable=False,
        ),
        sa.Column(
            "audio_sample_rate",
            sa.Integer(),
            server_default=sa.text("48000"),
            nullable=False,
        ),
        sa.Column("current_revision_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("width > 0 AND height > 0", name="edit_sequence_dimensions_positive"),
        sa.CheckConstraint(
            "frame_rate_num > 0 AND frame_rate_den > 0",
            name="edit_sequence_frame_rate_positive",
        ),
        sa.CheckConstraint(
            "audio_sample_rate > 0",
            name="edit_sequence_audio_rate_positive",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("edit_project_id", "name", name="uq_edit_sequence_name"),
    )
    op.create_index(
        "ix_edit_sequences_edit_project_id",
        "edit_sequences",
        ["edit_project_id"],
    )

    op.create_table(
        "timeline_revisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "sequence_id",
            sa.Uuid(),
            sa.ForeignKey("edit_sequences.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "parent_id",
            sa.Uuid(),
            sa.ForeignKey("timeline_revisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("author", sa.String(length=200), nullable=False),
        sa.Column("note", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("revision > 0", name="timeline_revision_positive"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sequence_id", "revision", name="uq_timeline_sequence_revision"),
    )
    op.create_index(
        "ix_timeline_revisions_sequence_id",
        "timeline_revisions",
        ["sequence_id"],
    )
    op.create_index(
        "ix_timeline_revisions_parent_id",
        "timeline_revisions",
        ["parent_id"],
    )
    op.create_foreign_key(
        "fk_edit_sequence_current_revision",
        "edit_sequences",
        "timeline_revisions",
        ["current_revision_id"],
        ["id"],
        ondelete="SET NULL",
        use_alter=True,
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_edit_sequence_current_revision",
        "edit_sequences",
        type_="foreignkey",
    )
    op.drop_table("timeline_revisions")
    op.drop_table("edit_sequences")
    op.drop_table("edit_projects")
