"""Add reversible identity operations and modality-neutral observation embeddings.

Revision ID: 20260723_000015
Revises: 20260723_000014
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision = "20260723_000015"
down_revision = "20260723_000014"
branch_labels = None
depends_on = None


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, length=32)


def upgrade() -> None:
    op.create_table(
        "identity_observation_embeddings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("observation_id", sa.Uuid(), nullable=False),
        sa.Column(
            "modality",
            _enum(
                "observationmodality",
                "audio_speaker",
                "photo_face",
                "video_face_track",
                "voice_reference",
                "manual",
            ),
            nullable=False,
        ),
        sa.Column("model_id", sa.String(length=100), nullable=False),
        sa.Column("model_version", sa.String(length=50), nullable=True),
        sa.Column("dimension", sa.Integer(), nullable=False),
        sa.Column("vector", Vector(), nullable=False),
        sa.Column("normalized", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "meta",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "dimension > 0",
            name=op.f(
                "ck_identity_observation_embeddings_identity_embedding_dimension_positive"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["observation_id"],
            ["identity_observations.id"],
            name=op.f(
                "fk_identity_observation_embeddings_observation_id_identity_observations"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "id", name=op.f("pk_identity_observation_embeddings")
        ),
        sa.UniqueConstraint(
            "observation_id",
            "model_id",
            "model_version",
            name="uq_identity_observation_embedding_model",
        ),
    )
    op.create_index(
        op.f("ix_identity_observation_embeddings_observation_id"),
        "identity_observation_embeddings",
        ["observation_id"],
    )
    op.create_index(
        op.f("ix_identity_observation_embeddings_modality"),
        "identity_observation_embeddings",
        ["modality"],
    )
    op.create_index(
        op.f("ix_identity_observation_embeddings_model_id"),
        "identity_observation_embeddings",
        ["model_id"],
    )

    op.create_table(
        "identity_operations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "type",
            _enum("identityoperationtype", "merge", "split"),
            nullable=False,
        ),
        sa.Column(
            "status",
            _enum("identityoperationstatus", "applied", "reversed"),
            nullable=False,
            server_default="applied",
        ),
        sa.Column("source_identity_id", sa.Uuid(), nullable=False),
        sa.Column("target_identity_id", sa.Uuid(), nullable=False),
        sa.Column(
            "snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("actor", sa.String(length=200), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("reversed_by", sa.String(length=200), nullable=True),
        sa.Column("reversed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "source_identity_id <> target_identity_id",
            name=op.f("ck_identity_operations_identity_operation_distinct"),
        ),
        sa.CheckConstraint(
            "(status = 'reversed' AND reversed_by IS NOT NULL AND reversed_at IS NOT NULL) "
            "OR (status = 'applied' AND reversed_by IS NULL AND reversed_at IS NULL)",
            name=op.f(
                "ck_identity_operations_identity_operation_reversal_valid"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["source_identity_id"],
            ["identities.id"],
            name=op.f("fk_identity_operations_source_identity_id_identities"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["target_identity_id"],
            ["identities.id"],
            name=op.f("fk_identity_operations_target_identity_id_identities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_identity_operations")),
    )
    for column in (
        "created_at",
        "source_identity_id",
        "status",
        "target_identity_id",
        "type",
    ):
        op.create_index(
            op.f(f"ix_identity_operations_{column}"),
            "identity_operations",
            [column],
        )


def downgrade() -> None:
    op.drop_table("identity_operations")
    op.drop_table("identity_observation_embeddings")
