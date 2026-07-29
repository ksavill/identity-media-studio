"""Add reusable rights policies, approvals, decisions, and policy provenance.

Revision ID: 20260723_000016
Revises: 20260723_000015
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260723_000016"
down_revision = "20260723_000015"
branch_labels = None
depends_on = None


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, length=32)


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


def upgrade() -> None:
    op.create_table(
        "rights_policies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "status",
            _enum("rightspolicystatus", "active", "revoked", "archived"),
            nullable=False,
            server_default="active",
        ),
        sa.Column(
            "effect",
            _enum("rightspolicyeffect", "allow", "deny", "approval_required"),
            nullable=False,
            server_default="allow",
        ),
        sa.Column("identity_id", sa.Uuid(), nullable=True),
        sa.Column("source_identity_id", sa.Uuid(), nullable=True),
        sa.Column("target_identity_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("voice_profile_id", sa.Uuid(), nullable=True),
        sa.Column("evidence_asset_id", sa.Uuid(), nullable=True),
        sa.Column(
            "actions",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "modalities",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "constraints",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "authority_type",
            _enum(
                "rightsauthoritytype",
                "self",
                "written_consent",
                "owned_content",
                "representative",
                "guardian",
                "licensed",
            ),
            nullable=False,
        ),
        sa.Column("authority_reference", sa.Text(), nullable=False),
        sa.Column("rights_holder", sa.String(length=300), nullable=False),
        sa.Column(
            "approving_parties",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("effective_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("renewal_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("retention_until", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "biometric_templates_allowed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("legal_hold", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("takedown_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deletion_requested_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("revoked_by", sa.String(length=200), nullable=True),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("revocation_reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("supersedes_id", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "(status = 'revoked' AND revoked_by IS NOT NULL AND revoked_at IS NOT NULL) "
            "OR status <> 'revoked'",
            name=op.f("ck_rights_policies_rights_policy_revocation_valid"),
        ),
        sa.CheckConstraint(
            "expires_at IS NULL OR effective_at IS NULL OR expires_at > effective_at",
            name=op.f("ck_rights_policies_rights_policy_dates_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_rights_policies_asset_id_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_asset_id"],
            ["assets.id"],
            name=op.f("fk_rights_policies_evidence_asset_id_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["identities.id"],
            name=op.f("fk_rights_policies_identity_id_identities"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_rights_policies_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_identity_id"],
            ["identities.id"],
            name=op.f("fk_rights_policies_source_identity_id_identities"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["rights_policies.id"],
            name=op.f("fk_rights_policies_supersedes_id_rights_policies"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["target_identity_id"],
            ["identities.id"],
            name=op.f("fk_rights_policies_target_identity_id_identities"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["voice_profile_id"],
            ["voice_profiles.id"],
            name=op.f("fk_rights_policies_voice_profile_id_voice_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rights_policies")),
    )
    for column in (
        "asset_id",
        "effect",
        "evidence_asset_id",
        "expires_at",
        "identity_id",
        "legal_hold",
        "project_id",
        "source_identity_id",
        "status",
        "supersedes_id",
        "target_identity_id",
        "voice_profile_id",
    ):
        op.create_index(
            op.f(f"ix_rights_policies_{column}"), "rights_policies", [column]
        )

    op.create_table(
        "rights_policy_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "action",
            _enum(
                "rightsaction",
                "analyze",
                "identify",
                "train",
                "convert",
                "generate",
                "replace",
                "publish",
                "share",
                "export",
            ),
            nullable=False,
        ),
        sa.Column(
            "decision",
            _enum("policydecisionvalue", "allow", "deny", "approval_required"),
            nullable=False,
        ),
        sa.Column("actor", sa.String(length=200), nullable=False),
        sa.Column("identity_id", sa.Uuid(), nullable=True),
        sa.Column("source_identity_id", sa.Uuid(), nullable=True),
        sa.Column("target_identity_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("voice_profile_id", sa.Uuid(), nullable=True),
        sa.Column(
            "policy_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("context_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "context",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "evaluated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_rights_policy_decisions_asset_id_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["identities.id"],
            name=op.f("fk_rights_policy_decisions_identity_id_identities"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_rights_policy_decisions_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_identity_id"],
            ["identities.id"],
            name=op.f("fk_rights_policy_decisions_source_identity_id_identities"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["target_identity_id"],
            ["identities.id"],
            name=op.f("fk_rights_policy_decisions_target_identity_id_identities"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["voice_profile_id"],
            ["voice_profiles.id"],
            name=op.f("fk_rights_policy_decisions_voice_profile_id_voice_profiles"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rights_policy_decisions")),
    )
    for column in (
        "action",
        "actor",
        "asset_id",
        "context_hash",
        "decision",
        "evaluated_at",
        "identity_id",
        "project_id",
        "source_identity_id",
        "target_identity_id",
        "voice_profile_id",
    ):
        op.create_index(
            op.f(f"ix_rights_policy_decisions_{column}"),
            "rights_policy_decisions",
            [column],
        )

    op.create_table(
        "approval_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "type",
            _enum(
                "approvaltype",
                "identity_match",
                "automatic_face_naming",
                "training",
                "voice_use",
                "face_replacement",
                "publication",
                "external_sharing",
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            _enum(
                "approvalstatus",
                "pending",
                "approved",
                "rejected",
                "canceled",
                "superseded",
            ),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("subject_type", sa.String(length=64), nullable=False),
        sa.Column("subject_id", sa.String(length=64), nullable=False),
        sa.Column(
            "operation",
            _enum(
                "approvalrightsaction",
                "analyze",
                "identify",
                "train",
                "convert",
                "generate",
                "replace",
                "publish",
                "share",
                "export",
            ),
            nullable=False,
        ),
        sa.Column("requester", sa.String(length=200), nullable=False),
        sa.Column(
            "risk",
            _enum("approvalrisk", "low", "medium", "high", "critical"),
            nullable=False,
            server_default="medium",
        ),
        sa.Column(
            "evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "context",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("policy_decision_id", sa.Uuid(), nullable=True),
        sa.Column("assigned_to", sa.String(length=200), nullable=True),
        sa.Column(
            "required_approvals", sa.Integer(), nullable=False, server_default="1"
        ),
        sa.Column("due_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("decided_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("supersedes_id", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "required_approvals > 0",
            name=op.f(
                "ck_approval_requests_approval_required_reviewers_positive"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["policy_decision_id"],
            ["rights_policy_decisions.id"],
            name=op.f(
                "fk_approval_requests_policy_decision_id_rights_policy_decisions"
            ),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["approval_requests.id"],
            name=op.f("fk_approval_requests_supersedes_id_approval_requests"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_requests")),
    )
    for column in (
        "assigned_to",
        "due_at",
        "input_hash",
        "operation",
        "policy_decision_id",
        "requester",
        "risk",
        "status",
        "subject_id",
        "subject_type",
        "supersedes_id",
        "type",
    ):
        op.create_index(
            op.f(f"ix_approval_requests_{column}"), "approval_requests", [column]
        )

    op.create_table(
        "approval_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column(
            "decision",
            _enum("approvaldecisionvalue", "approved", "rejected"),
            nullable=False,
        ),
        sa.Column("reviewer", sa.String(length=200), nullable=False),
        sa.Column("comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("supersedes_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["approval_requests.id"],
            name=op.f("fk_approval_decisions_request_id_approval_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["approval_decisions.id"],
            name=op.f("fk_approval_decisions_supersedes_id_approval_decisions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_decisions")),
    )
    for column in ("created_at", "decision", "request_id", "reviewer", "supersedes_id"):
        op.create_index(
            op.f(f"ix_approval_decisions_{column}"), "approval_decisions", [column]
        )

    op.create_table(
        "approval_comments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("author", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["approval_requests.id"],
            name=op.f("fk_approval_comments_request_id_approval_requests"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_comments")),
    )
    for column in ("author", "created_at", "request_id"):
        op.create_index(
            op.f(f"ix_approval_comments_{column}"), "approval_comments", [column]
        )

    for table in ("jobs", "clone_renders", "voice_lab_renders"):
        op.add_column(
            table, sa.Column("policy_decision_id", sa.Uuid(), nullable=True)
        )
        op.create_foreign_key(
            op.f(f"fk_{table}_policy_decision_id_rights_policy_decisions"),
            table,
            "rights_policy_decisions",
            ["policy_decision_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index(
            op.f(f"ix_{table}_policy_decision_id"),
            table,
            ["policy_decision_id"],
        )
    op.add_column(
        "jobs",
        sa.Column(
            "policy_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    for table in ("clone_renders", "voice_lab_renders"):
        op.add_column(
            table,
            sa.Column(
                "provenance",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
        )

    op.execute(
        """
        INSERT INTO rights_policies (
            id, name, description, status, effect, identity_id, voice_profile_id,
            actions, modalities, constraints, authority_type, authority_reference,
            rights_holder, approving_parties, effective_at,
            biometric_templates_allowed, created_by, created_at, updated_at
        )
        SELECT
            md5('voice-consent:' || vp.id::text)::uuid,
            'Migrated voice consent: ' || vp.name,
            'Created from legacy VoiceProfile consent fields by revision 20260723_000016.',
            'active',
            'allow',
            vp.identity_id,
            vp.id,
            '["analyze","identify","train","convert","generate","export"]'::jsonb,
            '["audio_speaker","voice_reference"]'::jsonb,
            '{}'::jsonb,
            vp.consent_type,
            vp.consent_reference,
            vp.consent_attested_by,
            jsonb_build_array(vp.consent_attested_by),
            vp.consent_attested_at,
            true,
            'migration:20260723_000016',
            now(),
            now()
        FROM voice_profiles vp
        WHERE NOT EXISTS (
            SELECT 1 FROM rights_policies rp WHERE rp.voice_profile_id = vp.id
        )
        """
    )


def downgrade() -> None:
    for table in ("clone_renders", "voice_lab_renders"):
        op.drop_column(table, "provenance")
    op.drop_column("jobs", "policy_snapshot")
    for table in ("jobs", "clone_renders", "voice_lab_renders"):
        op.drop_index(op.f(f"ix_{table}_policy_decision_id"), table_name=table)
        op.drop_constraint(
            op.f(f"fk_{table}_policy_decision_id_rights_policy_decisions"),
            table,
            type_="foreignkey",
        )
        op.drop_column(table, "policy_decision_id")
    op.drop_table("approval_comments")
    op.drop_table("approval_decisions")
    op.drop_table("approval_requests")
    op.drop_table("rights_policy_decisions")
    op.drop_table("rights_policies")
