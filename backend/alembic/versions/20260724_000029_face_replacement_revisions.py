"""Add immutable corrective face-replacement revision lineage.

Revision ID: 20260724_000029
Revises: 20260724_000028
"""

import sqlalchemy as sa
from alembic import op

revision = "20260724_000029"
down_revision = "20260724_000028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "face_replacement_requests",
        sa.Column(
            "parent_request_id",
            sa.Uuid(),
            sa.ForeignKey(
                "face_replacement_requests.id",
                ondelete="RESTRICT",
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "face_replacement_requests",
        sa.Column(
            "revision_number",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
    )
    op.add_column(
        "face_replacement_requests",
        sa.Column(
            "revision_reason",
            sa.Text(),
            nullable=False,
            server_default="",
        ),
    )
    op.create_index(
        "ix_face_replacement_requests_parent_request_id",
        "face_replacement_requests",
        ["parent_request_id"],
    )
    op.create_check_constraint(
        "face_replacement_revision_positive",
        "face_replacement_requests",
        "revision_number > 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        "face_replacement_revision_positive",
        "face_replacement_requests",
        type_="check",
    )
    op.drop_index(
        "ix_face_replacement_requests_parent_request_id",
        table_name="face_replacement_requests",
    )
    op.drop_column("face_replacement_requests", "revision_reason")
    op.drop_column("face_replacement_requests", "revision_number")
    op.drop_column("face_replacement_requests", "parent_request_id")
