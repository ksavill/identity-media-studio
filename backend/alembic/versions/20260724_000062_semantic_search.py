"""Evaluated semantic-search documents and provider-versioned vectors.

Revision ID: 20260724_000062
Revises: 20260724_000061
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "20260724_000062"
down_revision: str | None = "20260724_000061"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEMANTIC_EMBEDDING_DIM = 384


def upgrade() -> None:
    op.create_table(
        "semantic_search_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_key", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("media_file_id", sa.Uuid(), nullable=True),
        sa.Column("segment_id", sa.Uuid(), nullable=True),
        sa.Column("identity_id", sa.Uuid(), nullable=True),
        sa.Column("timeline_revision_id", sa.Uuid(), nullable=True),
        sa.Column("result_kind", sa.String(length=32), nullable=False),
        sa.Column("semantic_type", sa.String(length=48), nullable=False),
        sa.Column("entity_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("source_revision_id", sa.Uuid(), nullable=True),
        sa.Column("source_updated_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("start_ms", sa.Integer(), nullable=True),
        sa.Column("end_ms", sa.Integer(), nullable=True),
        sa.Column("meta", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "result_kind IN ('project', 'media', 'transcript', 'identity', "
            "'metadata', 'caption')",
            name="semantic_search_document_kind_valid",
        ),
        sa.CheckConstraint(
            "length(source_key) = 64 AND length(content_hash) = 64",
            name="semantic_search_document_hashes_valid",
        ),
        sa.CheckConstraint(
            "(start_ms IS NULL OR start_ms >= 0) AND "
            "(end_ms IS NULL OR end_ms >= start_ms)",
            name="semantic_search_document_range_valid",
        ),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["identities.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["media_file_id"],
            ["media_files.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["segment_id"],
            ["segments.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["timeline_revision_id"],
            ["timeline_revisions.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_key"),
    )
    for column in (
        "source_key",
        "project_id",
        "media_file_id",
        "segment_id",
        "identity_id",
        "timeline_revision_id",
        "result_kind",
        "semantic_type",
        "content_hash",
        "source_revision_id",
        "source_updated_at",
    ):
        op.create_index(
            op.f(f"ix_semantic_search_documents_{column}"),
            "semantic_search_documents",
            [column],
        )

    op.create_table(
        "semantic_search_embeddings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("provider_id", sa.Uuid(), nullable=False),
        sa.Column("evaluation_run_id", sa.Uuid(), nullable=False),
        sa.Column("engine_id", sa.String(length=120), nullable=False),
        sa.Column("engine_version", sa.String(length=100), nullable=False),
        sa.Column("dimension", sa.Integer(), nullable=False),
        sa.Column(
            "embedding",
            Vector(SEMANTIC_EMBEDDING_DIM),
            nullable=False,
        ),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            f"dimension = {SEMANTIC_EMBEDDING_DIM}",
            name="semantic_search_embedding_dimension_valid",
        ),
        sa.CheckConstraint(
            "length(content_hash) = 64",
            name="semantic_search_embedding_hash_valid",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["semantic_search_documents.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["evaluation_run_id"],
            ["evaluation_runs.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["model_providers.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "document_id",
            "provider_id",
            "evaluation_run_id",
            name="uq_semantic_search_embedding_document_provider_evaluation",
        ),
    )
    for column in (
        "document_id",
        "provider_id",
        "evaluation_run_id",
        "content_hash",
    ):
        op.create_index(
            op.f(f"ix_semantic_search_embeddings_{column}"),
            "semantic_search_embeddings",
            [column],
        )
    op.create_index(
        "ix_semantic_search_embeddings_provider_evaluation",
        "semantic_search_embeddings",
        ["provider_id", "evaluation_run_id"],
    )
    op.execute(
        "CREATE INDEX ix_semantic_search_embeddings_hnsw "
        "ON semantic_search_embeddings USING hnsw "
        "(embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
    )


def downgrade() -> None:
    op.drop_table("semantic_search_embeddings")
    op.drop_table("semantic_search_documents")
