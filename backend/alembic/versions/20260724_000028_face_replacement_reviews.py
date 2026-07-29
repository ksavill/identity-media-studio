"""Link face replacement requests to post-generation review.

Revision ID: 20260724_000028
Revises: 20260724_000027
"""

import sqlalchemy as sa
from alembic import op

revision = "20260724_000028"
down_revision = "20260724_000027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "face_replacement_requests",
        sa.Column(
            "review_thread_id",
            sa.Uuid(),
            sa.ForeignKey("review_threads.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_face_replacement_requests_review_thread_id",
        "face_replacement_requests",
        ["review_thread_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_face_replacement_requests_review_thread_id",
        table_name="face_replacement_requests",
    )
    op.drop_column("face_replacement_requests", "review_thread_id")
