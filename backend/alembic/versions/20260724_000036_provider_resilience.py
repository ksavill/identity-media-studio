"""Add enforceable provider resilience and delayed retry state.

Revision ID: 20260724_000036
Revises: 20260724_000035
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260724_000036"
down_revision = "20260724_000035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "model_providers",
        sa.Column(
            "operational_limits",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "provider_usage",
        sa.Column("attempt", sa.Integer(), server_default="1", nullable=False),
    )
    op.create_check_constraint(
        "provider_usage_attempt_positive",
        "provider_usage",
        "attempt > 0",
    )
    op.create_unique_constraint(
        "uq_provider_usage_route_attempt",
        "provider_usage",
        ["route_decision_id", "attempt"],
    )
    op.add_column(
        "jobs",
        sa.Column(
            "available_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.drop_index(
        "ix_jobs_claim",
        table_name="jobs",
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index(
        "ix_jobs_claim",
        "jobs",
        ["lane", "priority", "available_at", "queued_at"],
        postgresql_where=sa.text("status = 'queued'"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_jobs_claim",
        table_name="jobs",
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index(
        "ix_jobs_claim",
        "jobs",
        ["lane", "priority", "queued_at"],
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.drop_column("jobs", "available_at")
    op.drop_constraint(
        "uq_provider_usage_route_attempt",
        "provider_usage",
        type_="unique",
    )
    op.drop_constraint(
        "provider_usage_attempt_positive",
        "provider_usage",
        type_="check",
    )
    op.drop_column("provider_usage", "attempt")
    op.drop_column("model_providers", "operational_limits")
