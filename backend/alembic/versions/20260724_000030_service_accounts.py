"""Add non-human service accounts and service-owned API tokens.

Revision ID: 20260724_000030
Revises: 20260724_000029
"""

import sqlalchemy as sa
from alembic import op

revision = "20260724_000030"
down_revision = "20260724_000029"
branch_labels = None
depends_on = None


def _user_role() -> sa.Enum:
    return sa.Enum(
        "admin",
        "member",
        name="userrole",
        native_enum=False,
        length=32,
    )


def upgrade() -> None:
    op.create_table(
        "service_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("role", _user_role(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=False),
        sa.Column(
            "last_used_at",
            sa.TIMESTAMP(timezone=True),
            nullable=True,
        ),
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
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_service_accounts_created_by_id",
        "service_accounts",
        ["created_by_id"],
    )
    op.create_index(
        "ix_service_accounts_is_active",
        "service_accounts",
        ["is_active"],
    )
    op.create_index(
        "ix_service_accounts_slug",
        "service_accounts",
        ["slug"],
        unique=True,
    )
    op.alter_column(
        "api_tokens",
        "created_by_id",
        existing_type=sa.Uuid(),
        nullable=True,
    )
    op.add_column(
        "api_tokens",
        sa.Column(
            "service_account_id",
            sa.Uuid(),
            sa.ForeignKey("service_accounts.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_api_tokens_service_account_id",
        "api_tokens",
        ["service_account_id"],
    )
    op.create_check_constraint(
        "api_token_exactly_one_owner",
        "api_tokens",
        "(created_by_id IS NOT NULL AND service_account_id IS NULL) OR "
        "(created_by_id IS NULL AND service_account_id IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "api_token_exactly_one_owner",
        "api_tokens",
        type_="check",
    )
    op.execute("DELETE FROM api_tokens WHERE service_account_id IS NOT NULL")
    op.drop_index(
        "ix_api_tokens_service_account_id",
        table_name="api_tokens",
    )
    op.drop_column("api_tokens", "service_account_id")
    op.alter_column(
        "api_tokens",
        "created_by_id",
        existing_type=sa.Uuid(),
        nullable=False,
    )
    op.drop_index("ix_service_accounts_slug", table_name="service_accounts")
    op.drop_index(
        "ix_service_accounts_is_active",
        table_name="service_accounts",
    )
    op.drop_index(
        "ix_service_accounts_created_by_id",
        table_name="service_accounts",
    )
    op.drop_table("service_accounts")
