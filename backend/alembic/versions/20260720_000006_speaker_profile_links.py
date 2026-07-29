"""Link voice profiles to their source global speaker.

Revision ID: 20260720_000006
Revises: 20260720_000005
"""

import sqlalchemy as sa
from alembic import op

revision = "20260720_000006"
down_revision = "20260720_000005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "voice_profiles",
        sa.Column("global_speaker_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_voice_profiles_global_speaker",
        "voice_profiles",
        "global_speakers",
        ["global_speaker_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_voice_profiles_global_speaker_id", "voice_profiles", ["global_speaker_id"]
    )
    # Backfill from the enrollment trail: promote-to-profile stamped the source
    # global speaker into the reference asset's meta.
    op.execute(
        """
        UPDATE voice_profiles vp
        SET global_speaker_id = src.gsid
        FROM (
            SELECT a.id AS asset_id, (a.meta->>'global_speaker_id')::uuid AS gsid
            FROM assets a
            JOIN global_speakers g ON g.id = (a.meta->>'global_speaker_id')::uuid
            WHERE a.kind = 'voice_reference' AND a.meta ? 'global_speaker_id'
        ) src
        WHERE vp.global_speaker_id IS NULL
          AND vp.reference_asset_ids ? src.asset_id::text
        """
    )


def downgrade() -> None:
    op.drop_index("ix_voice_profiles_global_speaker_id", table_name="voice_profiles")
    op.drop_constraint(
        "fk_voice_profiles_global_speaker", "voice_profiles", type_="foreignkey"
    )
    op.drop_column("voice_profiles", "global_speaker_id")
