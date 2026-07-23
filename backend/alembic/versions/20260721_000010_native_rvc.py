"""Move voice profiles to the Studio-native RVC engine.

Revision ID: 20260721_000010
Revises: 20260721_000009
"""

from alembic import op

revision = "20260721_000010"
down_revision = "20260721_000009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE voice_profiles SET engine_id = 'rvc-native' "
        "WHERE engine_id = 'rvc-applio'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE voice_profiles SET engine_id = 'rvc-applio' "
        "WHERE engine_id = 'rvc-native'"
    )
