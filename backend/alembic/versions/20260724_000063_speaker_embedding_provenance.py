"""Bind speaker embeddings to their evaluated producer job and route.

Revision ID: 20260724_000063
Revises: 20260724_000062
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260724_000063"
down_revision: str | None = "20260724_000062"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "speaker_embeddings",
        sa.Column("producer_job_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "speaker_embeddings",
        sa.Column("route_decision_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_speaker_embeddings_producer_job_id_jobs",
        "speaker_embeddings",
        "jobs",
        ["producer_job_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_speaker_embeddings_route_decision_id_route_decisions",
        "speaker_embeddings",
        "route_decisions",
        ["route_decision_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_speaker_embeddings_producer_job_id",
        "speaker_embeddings",
        ["producer_job_id"],
        unique=False,
    )
    op.create_index(
        "ix_speaker_embeddings_route_decision_id",
        "speaker_embeddings",
        ["route_decision_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_speaker_embeddings_route_decision_id",
        table_name="speaker_embeddings",
    )
    op.drop_index(
        "ix_speaker_embeddings_producer_job_id",
        table_name="speaker_embeddings",
    )
    op.drop_constraint(
        "fk_speaker_embeddings_route_decision_id_route_decisions",
        "speaker_embeddings",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_speaker_embeddings_producer_job_id_jobs",
        "speaker_embeddings",
        type_="foreignkey",
    )
    op.drop_column("speaker_embeddings", "route_decision_id")
    op.drop_column("speaker_embeddings", "producer_job_id")
