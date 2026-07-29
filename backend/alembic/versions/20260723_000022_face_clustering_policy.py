"""Add the calibrated unknown-face clustering threshold.

Revision ID: 20260723_000022
Revises: 20260723_000021
"""

import sqlalchemy as sa
from alembic import op

revision = "20260723_000022"
down_revision = "20260723_000021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "face_naming_policies",
        sa.Column(
            "clustering_distance",
            sa.Float(),
            server_default=sa.text("0.35"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "face_naming_clustering_distance_valid",
        "face_naming_policies",
        "clustering_distance >= 0 AND clustering_distance <= 2",
    )


def downgrade() -> None:
    op.drop_constraint(
        "face_naming_clustering_distance_valid",
        "face_naming_policies",
        type_="check",
    )
    op.drop_column("face_naming_policies", "clustering_distance")
