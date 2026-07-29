"""Scope diarization speakers to media files and repair existing identity links.

Revision ID: 20260722_000012
Revises: 20260722_000011
"""

import sqlalchemy as sa
from alembic import op

revision = "20260722_000012"
down_revision = "20260722_000011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("speakers", sa.Column("media_file_id", sa.Uuid(), nullable=True))
    op.create_index("ix_speakers_media_file_id", "speakers", ["media_file_id"], unique=False)
    op.create_foreign_key(
        "fk_speakers_media_file_id_media_files",
        "speakers",
        "media_files",
        ["media_file_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint("uq_speaker_project_label", "speakers", type_="unique")

    # A SQL data migration works in both online upgrades and `alembic --sql`
    # artifacts. Python result-set iteration cannot run in Alembic offline mode.
    op.execute(
        """
        DO $migration$
        DECLARE
            speaker_row RECORD;
            media_row RECORD;
            selected_global_id uuid;
            scoped_speaker_id uuid;
            first_media boolean;
        BEGIN
            FOR speaker_row IN
                SELECT id, project_id, label, color, notes, global_speaker_id,
                       created_at, updated_at
                FROM speakers
                ORDER BY created_at, id
            LOOP
                first_media := TRUE;
                FOR media_row IN
                    SELECT media_file_id
                    FROM (
                        SELECT sr.media_file_id
                        FROM segments AS seg
                        JOIN segment_revisions AS sr ON sr.id = seg.revision_id
                        WHERE seg.speaker_id = speaker_row.id
                        UNION
                        SELECT se.media_file_id
                        FROM speaker_embeddings AS se
                        WHERE se.speaker_id = speaker_row.id
                        UNION
                        SELECT cr.media_file_id
                        FROM clone_renders AS cr
                        WHERE cr.target_speaker_id = speaker_row.id
                    ) AS appearances
                    WHERE media_file_id IS NOT NULL
                    ORDER BY media_file_id::text
                LOOP
                    SELECT se.global_speaker_id
                    INTO selected_global_id
                    FROM speaker_embeddings AS se
                    WHERE se.speaker_id = speaker_row.id
                      AND se.media_file_id = media_row.media_file_id
                      AND se.global_speaker_id IS NOT NULL
                    ORDER BY se.stale ASC, se.created_at DESC, se.id
                    LIMIT 1;
                    selected_global_id := COALESCE(
                        selected_global_id,
                        speaker_row.global_speaker_id
                    );

                    IF first_media THEN
                        UPDATE speakers
                        SET media_file_id = media_row.media_file_id,
                            global_speaker_id = selected_global_id
                        WHERE id = speaker_row.id;
                        first_media := FALSE;
                        CONTINUE;
                    END IF;

                    scoped_speaker_id := gen_random_uuid();
                    INSERT INTO speakers (
                        id, project_id, media_file_id, label, color, notes,
                        global_speaker_id, created_at, updated_at
                    ) VALUES (
                        scoped_speaker_id, speaker_row.project_id,
                        media_row.media_file_id, speaker_row.label, speaker_row.color,
                        speaker_row.notes, selected_global_id, speaker_row.created_at,
                        speaker_row.updated_at
                    );
                    UPDATE segments AS seg
                    SET speaker_id = scoped_speaker_id
                    WHERE seg.speaker_id = speaker_row.id
                      AND EXISTS (
                          SELECT 1
                          FROM segment_revisions AS sr
                          WHERE sr.id = seg.revision_id
                            AND sr.media_file_id = media_row.media_file_id
                      );
                    UPDATE speaker_embeddings
                    SET speaker_id = scoped_speaker_id
                    WHERE speaker_id = speaker_row.id
                      AND media_file_id = media_row.media_file_id;
                    UPDATE clone_renders
                    SET target_speaker_id = scoped_speaker_id
                    WHERE target_speaker_id = speaker_row.id
                      AND media_file_id = media_row.media_file_id;
                END LOOP;
            END LOOP;
        END
        $migration$;
        """
    )

    op.create_unique_constraint(
        "uq_speaker_media_label", "speakers", ["media_file_id", "label"]
    )
    op.create_index(
        "uq_speaker_project_manual_label",
        "speakers",
        ["project_id", "label"],
        unique=True,
        postgresql_where=sa.text("media_file_id IS NULL"),
    )

    # Remove only genuinely empty, untouched auto-generated identities. Rows
    # with evidence, manual curation, or a voice profile are intentionally kept.
    op.execute(
        """
        DELETE FROM global_speakers AS g
        WHERE g.name ~ '^speaker_[0-9]+$'
          AND COALESCE(g.notes, '') = ''
          AND NOT EXISTS (SELECT 1 FROM speakers s WHERE s.global_speaker_id = g.id)
          AND NOT EXISTS (
              SELECT 1 FROM speaker_embeddings se WHERE se.global_speaker_id = g.id
          )
          AND NOT EXISTS (SELECT 1 FROM voice_profiles vp WHERE vp.global_speaker_id = g.id);
        """
    )


def downgrade() -> None:
    op.drop_index("uq_speaker_project_manual_label", table_name="speakers")
    op.drop_constraint("uq_speaker_media_label", "speakers", type_="unique")

    op.execute(
        """
        DO $migration$
        DECLARE
            speaker_group RECORD;
            keep_id uuid;
            remove_id uuid;
            first_speaker boolean;
        BEGIN
            FOR speaker_group IN
                SELECT project_id, label, array_agg(id ORDER BY created_at, id) AS speaker_ids
                FROM speakers
                GROUP BY project_id, label
            LOOP
                first_speaker := TRUE;
                FOREACH remove_id IN ARRAY speaker_group.speaker_ids
                LOOP
                    IF first_speaker THEN
                        keep_id := remove_id;
                        first_speaker := FALSE;
                        CONTINUE;
                    END IF;
                    UPDATE segments SET speaker_id = keep_id WHERE speaker_id = remove_id;
                    UPDATE speaker_embeddings
                    SET speaker_id = keep_id
                    WHERE speaker_id = remove_id;
                    UPDATE clone_renders
                    SET target_speaker_id = keep_id
                    WHERE target_speaker_id = remove_id;
                    DELETE FROM speakers WHERE id = remove_id;
                END LOOP;
                UPDATE speakers SET media_file_id = NULL WHERE id = keep_id;
            END LOOP;
        END
        $migration$;
        """
    )

    op.create_unique_constraint(
        "uq_speaker_project_label", "speakers", ["project_id", "label"]
    )
    op.drop_constraint(
        "fk_speakers_media_file_id_media_files", "speakers", type_="foreignkey"
    )
    op.drop_index("ix_speakers_media_file_id", table_name="speakers")
    op.drop_column("speakers", "media_file_id")
