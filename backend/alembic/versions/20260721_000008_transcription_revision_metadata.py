"""Track diarization and transcription capabilities on revisions.

Revision ID: 20260721_000008
Revises: 20260720_000007
"""

import sqlalchemy as sa
from alembic import op

revision = "20260721_000008"
down_revision = "20260720_000007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "segment_revisions",
        sa.Column("has_diarization", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "segment_revisions",
        sa.Column("has_transcription", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "segment_revisions",
        sa.Column("transcription_mode", sa.String(length=32), nullable=True),
    )

    # Text availability is recoverable exactly from each immutable revision.
    op.execute(
        """
        UPDATE segment_revisions r
        SET has_transcription = EXISTS (
            SELECT 1 FROM segments s
            WHERE s.revision_id = r.id
              AND NULLIF(BTRIM(s.text), '') IS NOT NULL
        )
        """
    )
    # Older revisions have no explicit parent pointer. A diarization revision and
    # its later edits/transcriptions form a monotonic lineage within a media file.
    op.execute(
        """
        UPDATE segment_revisions r
        SET has_diarization = EXISTS (
            SELECT 1 FROM segment_revisions seed
            WHERE seed.media_file_id = r.media_file_id
              AND seed.rev <= r.rev
              AND (
                seed.note ILIKE 'auto diarization%'
                OR seed.note ILIKE 'diarize+transcribe%'
                OR seed.note ILIKE 'imported from%'
              )
        )
        """
    )
    op.execute(
        """
        UPDATE segment_revisions
        SET transcription_mode = CASE
            WHEN has_transcription AND has_diarization THEN 'speaker_aligned'
            WHEN has_transcription THEN 'single_blob'
            ELSE NULL
        END
        """
    )


def downgrade() -> None:
    op.drop_column("segment_revisions", "transcription_mode")
    op.drop_column("segment_revisions", "has_transcription")
    op.drop_column("segment_revisions", "has_diarization")
