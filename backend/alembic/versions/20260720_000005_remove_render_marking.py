"""Remove obsolete render marking fields and setting.

Revision ID: 20260720_000005
Revises: 20260715_000004
"""

from alembic import op
import sqlalchemy as sa

revision = "20260720_000005"
down_revision = "20260715_000004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # IF EXISTS supports databases created from either the original migrations or
    # the updated baseline while this feature was still under development.
    op.execute("ALTER TABLE clone_renders DROP COLUMN IF EXISTS watermarked")
    op.execute("ALTER TABLE voice_lab_renders DROP COLUMN IF EXISTS watermarked")
    op.execute("DELETE FROM settings WHERE key = 'engine_default.watermark'")


def downgrade() -> None:
    op.add_column(
        "clone_renders",
        sa.Column("watermarked", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "voice_lab_renders",
        sa.Column("watermarked", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
