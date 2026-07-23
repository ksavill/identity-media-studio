"""Scope diarization speakers to media files and repair existing identity links.

Revision ID: 20260722_000012
Revises: 20260722_000011
"""

import uuid

import sqlalchemy as sa
from alembic import op

revision = "20260722_000012"
down_revision = "20260722_000011"
branch_labels = None
depends_on = None


def _speaker_media(connection, speaker_id: uuid.UUID) -> list[uuid.UUID]:
    rows = connection.execute(
        sa.text(
            """
            SELECT media_file_id
            FROM (
                SELECT sr.media_file_id
                FROM segments AS seg
                JOIN segment_revisions AS sr ON sr.id = seg.revision_id
                WHERE seg.speaker_id = CAST(:speaker_id AS uuid)
                UNION
                SELECT se.media_file_id
                FROM speaker_embeddings AS se
                WHERE se.speaker_id = CAST(:speaker_id AS uuid)
                UNION
                SELECT cr.media_file_id
                FROM clone_renders AS cr
                WHERE cr.target_speaker_id = CAST(:speaker_id AS uuid)
            ) AS appearances
            WHERE media_file_id IS NOT NULL
            ORDER BY media_file_id::text
            """
        ),
        {"speaker_id": str(speaker_id)},
    ).scalars()
    return list(rows)


def _media_global_id(
    connection,
    speaker_id: uuid.UUID,
    media_file_id: uuid.UUID,
    fallback: uuid.UUID | None,
) -> uuid.UUID | None:
    row = connection.execute(
        sa.text(
            """
            SELECT global_speaker_id
            FROM speaker_embeddings
            WHERE speaker_id = CAST(:speaker_id AS uuid)
              AND media_file_id = CAST(:media_file_id AS uuid)
              AND global_speaker_id IS NOT NULL
            ORDER BY stale ASC, created_at DESC, id
            LIMIT 1
            """
        ),
        {
            "speaker_id": str(speaker_id),
            "media_file_id": str(media_file_id),
        },
    ).scalar_one_or_none()
    return row if row is not None else fallback


def _move_media_references(
    connection,
    old_speaker_id: uuid.UUID,
    new_speaker_id: uuid.UUID,
    media_file_id: uuid.UUID,
) -> None:
    params = {
        "old_speaker_id": str(old_speaker_id),
        "new_speaker_id": str(new_speaker_id),
        "media_file_id": str(media_file_id),
    }
    connection.execute(
        sa.text(
            """
            UPDATE segments AS seg
            SET speaker_id = CAST(:new_speaker_id AS uuid)
            WHERE seg.speaker_id = CAST(:old_speaker_id AS uuid)
              AND EXISTS (
                  SELECT 1
                  FROM segment_revisions AS sr
                  WHERE sr.id = seg.revision_id
                    AND sr.media_file_id = CAST(:media_file_id AS uuid)
              )
            """
        ),
        params,
    )
    connection.execute(
        sa.text(
            """
            UPDATE speaker_embeddings
            SET speaker_id = CAST(:new_speaker_id AS uuid)
            WHERE speaker_id = CAST(:old_speaker_id AS uuid)
              AND media_file_id = CAST(:media_file_id AS uuid)
            """
        ),
        params,
    )
    connection.execute(
        sa.text(
            """
            UPDATE clone_renders
            SET target_speaker_id = CAST(:new_speaker_id AS uuid)
            WHERE target_speaker_id = CAST(:old_speaker_id AS uuid)
              AND media_file_id = CAST(:media_file_id AS uuid)
            """
        ),
        params,
    )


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

    connection = op.get_bind()
    speakers = connection.execute(
        sa.text(
            """
            SELECT id, project_id, label, color, notes, global_speaker_id,
                   created_at, updated_at
            FROM speakers
            ORDER BY created_at, id
            """
        )
    ).mappings().all()

    for speaker in speakers:
        old_id = speaker["id"]
        media_ids = _speaker_media(connection, old_id)
        assignments = [
            (media_id, _media_global_id(connection, old_id, media_id, speaker["global_speaker_id"]))
            for media_id in media_ids
        ]
        for index, (media_id, global_id) in enumerate(assignments):
            if index == 0:
                connection.execute(
                    sa.text(
                        """
                        UPDATE speakers
                        SET media_file_id = CAST(:media_file_id AS uuid),
                            global_speaker_id = CAST(:global_speaker_id AS uuid)
                        WHERE id = CAST(:speaker_id AS uuid)
                        """
                    ),
                    {
                        "speaker_id": str(old_id),
                        "media_file_id": str(media_id),
                        "global_speaker_id": str(global_id) if global_id is not None else None,
                    },
                )
                continue

            new_id = uuid.uuid4()
            connection.execute(
                sa.text(
                    """
                    INSERT INTO speakers (
                        id, project_id, media_file_id, label, color, notes,
                        global_speaker_id, created_at, updated_at
                    ) VALUES (
                        CAST(:id AS uuid), CAST(:project_id AS uuid),
                        CAST(:media_file_id AS uuid), :label, :color, :notes,
                        CAST(:global_speaker_id AS uuid), :created_at, :updated_at
                    )
                    """
                ),
                {
                    "id": str(new_id),
                    "project_id": str(speaker["project_id"]),
                    "media_file_id": str(media_id),
                    "label": speaker["label"],
                    "color": speaker["color"],
                    "notes": speaker["notes"],
                    "global_speaker_id": str(global_id) if global_id is not None else None,
                    "created_at": speaker["created_at"],
                    "updated_at": speaker["updated_at"],
                },
            )
            _move_media_references(connection, old_id, new_id, media_id)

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
    connection.execute(
        sa.text(
            """
            DELETE FROM global_speakers AS g
            WHERE g.name ~ '^speaker_[0-9]+$'
              AND COALESCE(g.notes, '') = ''
              AND NOT EXISTS (SELECT 1 FROM speakers s WHERE s.global_speaker_id = g.id)
              AND NOT EXISTS (
                  SELECT 1 FROM speaker_embeddings se WHERE se.global_speaker_id = g.id
              )
              AND NOT EXISTS (SELECT 1 FROM voice_profiles vp WHERE vp.global_speaker_id = g.id)
            """
        )
    )


