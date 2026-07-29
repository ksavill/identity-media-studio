"""Add per-principal pinned identities.

Revision ID: 20260724_000043
Revises: 20260724_000042
"""

import sqlalchemy as sa
from alembic import op

revision = "20260724_000043"
down_revision = "20260724_000042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "identity_pins",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("identity_id", sa.Uuid(), nullable=False),
        sa.Column("principal", sa.String(length=320), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(principal) <> ''",
            name="identity_pin_principal_present",
        ),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["identities.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "identity_id",
            "principal",
            name="uq_identity_pin_principal",
        ),
    )
    op.create_index(
        "ix_identity_pins_identity_id",
        "identity_pins",
        ["identity_id"],
    )
    op.create_index(
        "ix_identity_pins_principal",
        "identity_pins",
        ["principal"],
    )


def downgrade() -> None:
    op.drop_index("ix_identity_pins_principal", table_name="identity_pins")
    op.drop_index("ix_identity_pins_identity_id", table_name="identity_pins")
    op.drop_table("identity_pins")
