"""identity-owner approval mandate for governed face replacement

Revision ID: 20260725_000065
Revises: 20260724_000064
Create Date: 2026-07-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260725_000065"
down_revision: str | None = "20260724_000064"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "rights_policies",
        sa.Column(
            "owner_approval_required",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "face_replacement_requests",
        sa.Column(
            "owner_approval_request_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("approval_requests.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_face_replacement_requests_owner_approval_request_id",
        "face_replacement_requests",
        ["owner_approval_request_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_face_replacement_requests_owner_approval_request_id")
    op.drop_column("face_replacement_requests", "owner_approval_request_id")
    op.drop_column("rights_policies", "owner_approval_required")
