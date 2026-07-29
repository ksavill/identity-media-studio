"""Add typed media, streams, renditions, collections, and storage integrity.

Revision ID: 20260723_000017
Revises: 20260723_000016
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260723_000017"
down_revision = "20260723_000016"
branch_labels = None
depends_on = None


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, length=32)


def _json(name: str, default: str) -> sa.Column:
    return sa.Column(
        name,
        postgresql.JSONB(astext_type=sa.Text()),
        nullable=False,
        server_default=sa.text(default),
    )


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
    op.add_column(
        "media_files",
        sa.Column("original_filename", sa.String(length=400), nullable=False, server_default=""),
    )
    op.add_column(
        "media_files",
        sa.Column(
            "kind",
            _enum("mediakind", "unknown", "audio", "image", "video", "compound"),
            nullable=False,
            server_default="unknown",
        ),
    )
    op.add_column("media_files", sa.Column("mime_type", sa.String(length=200), nullable=True))
    op.add_column(
        "media_files",
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column("media_files", sa.Column("orientation", sa.Integer(), nullable=True))
    op.add_column("media_files", _json("gps", "'{}'::jsonb"))
    op.add_column("media_files", _json("source_metadata", "'{}'::jsonb"))
    op.add_column(
        "media_files",
        sa.Column(
            "privacy_mode",
            _enum("privacymode", "preserve", "strip_sensitive", "strip_all"),
            nullable=False,
            server_default="preserve",
        ),
    )
    op.add_column("media_files", _json("tags", "'[]'::jsonb"))
    op.add_column(
        "media_files",
        sa.Column("favorite", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("media_files", _json("external_ids", "'{}'::jsonb"))
    for column in ("captured_at", "favorite", "kind"):
        op.create_index(op.f(f"ix_media_files_{column}"), "media_files", [column])

    op.add_column(
        "assets",
        sa.Column(
            "storage_backend",
            sa.String(length=64),
            nullable=False,
            server_default="local",
        ),
    )
    op.add_column(
        "assets",
        sa.Column("encrypted", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "assets",
        sa.Column("encryption_key_id", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "assets",
        sa.Column("protected", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "assets",
        sa.Column(
            "integrity_status",
            _enum("integritystatus", "pending", "verified", "missing", "corrupt"),
            nullable=False,
            server_default="pending",
        ),
    )
    op.add_column(
        "assets",
        sa.Column("last_verified_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    for column in (
        "integrity_status",
        "last_verified_at",
        "protected",
        "storage_backend",
    ):
        op.create_index(op.f(f"ix_assets_{column}"), "assets", [column])

    op.create_table(
        "media_streams",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("media_file_id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("stream_index", sa.Integer(), nullable=False),
        sa.Column(
            "type",
            _enum("mediastreamtype", "audio", "video", "caption", "data"),
            nullable=False,
        ),
        sa.Column("codec", sa.String(length=100), nullable=True),
        sa.Column("language", sa.String(length=32), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("time_base_num", sa.Integer(), nullable=True),
        sa.Column("time_base_den", sa.Integer(), nullable=True),
        sa.Column("frame_rate_num", sa.Integer(), nullable=True),
        sa.Column("frame_rate_den", sa.Integer(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("sample_rate", sa.Integer(), nullable=True),
        sa.Column("channels", sa.Integer(), nullable=True),
        sa.Column("color_space", sa.String(length=100), nullable=True),
        _json("metadata", "'{}'::jsonb"),
        *_timestamps(),
        sa.CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0",
            name=op.f("ck_media_streams_media_stream_duration_nonnegative"),
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_media_streams_asset_id_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["media_file_id"],
            ["media_files.id"],
            name=op.f("fk_media_streams_media_file_id_media_files"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_streams")),
        sa.UniqueConstraint(
            "media_file_id",
            "stream_index",
            name="uq_media_stream_file_index",
        ),
    )
    for column in ("asset_id", "language", "media_file_id", "type"):
        op.create_index(op.f(f"ix_media_streams_{column}"), "media_streams", [column])

    op.create_table(
        "media_renditions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("media_file_id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("parent_rendition_id", sa.Uuid(), nullable=True),
        sa.Column(
            "role",
            _enum(
                "renditionrole",
                "original",
                "proxy",
                "thumbnail",
                "keyframe",
                "crop",
                "waveform",
                "caption",
                "analysis",
                "output",
            ),
            nullable=False,
        ),
        sa.Column("mime_type", sa.String(length=200), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("start_ms", sa.Integer(), nullable=True),
        sa.Column("end_ms", sa.Integer(), nullable=True),
        _json("region", "'{}'::jsonb"),
        _json("transform", "'{}'::jsonb"),
        sa.Column(
            "metadata_policy",
            _enum("privacymode", "preserve", "strip_sensitive", "strip_all"),
            nullable=False,
            server_default="preserve",
        ),
        *_timestamps(),
        sa.CheckConstraint(
            "start_ms IS NULL OR start_ms >= 0",
            name=op.f("ck_media_renditions_media_rendition_start_nonnegative"),
        ),
        sa.CheckConstraint(
            "end_ms IS NULL OR (start_ms IS NOT NULL AND end_ms > start_ms)",
            name=op.f("ck_media_renditions_media_rendition_span_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_media_renditions_asset_id_assets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["media_file_id"],
            ["media_files.id"],
            name=op.f("fk_media_renditions_media_file_id_media_files"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_rendition_id"],
            ["media_renditions.id"],
            name=op.f("fk_media_renditions_parent_rendition_id_media_renditions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_renditions")),
        sa.UniqueConstraint("asset_id", name=op.f("uq_media_renditions_asset_id")),
    )
    for column in (
        "asset_id",
        "media_file_id",
        "parent_rendition_id",
        "role",
    ):
        op.create_index(
            op.f(f"ix_media_renditions_{column}"),
            "media_renditions",
            [column],
        )

    op.create_table(
        "media_collections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "kind",
            _enum("collectionkind", "manual", "smart"),
            nullable=False,
            server_default="manual",
        ),
        _json("query", "'{}'::jsonb"),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_media_collections_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_collections")),
        sa.UniqueConstraint("project_id", "name", name="uq_media_collection_project_name"),
    )
    op.create_index(op.f("ix_media_collections_kind"), "media_collections", ["kind"])
    op.create_index(
        op.f("ix_media_collections_project_id"),
        "media_collections",
        ["project_id"],
    )
    op.create_table(
        "media_collection_items",
        sa.Column("collection_id", sa.Uuid(), nullable=False),
        sa.Column("media_file_id", sa.Uuid(), nullable=False),
        sa.Column(
            "added_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["collection_id"],
            ["media_collections.id"],
            name=op.f("fk_media_collection_items_collection_id_media_collections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["media_file_id"],
            ["media_files.id"],
            name=op.f("fk_media_collection_items_media_file_id_media_files"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "collection_id",
            "media_file_id",
            name=op.f("pk_media_collection_items"),
        ),
    )

    # These set-based statements are safe in both online upgrades and offline
    # migration artifacts; offline Alembic cannot iterate Python result rows.
    op.execute(
        """
        UPDATE media_files
        SET original_filename = display_name,
            kind = CASE
                WHEN COALESCE(probe->'studio'->>'has_video', 'false') = 'true'
                    THEN 'video'
                ELSE 'audio'
            END,
            mime_type = (
                SELECT a.meta->>'content_type'
                FROM assets a
                WHERE a.media_file_id = media_files.id
                  AND a.kind = 'source'
                ORDER BY a.created_at ASC
                LIMIT 1
            ),
            source_metadata = jsonb_build_object(
                'format_tags', COALESCE(probe->'format'->'tags', '{}'::jsonb),
                'migration_source', 'legacy_probe'
            );
        """
    )
    op.execute(
        """
        UPDATE assets
        SET storage_backend = CASE
                WHEN position('://' in uri) > 0
                    THEN split_part(uri, '://', 1)
                ELSE 'local'
            END,
            protected = kind = 'rights_evidence',
            integrity_status = 'verified';
        """
    )
    op.execute(
        """
        INSERT INTO media_streams (
            id, media_file_id, stream_index, type, codec, language,
            duration_ms, time_base_num, time_base_den,
            frame_rate_num, frame_rate_den, width, height,
            sample_rate, channels, color_space, metadata
        )
        SELECT
            gen_random_uuid(),
            media.id,
            CASE
                WHEN stream.value->>'index' ~ '^-?[0-9]+$'
                    THEN (stream.value->>'index')::integer
                ELSE (stream.position - 1)::integer
            END,
            CASE
                WHEN stream.value->>'codec_type' = 'subtitle' THEN 'caption'
                WHEN stream.value->>'codec_type' IN ('audio', 'video', 'caption', 'data')
                    THEN stream.value->>'codec_type'
                ELSE 'data'
            END,
            stream.value->>'codec_name',
            CASE
                WHEN jsonb_typeof(stream.value->'tags') = 'object'
                    THEN stream.value->'tags'->>'language'
                ELSE NULL
            END,
            CASE
                WHEN stream.value->>'duration' ~ '^-?[0-9]+([.][0-9]+)?$'
                    THEN round((stream.value->>'duration')::numeric * 1000)::bigint
                ELSE NULL
            END,
            CASE
                WHEN stream.value->>'time_base' ~ '^-?[0-9]+/-?[0-9]+$'
                 AND split_part(stream.value->>'time_base', '/', 2)::integer <> 0
                    THEN split_part(stream.value->>'time_base', '/', 1)::integer
                ELSE NULL
            END,
            CASE
                WHEN stream.value->>'time_base' ~ '^-?[0-9]+/-?[0-9]+$'
                 AND split_part(stream.value->>'time_base', '/', 2)::integer <> 0
                    THEN split_part(stream.value->>'time_base', '/', 2)::integer
                ELSE NULL
            END,
            CASE
                WHEN COALESCE(
                    stream.value->>'avg_frame_rate',
                    stream.value->>'r_frame_rate'
                ) ~ '^-?[0-9]+/-?[0-9]+$'
                 AND split_part(
                    COALESCE(
                        stream.value->>'avg_frame_rate',
                        stream.value->>'r_frame_rate'
                    ),
                    '/',
                    2
                 )::integer <> 0
                    THEN split_part(
                        COALESCE(
                            stream.value->>'avg_frame_rate',
                            stream.value->>'r_frame_rate'
                        ),
                        '/',
                        1
                    )::integer
                ELSE NULL
            END,
            CASE
                WHEN COALESCE(
                    stream.value->>'avg_frame_rate',
                    stream.value->>'r_frame_rate'
                ) ~ '^-?[0-9]+/-?[0-9]+$'
                 AND split_part(
                    COALESCE(
                        stream.value->>'avg_frame_rate',
                        stream.value->>'r_frame_rate'
                    ),
                    '/',
                    2
                 )::integer <> 0
                    THEN split_part(
                        COALESCE(
                            stream.value->>'avg_frame_rate',
                            stream.value->>'r_frame_rate'
                        ),
                        '/',
                        2
                    )::integer
                ELSE NULL
            END,
            CASE WHEN stream.value->>'width' ~ '^[0-9]+$'
                THEN (stream.value->>'width')::integer ELSE NULL END,
            CASE WHEN stream.value->>'height' ~ '^[0-9]+$'
                THEN (stream.value->>'height')::integer ELSE NULL END,
            CASE WHEN stream.value->>'sample_rate' ~ '^[0-9]+$'
                THEN (stream.value->>'sample_rate')::integer ELSE NULL END,
            CASE WHEN stream.value->>'channels' ~ '^[0-9]+$'
                THEN (stream.value->>'channels')::integer ELSE NULL END,
            stream.value->>'color_space',
            jsonb_build_object(
                'tags',
                CASE WHEN jsonb_typeof(stream.value->'tags') = 'object'
                    THEN stream.value->'tags' ELSE '{}'::jsonb END,
                'disposition', COALESCE(stream.value->'disposition', '{}'::jsonb),
                'side_data_list', COALESCE(stream.value->'side_data_list', '[]'::jsonb)
            )
        FROM media_files AS media
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE
                WHEN jsonb_typeof(media.probe->'streams') = 'array'
                    THEN media.probe->'streams'
                ELSE '[]'::jsonb
            END
        ) WITH ORDINALITY AS stream(value, position)
        WHERE media.probe IS NOT NULL
        ON CONFLICT (media_file_id, stream_index) DO NOTHING;
        """
    )
    op.execute(
        """
        INSERT INTO media_renditions (
            id, media_file_id, asset_id, role, mime_type, metadata_policy
        )
        SELECT
            gen_random_uuid(),
            a.media_file_id,
            a.id,
            CASE
                WHEN a.kind = 'source' THEN 'original'
                WHEN a.kind IN ('master_wav', 'proxy_wav') THEN 'proxy'
                WHEN a.kind = 'peaks' THEN 'waveform'
                WHEN a.kind = 'transcript' THEN 'caption'
                WHEN a.kind IN ('clone_mix', 'voice_lab_output', 'export_bundle')
                    THEN 'output'
                ELSE 'analysis'
            END,
            a.meta->>'content_type',
            COALESCE(m.privacy_mode, 'preserve')
        FROM assets a
        JOIN media_files m ON m.id = a.media_file_id
        ON CONFLICT (asset_id) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.drop_table("media_collection_items")
    op.drop_index(
        op.f("ix_media_collections_project_id"),
        table_name="media_collections",
    )
    op.drop_index(op.f("ix_media_collections_kind"), table_name="media_collections")
    op.drop_table("media_collections")
    for column in (
        "role",
        "parent_rendition_id",
        "media_file_id",
        "asset_id",
    ):
        op.drop_index(
            op.f(f"ix_media_renditions_{column}"),
            table_name="media_renditions",
        )
    op.drop_table("media_renditions")
    for column in ("type", "media_file_id", "language", "asset_id"):
        op.drop_index(op.f(f"ix_media_streams_{column}"), table_name="media_streams")
    op.drop_table("media_streams")
    for column in (
        "storage_backend",
        "protected",
        "last_verified_at",
        "integrity_status",
    ):
        op.drop_index(op.f(f"ix_assets_{column}"), table_name="assets")
    for column in (
        "last_verified_at",
        "integrity_status",
        "protected",
        "encryption_key_id",
        "encrypted",
        "storage_backend",
    ):
        op.drop_column("assets", column)
    for column in ("kind", "favorite", "captured_at"):
        op.drop_index(op.f(f"ix_media_files_{column}"), table_name="media_files")
    for column in (
        "external_ids",
        "favorite",
        "tags",
        "privacy_mode",
        "source_metadata",
        "gps",
        "orientation",
        "captured_at",
        "mime_type",
        "kind",
        "original_filename",
    ):
        op.drop_column("media_files", column)
