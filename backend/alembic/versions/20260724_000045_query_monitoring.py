"""Enable PostgreSQL query fingerprint statistics.

Revision ID: 20260724_000045
Revises: 20260724_000044
"""

from alembic import op

revision = "20260724_000045"
down_revision = "20260724_000044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")


def downgrade() -> None:
    op.execute("DROP EXTENSION IF EXISTS pg_stat_statements")
