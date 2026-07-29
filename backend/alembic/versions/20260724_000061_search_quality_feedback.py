"""Privacy-bounded search impressions and human result feedback.

Revision ID: 20260724_000061
Revises: 20260724_000060
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260724_000061"
down_revision: str | None = "20260724_000060"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "search_query_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("query_digest", sa.String(length=64), nullable=False),
        sa.Column("match_count", sa.Integer(), nullable=False),
        sa.Column("returned_count", sa.Integer(), nullable=False),
        sa.Column("page_offset", sa.Integer(), nullable=False),
        sa.Column(
            "result_kinds",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(query_digest) = 64",
            name="search_query_event_digest_valid",
        ),
        sa.CheckConstraint(
            "match_count >= 0 AND returned_count >= 0 AND page_offset >= 0",
            name="search_query_event_counts_nonnegative",
        ),
        sa.CheckConstraint(
            "returned_count <= match_count",
            name="search_query_event_returned_bounded",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("user_id", "project_id", "query_digest", "created_at"):
        op.create_index(
            op.f(f"ix_search_query_events_{column}"),
            "search_query_events",
            [column],
        )

    op.create_table(
        "search_result_feedback",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("query_event_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("result_kind", sa.String(length=32), nullable=False),
        sa.Column("result_entity_id", sa.String(length=64), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("opened_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("judgment", sa.String(length=16), nullable=True),
        sa.Column("judged_at", sa.TIMESTAMP(timezone=True), nullable=True),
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
            "result_kind IN ('project', 'media', 'transcript', 'identity', 'appearance', "
            "'metadata', 'caption', 'rights', 'provenance')",
            name="search_feedback_kind_valid",
        ),
        sa.CheckConstraint("rank > 0", name="search_feedback_rank_positive"),
        sa.CheckConstraint(
            "judgment IS NULL OR judgment IN ('useful', 'not_useful')",
            name="search_feedback_judgment_valid",
        ),
        sa.CheckConstraint(
            "(judgment IS NULL AND judged_at IS NULL) OR "
            "(judgment IS NOT NULL AND judged_at IS NOT NULL)",
            name="search_feedback_judgment_time_valid",
        ),
        sa.ForeignKeyConstraint(
            ["query_event_id"],
            ["search_query_events.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "query_event_id",
            "result_kind",
            "result_entity_id",
            name="uq_search_feedback_event_result",
        ),
    )
    for column in ("query_event_id", "user_id", "result_kind", "opened_at", "judgment"):
        op.create_index(
            op.f(f"ix_search_result_feedback_{column}"),
            "search_result_feedback",
            [column],
        )


def downgrade() -> None:
    op.drop_table("search_result_feedback")
    op.drop_table("search_query_events")
