"""Remove obsolete test-engine defaults from workspace settings.

Revision ID: 20260720_000007
Revises: 20260720_000006
"""

from alembic import op

revision = "20260720_000007"
down_revision = "20260720_000006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "DELETE FROM settings "
        "WHERE key LIKE 'engine_default.%' AND value LIKE 'stub-%'"
    )


def downgrade() -> None:
    # Removed defaults cannot be reconstructed safely.
    pass
