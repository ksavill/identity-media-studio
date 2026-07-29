"""Add approval-gated generative face replacement requests.

Revision ID: 20260723_000024
Revises: 20260723_000023
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260723_000024"
down_revision = "20260723_000023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "face_replacement_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "media_file_id",
            sa.Uuid(),
            sa.ForeignKey("media_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_asset_id",
            sa.Uuid(),
            sa.ForeignKey("assets.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "source_observation_id",
            sa.Uuid(),
            sa.ForeignKey("identity_observations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "source_identity_id",
            sa.Uuid(),
            sa.ForeignKey("identities.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "target_identity_id",
            sa.Uuid(),
            sa.ForeignKey("identities.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "target_reference_id",
            sa.Uuid(),
            sa.ForeignKey("identity_references.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "approval_request_id",
            sa.Uuid(),
            sa.ForeignKey("approval_requests.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "job_id",
            sa.Uuid(),
            sa.ForeignKey("jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "output_asset_id",
            sa.Uuid(),
            sa.ForeignKey("assets.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'awaiting_approval'"),
            nullable=False,
        ),
        sa.Column(
            "parameters",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "use_context",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "policy_snapshots",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("disclosure", sa.Text(), nullable=False),
        sa.Column("requested_by", sa.String(length=200), nullable=False),
        sa.Column("error", sa.Text(), server_default=sa.text("''"), nullable=False),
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
        sa.CheckConstraint(
            "source_identity_id IS NULL OR source_identity_id <> target_identity_id",
            name="face_replacement_distinct_identities",
        ),
        sa.CheckConstraint(
            "status IN ('awaiting_approval', 'approved', 'rejected', 'queued', "
            "'running', 'succeeded', 'failed', 'canceled')",
            name="face_replacement_status_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "project_id",
        "media_file_id",
        "source_observation_id",
        "source_identity_id",
        "target_identity_id",
        "approval_request_id",
        "job_id",
        "status",
    ):
        op.create_index(
            f"ix_face_replacement_requests_{column}",
            "face_replacement_requests",
            [column],
        )


def downgrade() -> None:
    op.drop_table("face_replacement_requests")
