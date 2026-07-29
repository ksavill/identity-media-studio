"""Add restricted face-replacement preview linkage.

Revision ID: 20260724_000027
Revises: 20260723_000026
"""

import sqlalchemy as sa
from alembic import op

revision = "20260724_000027"
down_revision = "20260723_000026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "face_replacement_requests",
        sa.Column(
            "preview_asset_id",
            sa.Uuid(),
            sa.ForeignKey("assets.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_face_replacement_requests_preview_asset_id",
        "face_replacement_requests",
        ["preview_asset_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_face_replacement_requests_preview_asset_id",
        table_name="face_replacement_requests",
    )
    op.drop_column("face_replacement_requests", "preview_asset_id")
