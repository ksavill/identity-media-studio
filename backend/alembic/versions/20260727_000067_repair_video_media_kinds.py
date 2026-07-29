"""Repair legacy media kinds from cataloged streams.

Revision ID: 20260727_000067
Revises: 20260726_000066
Create Date: 2026-07-27
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20260727_000067"
down_revision: str | None = "20260726_000066"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Some media ingested before compound/video classification was implemented
    # retained an audio kind even though their stream catalog includes video.
    # Restrict the repair to rows whose current kind cannot expose video tools.
    op.execute(
        """
        UPDATE media_files AS media
        SET kind = CASE
                WHEN EXISTS (
                    SELECT 1
                    FROM media_streams AS audio_stream
                    WHERE audio_stream.media_file_id = media.id
                      AND audio_stream.type = 'audio'
                )
                THEN 'compound'
                ELSE 'video'
            END,
            updated_at = now()
        WHERE media.kind IN ('audio', 'unknown')
          AND EXISTS (
              SELECT 1
              FROM media_streams AS video_stream
              WHERE video_stream.media_file_id = media.id
                AND video_stream.type = 'video'
          )
        """
    )


def downgrade() -> None:
    # The previous value cannot be reconstructed without corrupting correctly
    # classified rows. A downgrade therefore leaves the repaired data intact.
    pass
