"""Add expiring external review links.

Revision ID: 20260724_000040
Revises: 20260724_000039
"""

import sqlalchemy as sa
from alembic import op

revision = "20260724_000040"
down_revision = "20260724_000039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "external_review_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("source_asset_id", sa.Uuid(), nullable=False),
        sa.Column("review_asset_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("token_prefix", sa.String(length=16), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("max_views", sa.Integer(), nullable=False),
        sa.Column("view_count", sa.Integer(), nullable=False),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.String(length=200), nullable=True),
        sa.Column("revocation_reason", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "max_views > 0",
            name="external_review_link_max_views_positive",
        ),
        sa.CheckConstraint(
            "view_count >= 0 AND view_count <= max_views",
            name="external_review_link_view_count_valid",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["review_asset_id"],
            ["assets.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_asset_id"],
            ["assets.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    for column in (
        "expires_at",
        "project_id",
        "review_asset_id",
        "revoked_at",
        "source_asset_id",
        "token_prefix",
    ):
        op.create_index(
            f"ix_external_review_links_{column}",
            "external_review_links",
            [column],
        )


def downgrade() -> None:
    for column in (
        "token_prefix",
        "source_asset_id",
        "revoked_at",
        "review_asset_id",
        "project_id",
        "expires_at",
    ):
        op.drop_index(
            f"ix_external_review_links_{column}",
            table_name="external_review_links",
        )
    op.drop_table("external_review_links")
