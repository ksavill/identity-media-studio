"""Remove the API-token uniqueness constraint duplicated by its unique index.

Revision ID: 20260723_000014
Revises: 20260723_000013
"""

from alembic import op

revision = "20260723_000014"
down_revision = "20260723_000013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("uq_api_tokens_token_prefix", "api_tokens", type_="unique")


def downgrade() -> None:
    op.create_unique_constraint(
        "uq_api_tokens_token_prefix", "api_tokens", ["token_prefix"]
    )
