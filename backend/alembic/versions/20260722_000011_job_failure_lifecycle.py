"""Track actionable job failures, retry lineage, and structured errors.

Revision ID: 20260722_000011
Revises: 20260721_000010
"""

import sqlalchemy as sa
from alembic import op

revision = "20260722_000011"
down_revision = "20260721_000010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("error_code", sa.String(length=64), nullable=True))
    op.add_column("jobs", sa.Column("error_remediation", sa.Text(), nullable=True))
    op.add_column("jobs", sa.Column("error_is_transient", sa.Boolean(), nullable=True))
    op.add_column("jobs", sa.Column("resolved_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("jobs", sa.Column("resolution", sa.String(length=32), nullable=True))
    op.add_column("jobs", sa.Column("resolved_by_job_id", sa.Uuid(), nullable=True))
    op.add_column("jobs", sa.Column("retry_of_job_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_jobs_resolved_by_job_id_jobs",
        "jobs",
        "jobs",
        ["resolved_by_job_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_jobs_retry_of_job_id_jobs",
        "jobs",
        "jobs",
        ["retry_of_job_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_jobs_unresolved_failures",
        "jobs",
        ["finished_at"],
        unique=False,
        postgresql_where=sa.text("status = 'failed' AND resolved_at IS NULL"),
    )

    # Give existing failures useful categories without rewriting their original detail.
    op.execute(
        """
        UPDATE jobs
        SET
            error_code = CASE
                WHEN error ILIKE '%heartbeat lost%' THEN 'worker_lost'
                WHEN error ILIKE '%Hugging Face token%' THEN 'missing_credentials'
                WHEN error ILIKE '%FileNotFoundError:%' THEN 'missing_asset'
                WHEN error ILIKE '%requested chunk%outside%bounds%' THEN 'invalid_segment_bounds'
                WHEN error ILIKE '%libcudart.so.%' THEN 'engine_unavailable'
                WHEN error ILIKE '%size of tensor a%must match%' THEN 'engine_input_error'
                WHEN error ILIKE '%ApplioError:%' THEN 'legacy_runtime'
                WHEN error ILIKE '%Compiler: cl is not found%' THEN 'legacy_runtime'
                WHEN error ILIKE '%NoneType%not callable%' THEN 'legacy_runtime'
                ELSE 'internal_error'
            END,
            error_remediation = CASE
                WHEN error ILIKE '%heartbeat lost%' THEN
                    'The worker stopped responding. Retry the job after confirming the worker is healthy.'
                WHEN error ILIKE '%Hugging Face token%' THEN
                    'Configure a Hugging Face token in Settings and accept the pyannote model terms.'
                WHEN error ILIKE '%FileNotFoundError:%' THEN
                    'Restore or re-upload the missing source asset before retrying.'
                WHEN error ILIKE '%requested chunk%outside%bounds%' THEN
                    'Update to the segment-boundary clamp fix, then retry speaker matching.'
                WHEN error ILIKE '%libcudart.so.%' THEN
                    'Use the pinned CUDA-compatible worker image and retry.'
                WHEN error ILIKE '%size of tensor a%must match%' THEN
                    'Use the short-input padding fix for separation, then retry.'
                WHEN error ILIKE '%ApplioError:%' OR error ILIKE '%Compiler: cl is not found%'
                    OR error ILIKE '%NoneType%not callable%' THEN
                    'This failure came from a retired processing path. Start a new job with the current engine.'
                ELSE 'Review the technical detail and verify the job inputs and engine configuration before retrying.'
            END,
            error_is_transient = error ILIKE '%heartbeat lost%'
        WHERE status = 'failed' AND error_code IS NULL
        """
    )

    # A later success for the same operation makes an older failure historical.
    op.execute(
        """
        WITH replacements AS (
            SELECT DISTINCT ON (failed.id)
                failed.id AS failed_id,
                succeeded.id AS succeeded_id,
                succeeded.finished_at AS succeeded_at
            FROM jobs AS failed
            JOIN jobs AS succeeded
              ON succeeded.type = failed.type
             AND succeeded.status = 'succeeded'
             AND succeeded.finished_at > failed.finished_at
             AND (
                (failed.media_file_id IS NOT NULL
                    AND succeeded.media_file_id = failed.media_file_id)
                OR
                (failed.media_file_id IS NULL AND failed.project_id IS NOT NULL
                    AND succeeded.media_file_id IS NULL
                    AND succeeded.project_id = failed.project_id)
                OR
                (failed.media_file_id IS NULL AND failed.project_id IS NULL
                    AND succeeded.media_file_id IS NULL AND succeeded.project_id IS NULL
                    AND COALESCE(
                        failed.payload->>'render_id',
                        failed.payload->>'voice_profile_id',
                        failed.payload->>'global_speaker_id',
                        failed.payload->>'project_id',
                        failed.payload->>'media_file_id'
                    ) IS NOT NULL
                    AND COALESCE(
                        failed.payload->>'render_id',
                        failed.payload->>'voice_profile_id',
                        failed.payload->>'global_speaker_id',
                        failed.payload->>'project_id',
                        failed.payload->>'media_file_id'
                    ) = COALESCE(
                        succeeded.payload->>'render_id',
                        succeeded.payload->>'voice_profile_id',
                        succeeded.payload->>'global_speaker_id',
                        succeeded.payload->>'project_id',
                        succeeded.payload->>'media_file_id'
                    ))
             )
            WHERE failed.status = 'failed' AND failed.resolved_at IS NULL
            ORDER BY failed.id, succeeded.finished_at DESC
        )
        UPDATE jobs AS failed
        SET resolved_at = replacements.succeeded_at,
            resolution = 'superseded',
            resolved_by_job_id = replacements.succeeded_id
        FROM replacements
        WHERE failed.id = replacements.failed_id
        """
    )

    op.alter_column("jobs", "max_attempts", server_default=sa.text("2"))
    op.execute("UPDATE jobs SET max_attempts = 2 WHERE status IN ('queued', 'running')")


def downgrade() -> None:
    op.alter_column("jobs", "max_attempts", server_default=None)
    op.drop_index("ix_jobs_unresolved_failures", table_name="jobs")
    op.drop_constraint("fk_jobs_retry_of_job_id_jobs", "jobs", type_="foreignkey")
    op.drop_constraint("fk_jobs_resolved_by_job_id_jobs", "jobs", type_="foreignkey")
    for column in (
        "retry_of_job_id",
        "resolved_by_job_id",
        "resolution",
        "resolved_at",
        "error_is_transient",
        "error_remediation",
        "error_code",
    ):
        op.drop_column("jobs", column)
