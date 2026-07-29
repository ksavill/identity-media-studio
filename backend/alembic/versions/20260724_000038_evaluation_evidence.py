"""Add structured provider-evaluation evidence.

Revision ID: 20260724_000038
Revises: 20260724_000037
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260724_000038"
down_revision = "20260724_000037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "evaluation_runs",
        sa.Column(
            "calibration",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "evaluation_runs",
        sa.Column(
            "adversarial_tests",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "evaluation_runs",
        sa.Column(
            "evidence_status",
            sa.String(length=20),
            server_default="pending",
            nullable=False,
        ),
    )
    op.add_column(
        "evaluation_runs",
        sa.Column(
            "evidence_failures",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "evaluation_runs",
        sa.Column(
            "evidence_warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_evaluation_runs_evidence_status",
        "evaluation_runs",
        ["evidence_status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_evaluation_runs_evidence_status", table_name="evaluation_runs")
    op.drop_column("evaluation_runs", "evidence_warnings")
    op.drop_column("evaluation_runs", "evidence_failures")
    op.drop_column("evaluation_runs", "evidence_status")
    op.drop_column("evaluation_runs", "adversarial_tests")
    op.drop_column("evaluation_runs", "calibration")
