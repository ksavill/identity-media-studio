"""Add approval-bound multilingual dubbing renders.

Revision ID: 20260724_000052
Revises: 20260724_000051
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260724_000052"
down_revision = "20260724_000051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dubbing_renders",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("media_file_id", sa.Uuid(), nullable=False),
        sa.Column("translation_asset_id", sa.Uuid(), nullable=False),
        sa.Column("source_revision_id", sa.Uuid(), nullable=False),
        sa.Column("target_language", sa.String(length=35), nullable=False),
        sa.Column(
            "voice_assignments",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("approval_request_id", sa.Uuid(), nullable=True),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("output_asset_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "running",
                "succeeded",
                "failed",
                name="renderstatus",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "policy_decision_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "provenance",
            postgresql.JSONB(astext_type=sa.Text()),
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
            "length(input_hash) = 64",
            name=op.f("ck_dubbing_renders_dubbing_render_input_hash_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["approval_request_id"],
            ["approval_requests.id"],
            name=op.f("fk_dubbing_renders_approval_request_id_approval_requests"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_dubbing_renders_job_id_jobs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["media_file_id"],
            ["media_files.id"],
            name=op.f("fk_dubbing_renders_media_file_id_media_files"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["output_asset_id"],
            ["assets.id"],
            name=op.f("fk_dubbing_renders_output_asset_id_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_dubbing_renders_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_revision_id"],
            ["segment_revisions.id"],
            name=op.f("fk_dubbing_renders_source_revision_id_segment_revisions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["translation_asset_id"],
            ["assets.id"],
            name=op.f("fk_dubbing_renders_translation_asset_id_assets"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dubbing_renders")),
    )
    for column in (
        "approval_request_id",
        "input_hash",
        "job_id",
        "media_file_id",
        "project_id",
        "source_revision_id",
        "status",
        "translation_asset_id",
    ):
        op.create_index(
            op.f(f"ix_dubbing_renders_{column}"),
            "dubbing_renders",
            [column],
            unique=False,
        )


def downgrade() -> None:
    for column in (
        "translation_asset_id",
        "status",
        "source_revision_id",
        "project_id",
        "media_file_id",
        "job_id",
        "input_hash",
        "approval_request_id",
    ):
        op.drop_index(
            op.f(f"ix_dubbing_renders_{column}"),
            table_name="dubbing_renders",
        )
    op.drop_table("dubbing_renders")
