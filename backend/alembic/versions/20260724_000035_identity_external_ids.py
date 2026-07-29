"""Add namespaced external identity identifiers.

Revision ID: 20260724_000035
Revises: 20260724_000034
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260724_000035"
down_revision = "20260724_000034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "identity_external_ids",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("identity_id", sa.Uuid(), nullable=False),
        sa.Column("system", sa.String(length=80), nullable=False),
        sa.Column("namespace", sa.String(length=120), nullable=False),
        sa.Column("value", sa.String(length=300), nullable=False),
        sa.Column("normalized_value", sa.String(length=300), nullable=False),
        sa.Column("url", sa.String(length=1000), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("verified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("verified_by", sa.String(length=200), nullable=True),
        sa.Column("created_by", sa.String(length=200), nullable=False),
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
        sa.CheckConstraint("btrim(system) <> ''", name="identity_external_id_system_present"),
        sa.CheckConstraint(
            "btrim(namespace) <> ''",
            name="identity_external_id_namespace_present",
        ),
        sa.CheckConstraint("btrim(value) <> ''", name="identity_external_id_value_present"),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["identities.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "system",
            "namespace",
            "normalized_value",
            name="uq_identity_external_id_binding",
        ),
    )
    op.create_index(
        "ix_identity_external_ids_identity_id",
        "identity_external_ids",
        ["identity_id"],
    )
    op.create_index(
        "ix_identity_external_ids_system_namespace",
        "identity_external_ids",
        ["system", "namespace"],
    )
    op.create_index(
        "ix_identity_external_ids_value_trgm",
        "identity_external_ids",
        ["value"],
        postgresql_using="gin",
        postgresql_ops={"value": "gin_trgm_ops"},
    )


def downgrade() -> None:
    op.drop_index(
        "ix_identity_external_ids_value_trgm",
        table_name="identity_external_ids",
        postgresql_using="gin",
    )
    op.drop_index(
        "ix_identity_external_ids_system_namespace",
        table_name="identity_external_ids",
    )
    op.drop_index(
        "ix_identity_external_ids_identity_id",
        table_name="identity_external_ids",
    )
    op.drop_table("identity_external_ids")