def downgrade() -> None:
    connection = op.get_bind()
    groups = connection.execute(
        sa.text(
            """
            SELECT project_id, label, array_agg(id ORDER BY created_at, id) AS speaker_ids
            FROM speakers
            GROUP BY project_id, label
            """
        )
    ).mappings().all()

    op.drop_index("uq_speaker_project_manual_label", table_name="speakers")
    op.drop_constraint("uq_speaker_media_label", "speakers", type_="unique")

    for group in groups:
        ids = list(group["speaker_ids"])
        keep_id = ids[0]
        for remove_id in ids[1:]:
            connection.execute(
                sa.text(
                    "UPDATE segments SET speaker_id = CAST(:keep_id AS uuid) "
                    "WHERE speaker_id = CAST(:remove_id AS uuid)"
                ),
                {"keep_id": str(keep_id), "remove_id": str(remove_id)},
            )
            connection.execute(
                sa.text(
                    "UPDATE speaker_embeddings SET speaker_id = CAST(:keep_id AS uuid) "
                    "WHERE speaker_id = CAST(:remove_id AS uuid)"
                ),
                {"keep_id": str(keep_id), "remove_id": str(remove_id)},
            )
            connection.execute(
                sa.text(
                    "UPDATE clone_renders SET target_speaker_id = CAST(:keep_id AS uuid) "
                    "WHERE target_speaker_id = CAST(:remove_id AS uuid)"
                ),
                {"keep_id": str(keep_id), "remove_id": str(remove_id)},
            )
            connection.execute(
                sa.text("DELETE FROM speakers WHERE id = CAST(:remove_id AS uuid)"),
                {"remove_id": str(remove_id)},
            )
        connection.execute(
            sa.text(
                "UPDATE speakers SET media_file_id = NULL WHERE id = CAST(:speaker_id AS uuid)"
            ),
            {"speaker_id": str(keep_id)},
        )

    op.create_unique_constraint(
        "uq_speaker_project_label", "speakers", ["project_id", "label"]
    )
    op.drop_constraint(
        "fk_speakers_media_file_id_media_files", "speakers", type_="foreignkey"
    )
    op.drop_index("ix_speakers_media_file_id", table_name="speakers")
    op.drop_column("speakers", "media_file_id")
