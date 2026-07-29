"""Add model/provider evaluation and routing governance.

Revision ID: 20260723_000019
Revises: 20260723_000018
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260723_000019"
down_revision = "20260723_000018"
branch_labels = None
depends_on = None


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, length=32)


def _json(name: str, default: str) -> sa.Column:
    return sa.Column(
        name,
        postgresql.JSONB(astext_type=sa.Text()),
        server_default=sa.text(default),
        nullable=False,
    )


def _timestamps() -> list[sa.Column]:
    return [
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
    ]


def _indexes(table: str, *columns: str) -> None:
    for column in columns:
        op.create_index(op.f(f"ix_{table}_{column}"), table, [column], unique=False)


def upgrade() -> None:
    op.create_table(
        "model_providers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "deployment",
            _enum("providerdeployment", "local", "hosted", "custom"),
            nullable=False,
        ),
        sa.Column(
            "lifecycle",
            _enum(
                "providerlifecycle",
                "draft",
                "evaluating",
                "approved",
                "deprecated",
                "disabled",
            ),
            nullable=False,
            server_default="draft",
        ),
        _json("capabilities", "'[]'::jsonb"),
        _json("modalities", "'[]'::jsonb"),
        sa.Column("version", sa.String(length=100), nullable=False),
        sa.Column("checksum", sa.String(length=128), nullable=True),
        sa.Column("source", sa.String(length=500), server_default="", nullable=False),
        sa.Column("license", sa.String(length=200), server_default="", nullable=False),
        _json("hardware", "'{}'::jsonb"),
        _json("limitations", "'[]'::jsonb"),
        _json("model_card", "'{}'::jsonb"),
        _json("setup_requirements", "'[]'::jsonb"),
        sa.Column(
            "readiness",
            sa.String(length=32),
            server_default="unknown",
            nullable=False,
        ),
        sa.Column(
            "health",
            sa.String(length=32),
            server_default="unknown",
            nullable=False,
        ),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("cost_per_unit", sa.Float(), nullable=True),
        _json("quota", "'{}'::jsonb"),
        _json("policy_eligibility", "'{}'::jsonb"),
        _json("data_locations", "'[]'::jsonb"),
        sa.Column("enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "consecutive_failures",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("circuit_open_until", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("promoted_evaluation_run_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_providers")),
    )
    op.create_index(
        op.f("ix_model_providers_key"),
        "model_providers",
        ["key"],
        unique=True,
    )
    _indexes(
        "model_providers",
        "deployment",
        "lifecycle",
        "readiness",
        "health",
        "enabled",
        "circuit_open_until",
    )

    op.create_table(
        "evaluation_datasets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("version", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        _json("capabilities", "'[]'::jsonb"),
        _json("modalities", "'[]'::jsonb"),
        sa.Column("ground_truth_asset_id", sa.Uuid(), nullable=True),
        sa.Column("checksum", sa.String(length=128), nullable=True),
        sa.Column("source", sa.String(length=500), server_default="", nullable=False),
        sa.Column("license", sa.String(length=200), server_default="", nullable=False),
        _json("cohorts", "'{}'::jsonb"),
        _json("provenance", "'{}'::jsonb"),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["ground_truth_asset_id"],
            ["assets.id"],
            name=op.f("fk_evaluation_datasets_ground_truth_asset_id_assets"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_datasets")),
        sa.UniqueConstraint(
            "key",
            "version",
            name="uq_evaluation_dataset_key_version",
        ),
    )
    _indexes("evaluation_datasets", "key", "ground_truth_asset_id")

    op.create_table(
        "evaluation_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("capability", sa.String(length=100), nullable=False),
        sa.Column(
            "status",
            _enum(
                "evaluationrunstatus",
                "draft",
                "running",
                "passed",
                "failed",
            ),
            nullable=False,
            server_default="draft",
        ),
        _json("metrics", "'{}'::jsonb"),
        _json("cohort_metrics", "'{}'::jsonb"),
        _json("thresholds", "'{}'::jsonb"),
        _json("parameters", "'{}'::jsonb"),
        sa.Column("seed", sa.BigInteger(), nullable=True),
        _json("hardware", "'{}'::jsonb"),
        _json("lineage", "'{}'::jsonb"),
        _json("human_rubric", "'{}'::jsonb"),
        sa.Column("shadow", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("reviewed_by", sa.String(length=200), nullable=True),
        sa.Column("reviewed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["evaluation_datasets.id"],
            name=op.f("fk_evaluation_runs_dataset_id_evaluation_datasets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["model_providers.id"],
            name=op.f("fk_evaluation_runs_provider_id_model_providers"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_runs")),
    )
    _indexes(
        "evaluation_runs",
        "provider_id",
        "dataset_id",
        "capability",
        "status",
        "shadow",
    )

    op.create_table(
        "routing_policies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("capability", sa.String(length=100), nullable=False),
        sa.Column(
            "mode",
            _enum(
                "routingmode",
                "preferred",
                "ordered_fallback",
                "local_only",
                "approval_required",
            ),
            nullable=False,
        ),
        sa.Column("preferred_provider_id", sa.Uuid(), nullable=True),
        _json("fallback_provider_ids", "'[]'::jsonb"),
        _json("constraints", "'{}'::jsonb"),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["preferred_provider_id"],
            ["model_providers.id"],
            name=op.f("fk_routing_policies_preferred_provider_id_model_providers"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_routing_policies_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_routing_policies")),
    )
    _indexes(
        "routing_policies",
        "project_id",
        "capability",
        "mode",
        "preferred_provider_id",
        "active",
    )

    op.create_table(
        "route_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.String(length=100), nullable=False),
        sa.Column("context_hash", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("capability", sa.String(length=100), nullable=False),
        sa.Column("routing_policy_id", sa.Uuid(), nullable=True),
        sa.Column("selected_provider_id", sa.Uuid(), nullable=True),
        sa.Column("evaluation_run_id", sa.Uuid(), nullable=True),
        sa.Column("mode", sa.String(length=32), nullable=False),
        _json("candidates", "'[]'::jsonb"),
        _json("reasons", "'[]'::jsonb"),
        _json("context", "'{}'::jsonb"),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["evaluation_run_id"],
            ["evaluation_runs.id"],
            name=op.f("fk_route_decisions_evaluation_run_id_evaluation_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_route_decisions_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["routing_policy_id"],
            ["routing_policies.id"],
            name=op.f("fk_route_decisions_routing_policy_id_routing_policies"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["selected_provider_id"],
            ["model_providers.id"],
            name=op.f("fk_route_decisions_selected_provider_id_model_providers"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_route_decisions")),
    )
    _indexes(
        "route_decisions",
        "request_id",
        "context_hash",
        "project_id",
        "capability",
        "routing_policy_id",
        "selected_provider_id",
        "evaluation_run_id",
        "created_at",
    )

    op.create_table(
        "provider_usage",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("route_decision_id", sa.Uuid(), nullable=False),
        sa.Column("provider_id", sa.Uuid(), nullable=False),
        sa.Column("capability", sa.String(length=100), nullable=False),
        sa.Column("units", sa.Float(), server_default="0", nullable=False),
        sa.Column("cost", sa.Float(), server_default="0", nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("success", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["model_providers.id"],
            name=op.f("fk_provider_usage_provider_id_model_providers"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["route_decision_id"],
            ["route_decisions.id"],
            name=op.f("fk_provider_usage_route_decision_id_route_decisions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_usage")),
    )
    _indexes(
        "provider_usage",
        "route_decision_id",
        "provider_id",
        "capability",
        "success",
        "created_at",
    )


def downgrade() -> None:
    for table, columns in (
        (
            "provider_usage",
            (
                "created_at",
                "success",
                "capability",
                "provider_id",
                "route_decision_id",
            ),
        ),
        (
            "route_decisions",
            (
                "created_at",
                "evaluation_run_id",
                "selected_provider_id",
                "routing_policy_id",
                "capability",
                "project_id",
                "context_hash",
                "request_id",
            ),
        ),
        (
            "routing_policies",
            (
                "active",
                "preferred_provider_id",
                "mode",
                "capability",
                "project_id",
            ),
        ),
        (
            "evaluation_runs",
            ("shadow", "status", "capability", "dataset_id", "provider_id"),
        ),
        (
            "evaluation_datasets",
            ("ground_truth_asset_id", "key"),
        ),
        (
            "model_providers",
            (
                "circuit_open_until",
                "enabled",
                "health",
                "readiness",
                "lifecycle",
                "deployment",
                "key",
            ),
        ),
    ):
        for column in columns:
            op.drop_index(op.f(f"ix_{table}_{column}"), table_name=table)
        op.drop_table(table)
