"""Add recoverable storage quarantine records.

Revision ID: 20260723_000018
Revises: 20260723_000017
"""

import sqlalchemy as sa
from alembic import op

revision = "20260723_000018"
down_revision = "20260723_000017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "storage_quarantine",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("original_uri", sa.String(length=1000), nullable=False),
        sa.Column("quarantined_uri", sa.String(length=1000), nullable=False),
        sa.Column("storage_backend", sa.String(length=64), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("reason", sa.String(length=400), nullable=False),
        sa.Column("actor", sa.String(length=200), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "quarantined",
                "restored",
                "deleted",
                name="quarantinestatus",
                native_enum=False,
                length=32,
            ),
            nullable=False,
            server_default="quarantined",
        ),
        sa.Column(
            "quarantined_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("restored_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_storage_quarantine")),
        sa.UniqueConstraint(
            "quarantined_uri",
            name=op.f("uq_storage_quarantine_quarantined_uri"),
        ),
    )
    for column in ("original_uri", "storage_backend", "sha256", "status"):
        op.create_index(
            op.f(f"ix_storage_quarantine_{column}"),
            "storage_quarantine",
            [column],
            unique=False,
        )


def downgrade() -> None:
    for column in ("status", "sha256", "storage_backend", "original_uri"):
        op.drop_index(
            op.f(f"ix_storage_quarantine_{column}"),
            table_name="storage_quarantine",
        )
    op.drop_table("storage_quarantine")
