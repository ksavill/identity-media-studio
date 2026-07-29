"""Add opt-in photo face naming and approval-linked suggestions.

Revision ID: 20260723_000021
Revises: 20260723_000020
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260723_000021"
down_revision = "20260723_000020"
branch_labels = None
depends_on = None


def _json(name: str, default: str) -> sa.Column:
    return sa.Column(
        name,
        postgresql.JSONB(astext_type=sa.Text()),
        server_default=sa.text(default),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "face_naming_policies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "minimum_confidence",
            sa.Float(),
            server_default=sa.text("0.85"),
            nullable=False,
        ),
        sa.Column(
            "required_approvals",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column("assigned_to", sa.String(length=200), nullable=True),
        sa.Column(
            "allow_auto_approval",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        _json("allowed_collection_ids", "'[]'::jsonb"),
        sa.Column("created_by", sa.String(length=200), nullable=False),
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
            "minimum_confidence >= 0 AND minimum_confidence <= 1",
            name="face_naming_confidence_valid",
        ),
        sa.CheckConstraint(
            "required_approvals > 0",
            name="face_naming_required_approvals_positive",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_face_naming_policies_project_id",
        "face_naming_policies",
        ["project_id"],
        unique=True,
    )
    op.create_index(
        "ix_face_naming_policies_enabled",
        "face_naming_policies",
        ["enabled"],
        unique=False,
    )
    op.create_index(
        "ix_face_naming_policies_assigned_to",
        "face_naming_policies",
        ["assigned_to"],
        unique=False,
    )

    op.create_table(
        "face_name_suggestions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "observation_id",
            sa.Uuid(),
            sa.ForeignKey("identity_observations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "candidate_identity_id",
            sa.Uuid(),
            sa.ForeignKey("identities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("distance", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("model_id", sa.String(length=100), nullable=False),
        sa.Column("model_version", sa.String(length=50), nullable=True),
        sa.Column(
            "route_decision_id",
            sa.Uuid(),
            sa.ForeignKey("route_decisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "approval_request_id",
            sa.Uuid(),
            sa.ForeignKey("approval_requests.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "rights_policy_decision_id",
            sa.Uuid(),
            sa.ForeignKey("rights_policy_decisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        _json("evidence", "'{}'::jsonb"),
        sa.Column("reviewed_by", sa.String(length=200), nullable=True),
        sa.Column("reviewed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "rollback_reason",
            sa.Text(),
            server_default="",
            nullable=False,
        ),
        sa.Column("rolled_back_at", sa.TIMESTAMP(timezone=True), nullable=True),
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
            "confidence >= 0 AND confidence <= 1",
            name="face_name_suggestion_confidence_valid",
        ),
        sa.CheckConstraint(
            "threshold >= 0 AND threshold <= 1",
            name="face_name_suggestion_threshold_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "observation_id",
            "candidate_identity_id",
            "model_id",
            "model_version",
            name="uq_face_name_suggestion_candidate_model",
        ),
    )
    for column in (
        "observation_id",
        "candidate_identity_id",
        "status",
        "route_decision_id",
        "approval_request_id",
        "rights_policy_decision_id",
    ):
        op.create_index(
            op.f(f"ix_face_name_suggestions_{column}"),
            "face_name_suggestions",
            [column],
            unique=column == "approval_request_id",
        )


def downgrade() -> None:
    op.drop_table("face_name_suggestions")
    op.drop_table("face_naming_policies")
