"""Add full-text and trigram indexes for cross-modal discovery.

Revision ID: 20260723_000025
Revises: 20260723_000024
"""

from alembic import op

revision = "20260723_000025"
down_revision = "20260723_000024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        "CREATE INDEX ix_segments_text_fts ON segments "
        "USING gin (to_tsvector('simple', coalesce(text, '')))"
    )
    op.execute(
        "CREATE INDEX ix_media_files_display_name_trgm ON media_files "
        "USING gin (display_name gin_trgm_ops)"
    )
    op.execute("CREATE INDEX ix_projects_name_trgm ON projects USING gin (name gin_trgm_ops)")
    op.execute(
        "CREATE INDEX ix_identities_display_name_trgm ON identities "
        "USING gin (display_name gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_identity_aliases_value_trgm ON identity_aliases "
        "USING gin (value gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_identity_aliases_value_trgm")
    op.execute("DROP INDEX IF EXISTS ix_identities_display_name_trgm")
    op.execute("DROP INDEX IF EXISTS ix_projects_name_trgm")
    op.execute("DROP INDEX IF EXISTS ix_media_files_display_name_trgm")
    op.execute("DROP INDEX IF EXISTS ix_segments_text_fts")
