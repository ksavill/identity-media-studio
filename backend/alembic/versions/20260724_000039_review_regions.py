"""Add normalized media regions to review annotations.

Revision ID: 20260724_000039
Revises: 20260724_000038
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260724_000039"
down_revision = "20260724_000038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "review_threads",
        sa.Column(
            "region",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("review_threads", "region")
