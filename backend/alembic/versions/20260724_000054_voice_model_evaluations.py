"""Add blind side-by-side voice model evaluations and ratings.

Revision ID: 20260724_000054
Revises: 20260724_000053
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260724_000054"
down_revision = "20260724_000053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "voice_model_evaluations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("source_asset_id", sa.Uuid(), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "policy_decision_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("revealed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("revealed_by", sa.String(length=200), nullable=True),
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
            "length(input_hash) = 64",
            name=op.f(
                "ck_voice_model_evaluations_voice_model_evaluation_input_hash_valid"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_voice_model_evaluations_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_asset_id"],
            ["assets.id"],
            name=op.f("fk_voice_model_evaluations_source_asset_id_assets"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_voice_model_evaluations")),
    )
    for column in ("created_by", "input_hash", "project_id", "source_asset_id"):
        op.create_index(
            op.f(f"ix_voice_model_evaluations_{column}"),
            "voice_model_evaluations",
            [column],
            unique=False,
        )

    op.create_table(
        "voice_model_evaluation_candidates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("evaluation_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=8), nullable=False),
        sa.Column("render_id", sa.Uuid(), nullable=False),
        sa.Column("voice_profile_id", sa.Uuid(), nullable=False),
        sa.Column(
            "model_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "automated_metrics",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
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
        sa.ForeignKeyConstraint(
            ["evaluation_id"],
            ["voice_model_evaluations.id"],
            name=op.f(
                "fk_voice_model_evaluation_candidates_evaluation_id_voice_model_evaluations"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["render_id"],
            ["voice_lab_renders.id"],
            name=op.f(
                "fk_voice_model_evaluation_candidates_render_id_voice_lab_renders"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["voice_profile_id"],
            ["voice_profiles.id"],
            name=op.f(
                "fk_voice_model_evaluation_candidates_voice_profile_id_voice_profiles"
            ),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "id",
            name=op.f("pk_voice_model_evaluation_candidates"),
        ),
        sa.UniqueConstraint(
            "evaluation_id",
            "label",
            name=op.f("uq_voice_model_evaluation_candidate_label"),
        ),
        sa.UniqueConstraint(
            "render_id",
            name=op.f("uq_voice_model_evaluation_candidates_render_id"),
        ),
    )
    for column in ("evaluation_id", "render_id", "voice_profile_id"):
        op.create_index(
            op.f(f"ix_voice_model_evaluation_candidates_{column}"),
            "voice_model_evaluation_candidates",
            [column],
            unique=column == "render_id",
        )

    op.create_table(
        "voice_model_evaluation_ratings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("evaluation_id", sa.Uuid(), nullable=False),
        sa.Column("reviewer", sa.String(length=200), nullable=False),
        sa.Column("blind", sa.Boolean(), nullable=False),
        sa.Column(
            "ratings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("preferred_label", sa.String(length=8), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["evaluation_id"],
            ["voice_model_evaluations.id"],
            name=op.f(
                "fk_voice_model_evaluation_ratings_evaluation_id_voice_model_evaluations"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "id",
            name=op.f("pk_voice_model_evaluation_ratings"),
        ),
        sa.UniqueConstraint(
            "evaluation_id",
            "reviewer",
            name=op.f("uq_voice_model_evaluation_rating_reviewer"),
        ),
    )
    for column in ("blind", "evaluation_id", "reviewer"):
        op.create_index(
            op.f(f"ix_voice_model_evaluation_ratings_{column}"),
            "voice_model_evaluation_ratings",
            [column],
            unique=False,
        )


def downgrade() -> None:
    for column in ("reviewer", "evaluation_id", "blind"):
        op.drop_index(
            op.f(f"ix_voice_model_evaluation_ratings_{column}"),
            table_name="voice_model_evaluation_ratings",
        )
    op.drop_table("voice_model_evaluation_ratings")
    for column in ("voice_profile_id", "render_id", "evaluation_id"):
        op.drop_index(
            op.f(f"ix_voice_model_evaluation_candidates_{column}"),
            table_name="voice_model_evaluation_candidates",
        )
    op.drop_table("voice_model_evaluation_candidates")
    for column in ("source_asset_id", "project_id", "input_hash", "created_by"):
        op.drop_index(
            op.f(f"ix_voice_model_evaluations_{column}"),
            table_name="voice_model_evaluations",
        )
    op.drop_table("voice_model_evaluations")
