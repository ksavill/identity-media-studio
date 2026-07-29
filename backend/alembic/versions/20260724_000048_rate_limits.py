"""Add privacy-bounded shared rate-limit counters.

Revision ID: 20260724_000048
Revises: 20260724_000047
"""

import sqlalchemy as sa
from alembic import op

revision = "20260724_000048"
down_revision = "20260724_000047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rate_limit_buckets",
        sa.Column("scope_hash", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("window_start_epoch", sa.BigInteger(), nullable=False),
        sa.Column(
            "count",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "count > 0",
            name=op.f("ck_rate_limit_buckets_rate_limit_bucket_count_positive"),
        ),
        sa.PrimaryKeyConstraint(
            "scope_hash",
            "category",
            "window_start_epoch",
        ),
    )
    op.create_index(
        "ix_rate_limit_buckets_window",
        "rate_limit_buckets",
        ["window_start_epoch"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_rate_limit_buckets_window",
        table_name="rate_limit_buckets",
    )
    op.drop_table("rate_limit_buckets")
