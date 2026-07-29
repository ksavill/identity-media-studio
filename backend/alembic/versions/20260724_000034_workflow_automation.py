"""Add reusable workflow recipes, cron schedules, and execution history.

Revision ID: 20260724_000034
Revises: 20260724_000033
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260724_000034"
down_revision = "20260724_000033"
branch_labels = None
depends_on = None


def _timestamps() -> list[sa.Column]:
    return [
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
    ]


def upgrade() -> None:
    op.create_table(
        "workflow_recipes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "steps",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "version > 0",
            name="workflow_recipe_version_positive",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "name",
            name="uq_workflow_recipe_project_name",
        ),
    )
    op.create_index(
        "ix_workflow_recipes_project_id",
        "workflow_recipes",
        ["project_id"],
    )
    op.create_index(
        "ix_workflow_recipes_is_active",
        "workflow_recipes",
        ["is_active"],
    )

    op.create_table(
        "workflow_schedules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("recipe_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("cron_expression", sa.String(length=120), nullable=False),
        sa.Column("timezone", sa.String(length=100), nullable=False),
        sa.Column("target_media_id", sa.Uuid(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("next_run_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=32), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=False),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "consecutive_failures >= 0",
            name="workflow_schedule_failures_nonnegative",
        ),
        sa.ForeignKeyConstraint(
            ["recipe_id"],
            ["workflow_recipes.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_media_id"],
            ["media_files.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "recipe_id",
            "name",
            name="uq_workflow_schedule_recipe_name",
        ),
    )
    for column in ("recipe_id", "target_media_id", "is_active", "next_run_at"):
        op.create_index(
            f"ix_workflow_schedules_{column}",
            "workflow_schedules",
            [column],
        )

    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("recipe_id", sa.Uuid(), nullable=True),
        sa.Column("schedule_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("media_file_id", sa.Uuid(), nullable=True),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "recipe_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("scheduled_for", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', "
            "'completed_with_errors', 'failed', 'canceled')",
            name="workflow_run_status_valid",
        ),
        sa.CheckConstraint(
            "trigger IN ('manual', 'scheduled', 'retry')",
            name="workflow_run_trigger_valid",
        ),
        sa.ForeignKeyConstraint(
            ["media_file_id"],
            ["media_files.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["recipe_id"],
            ["workflow_recipes.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["schedule_id"],
            ["workflow_schedules.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "schedule_id",
            "scheduled_for",
            name="uq_workflow_run_schedule_occurrence",
        ),
    )
    for column in (
        "recipe_id",
        "schedule_id",
        "project_id",
        "media_file_id",
        "status",
        "scheduled_for",
    ):
        op.create_index(
            f"ix_workflow_runs_{column}",
            "workflow_runs",
            [column],
        )

    op.create_table(
        "workflow_run_steps",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("step_order", sa.Integer(), nullable=False),
        sa.Column("step_key", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("preset", sa.String(length=64), nullable=False),
        sa.Column(
            "parameters",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("continue_on_error", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "action IN ('process_media', 'process_project')",
            name="workflow_step_action_valid",
        ),
        sa.CheckConstraint(
            "step_order >= 0",
            name="workflow_step_order_nonnegative",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'canceled')",
            name="workflow_step_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["workflow_runs.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "run_id",
            "step_key",
            name="uq_workflow_run_step_key",
        ),
        sa.UniqueConstraint(
            "run_id",
            "step_order",
            name="uq_workflow_run_step_order",
        ),
    )
    for column in ("run_id", "status", "job_id"):
        op.create_index(
            f"ix_workflow_run_steps_{column}",
            "workflow_run_steps",
            [column],
        )


def downgrade() -> None:
    for column in ("job_id", "status", "run_id"):
        op.drop_index(
            f"ix_workflow_run_steps_{column}",
            table_name="workflow_run_steps",
        )
    op.drop_table("workflow_run_steps")
    for column in reversed(
        (
            "recipe_id",
            "schedule_id",
            "project_id",
            "media_file_id",
            "status",
            "scheduled_for",
        )
    ):
        op.drop_index(
            f"ix_workflow_runs_{column}",
            table_name="workflow_runs",
        )
    op.drop_table("workflow_runs")
    for column in ("next_run_at", "is_active", "target_media_id", "recipe_id"):
        op.drop_index(
            f"ix_workflow_schedules_{column}",
            table_name="workflow_schedules",
        )
    op.drop_table("workflow_schedules")
    op.drop_index(
        "ix_workflow_recipes_is_active",
        table_name="workflow_recipes",
    )
    op.drop_index(
        "ix_workflow_recipes_project_id",
        table_name="workflow_recipes",
    )
    op.drop_table("workflow_recipes")
