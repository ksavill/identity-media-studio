"""repair the deferred media current-revision foreign key

Revision ID: 20260715_000004
Revises: 20260715_000003
"""

from alembic import op

revision = "20260715_000004"
down_revision = "20260715_000003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_foreign_key(
        "fk_media_files_current_revision_id_segment_revisions",
        "media_files",
        "segment_revisions",
        ["current_revision_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_media_files_current_revision_id_segment_revisions",
        "media_files",
        type_="foreignkey",
    )
