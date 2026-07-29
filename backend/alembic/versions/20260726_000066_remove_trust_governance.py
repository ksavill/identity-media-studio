"""Remove rights, consent, governance, and approval persistence.

Revision ID: 20260726_000066
Revises: 20260725_000065
Create Date: 2026-07-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20260726_000066"
down_revision: str | None = "20260725_000065"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _drop_column(table: str, column: str) -> None:
    op.execute(f'ALTER TABLE "{table}" DROP COLUMN IF EXISTS "{column}" CASCADE')


def upgrade() -> None:
    # Preserve ordinary product state while replacing approval-oriented vocabulary.
    # The original constraint was created through SQLAlchemy's naming convention;
    # an earlier local draft of this migration used the unprefixed name. Drop both
    # so upgrades are safe in either state, and do so before translating rows.
    op.execute(
        "ALTER TABLE face_replacement_requests DROP CONSTRAINT IF EXISTS "
        "ck_face_replacement_requests_face_replacement_status_valid"
    )
    op.execute(
        "ALTER TABLE face_replacement_requests "
        "DROP CONSTRAINT IF EXISTS face_replacement_status_valid"
    )

    op.execute(
        "UPDATE model_providers SET lifecycle = 'active' WHERE lifecycle = 'approved'"
    )
    op.execute(
        "UPDATE routing_policies SET mode = 'preferred' "
        "WHERE mode = 'approval_required'"
    )
    op.execute("UPDATE review_threads SET state = 'reviewed' WHERE state = 'approved'")
    op.execute(
        "UPDATE face_name_suggestions SET status = 'applied' WHERE status = 'approved'"
    )
    op.execute(
        "UPDATE face_name_suggestions SET status = 'dismissed' WHERE status = 'rejected'"
    )
    op.execute(
        "UPDATE face_replacement_requests SET status = 'ready' "
        "WHERE status IN ('awaiting_approval', 'approved')"
    )
    op.execute(
        "UPDATE face_replacement_requests SET status = 'canceled' "
        "WHERE status = 'rejected'"
    )

    op.execute(
        "ALTER TABLE face_replacement_requests ADD CONSTRAINT "
        "ck_face_replacement_requests_face_replacement_status_valid CHECK "
        "(status IN ('ready', 'queued', 'running', 'succeeded', 'failed', 'canceled'))"
    )

    # Keep identity-reference history, using neutral confirmation terminology.
    op.execute(
        "ALTER TABLE identity_references "
        "RENAME COLUMN approved_by TO confirmed_by"
    )
    op.execute(
        "ALTER TABLE identity_references "
        "RENAME COLUMN approved_at TO confirmed_at"
    )

    for table, columns in {
        "jobs": ("policy_decision_id", "policy_snapshot"),
        "clone_renders": ("policy_decision_id",),
        "voice_lab_renders": ("policy_decision_id",),
        "voice_model_evaluations": ("policy_decision_ids",),
        "dubbing_renders": ("approval_request_id", "policy_decision_ids"),
        "face_replacement_requests": (
            "approval_request_id",
            "owner_approval_request_id",
            "policy_snapshots",
        ),
        "face_name_suggestions": (
            "approval_request_id",
            "rights_policy_decision_id",
        ),
        "face_naming_policies": (
            "required_approvals",
            "assigned_to",
            "allow_auto_approval",
            "allowed_collection_ids",
        ),
        "voice_profiles": (
            "consent_type",
            "consent_reference",
            "consent_attested_by",
            "consent_attested_at",
            "usage_policy",
        ),
        "capture_sessions": (
            "notice_attested",
            "notice_attested_by",
            "notice_attested_at",
        ),
        "assets": ("protected",),
    }.items():
        for column in columns:
            _drop_column(table, column)

    op.execute("DROP TABLE IF EXISTS voice_profile_usages CASCADE")
    op.execute("DROP TABLE IF EXISTS approval_comments CASCADE")
    op.execute("DROP TABLE IF EXISTS approval_decisions CASCADE")
    op.execute("DROP TABLE IF EXISTS approval_requests CASCADE")
    op.execute("DROP TABLE IF EXISTS rights_policy_decisions CASCADE")
    op.execute("DROP TABLE IF EXISTS rights_policies CASCADE")

    op.execute(
        "ALTER TABLE search_result_feedback "
        "DROP CONSTRAINT IF EXISTS search_feedback_kind_valid"
    )
    op.execute(
        "ALTER TABLE search_result_feedback ADD CONSTRAINT search_feedback_kind_valid CHECK "
        "(result_kind IN ('project', 'media', 'transcript', 'identity', "
        "'appearance', 'metadata', 'caption', 'provenance'))"
    )

    # These names are used only when an older deployment created native enum types.
    for enum_name in (
        "rightspolicystatus",
        "rightspolicyeffect",
        "rightsaction",
        "rightsauthoritytype",
        "policydecisionvalue",
        "approvaltype",
        "approvalstatus",
        "approvaldecisionvalue",
        "approvalrisk",
        "consenttype",
    ):
        op.execute(f'DROP TYPE IF EXISTS "{enum_name}" CASCADE')


def downgrade() -> None:
    raise RuntimeError(
        "Trust/governance removal is intentionally irreversible because the deleted "
        "approval and consent records cannot be reconstructed."
    )
