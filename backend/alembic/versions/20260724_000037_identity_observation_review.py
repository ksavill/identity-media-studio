"""Add observation-level review tags and assignment.

Revision ID: 20260724_000037
Revises: 20260724_000036
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260724_000037"
down_revision = "20260724_000036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "identity_observations",
        sa.Column(
            "review_tags",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "identity_observations",
        sa.Column("review_assigned_to", sa.String(length=200), nullable=True),
    )
    op.create_index(
        "ix_identity_observations_review_assigned_to",
        "identity_observations",
        ["review_assigned_to"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_identity_observations_review_assigned_to",
        table_name="identity_observations",
    )
    op.drop_column("identity_observations", "review_assigned_to")
    op.drop_column("identity_observations", "review_tags")
