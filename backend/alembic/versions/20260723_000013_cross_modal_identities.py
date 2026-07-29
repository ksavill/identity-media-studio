"""Add the canonical cross-modal identity graph and migrate speaker/voice evidence.

Revision ID: 20260723_000013
Revises: 20260722_000012
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260723_000013"
down_revision = "20260722_000012"
branch_labels = None
depends_on = None


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, length=32)


def upgrade() -> None:
    op.create_table(
        "identities",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "status",
            _enum("identitystatus", "active", "archived", "merged"),
            nullable=False,
            server_default="active",
        ),
        sa.Column(
            "scope",
            _enum("identityscope", "workspace", "project", "restricted", "private"),
            nullable=False,
            server_default="workspace",
        ),
        sa.Column(
            "tags",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "meta",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("merged_into_id", sa.Uuid(), nullable=True),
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
            "(status = 'merged' AND merged_into_id IS NOT NULL) OR "
            "(status <> 'merged' AND merged_into_id IS NULL)",
            name=op.f("ck_identities_identity_merge_state_valid"),
        ),
        sa.CheckConstraint(
            "merged_into_id IS NULL OR merged_into_id <> id",
            name=op.f("ck_identities_identity_no_self_merge"),
        ),
        sa.ForeignKeyConstraint(
            ["merged_into_id"],
            ["identities.id"],
            name=op.f("fk_identities_merged_into_id_identities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_identities")),
    )
    op.create_index(op.f("ix_identities_merged_into_id"), "identities", ["merged_into_id"])
    op.create_index(op.f("ix_identities_scope"), "identities", ["scope"])
    op.create_index(op.f("ix_identities_status"), "identities", ["status"])

    op.add_column("global_speakers", sa.Column("identity_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_global_speakers_identity_id_identities"),
        "global_speakers",
        "identities",
        ["identity_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_global_speakers_identity_id"),
        "global_speakers",
        ["identity_id"],
        unique=True,
    )

    op.add_column("voice_profiles", sa.Column("identity_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_voice_profiles_identity_id_identities"),
        "voice_profiles",
        "identities",
        ["identity_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_voice_profiles_identity_id"), "voice_profiles", ["identity_id"]
    )

    op.create_table(
        "identity_aliases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("identity_id", sa.Uuid(), nullable=False),
        sa.Column("value", sa.String(length=300), nullable=False),
        sa.Column("normalized_value", sa.String(length=300), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False, server_default="alias"),
        sa.Column("source", sa.String(length=100), nullable=True),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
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
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["identities.id"],
            name=op.f("fk_identity_aliases_identity_id_identities"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_identity_aliases")),
        sa.UniqueConstraint(
            "identity_id",
            "kind",
            "normalized_value",
            name="uq_identity_alias_kind_value",
        ),
    )
    op.create_index(
        op.f("ix_identity_aliases_identity_id"), "identity_aliases", ["identity_id"]
    )
    op.create_index(
        op.f("ix_identity_aliases_normalized_value"),
        "identity_aliases",
        ["normalized_value"],
    )

    op.create_table(
        "identity_observations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("identity_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("media_file_id", sa.Uuid(), nullable=True),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column(
            "modality",
            _enum(
                "observationmodality",
                "audio_speaker",
                "photo_face",
                "video_face_track",
                "voice_reference",
                "manual",
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            _enum("observationstatus", "active", "invalidated"),
            nullable=False,
            server_default="active",
        ),
        sa.Column("source_entity_type", sa.String(length=64), nullable=True),
        sa.Column("source_entity_id", sa.Uuid(), nullable=True),
        sa.Column("start_ms", sa.Integer(), nullable=True),
        sa.Column("end_ms", sa.Integer(), nullable=True),
        sa.Column(
            "region",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("quality_score", sa.Float(), nullable=True),
        sa.Column("engine_id", sa.String(length=100), nullable=True),
        sa.Column("engine_version", sa.String(length=50), nullable=True),
        sa.Column(
            "meta",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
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
            "start_ms IS NULL OR start_ms >= 0",
            name=op.f("ck_identity_observations_identity_observation_start_nonnegative"),
        ),
        sa.CheckConstraint(
            "end_ms IS NULL OR (start_ms IS NOT NULL AND end_ms > start_ms)",
            name=op.f("ck_identity_observations_identity_observation_span_valid"),
        ),
        sa.CheckConstraint(
            "quality_score IS NULL OR (quality_score >= 0 AND quality_score <= 1)",
            name=op.f("ck_identity_observations_identity_observation_quality_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_identity_observations_asset_id_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["identities.id"],
            name=op.f("fk_identity_observations_identity_id_identities"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["media_file_id"],
            ["media_files.id"],
            name=op.f("fk_identity_observations_media_file_id_media_files"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_identity_observations_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_identity_observations")),
        sa.UniqueConstraint(
            "source_entity_type",
            "source_entity_id",
            "modality",
            name="uq_identity_observation_source",
        ),
    )
    for column in (
        "asset_id",
        "identity_id",
        "media_file_id",
        "modality",
        "project_id",
        "status",
    ):
        op.create_index(
            op.f(f"ix_identity_observations_{column}"),
            "identity_observations",
            [column],
        )

    op.create_table(
        "identity_match_assertions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("observation_id", sa.Uuid(), nullable=True),
        sa.Column("subject_identity_id", sa.Uuid(), nullable=True),
        sa.Column("candidate_identity_id", sa.Uuid(), nullable=False),
        sa.Column(
            "decision",
            _enum("matchdecision", "candidate", "confirmed", "rejected", "not_same"),
            nullable=False,
        ),
        sa.Column(
            "source",
            _enum("matchsource", "automatic", "human", "migration"),
            nullable=False,
        ),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("threshold", sa.Float(), nullable=True),
        sa.Column("model_id", sa.String(length=100), nullable=True),
        sa.Column("model_version", sa.String(length=50), nullable=True),
        sa.Column("actor", sa.String(length=200), nullable=False, server_default="system"),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("supersedes_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(observation_id IS NOT NULL AND subject_identity_id IS NULL) OR "
            "(observation_id IS NULL AND subject_identity_id IS NOT NULL)",
            name=op.f("ck_identity_match_assertions_identity_match_subject_valid"),
        ),
        sa.CheckConstraint(
            "subject_identity_id IS NULL OR subject_identity_id <> candidate_identity_id",
            name=op.f("ck_identity_match_assertions_identity_match_no_self_candidate"),
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_identity_match_assertions_identity_match_confidence_valid"),
        ),
        sa.CheckConstraint(
            "threshold IS NULL OR (threshold >= 0 AND threshold <= 1)",
            name=op.f("ck_identity_match_assertions_identity_match_threshold_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["candidate_identity_id"],
            ["identities.id"],
            name=op.f("fk_identity_match_assertions_candidate_identity_id_identities"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["observation_id"],
            ["identity_observations.id"],
            name=op.f(
                "fk_identity_match_assertions_observation_id_identity_observations"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["subject_identity_id"],
            ["identities.id"],
            name=op.f("fk_identity_match_assertions_subject_identity_id_identities"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["identity_match_assertions.id"],
            name=op.f(
                "fk_identity_match_assertions_supersedes_id_identity_match_assertions"
            ),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_identity_match_assertions")),
    )
    for column in (
        "candidate_identity_id",
        "created_at",
        "decision",
        "observation_id",
        "subject_identity_id",
        "supersedes_id",
    ):
        op.create_index(
            op.f(f"ix_identity_match_assertions_{column}"),
            "identity_match_assertions",
            [column],
        )

    op.create_table(
        "identity_references",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("identity_id", sa.Uuid(), nullable=False),
        sa.Column("observation_id", sa.Uuid(), nullable=False),
        sa.Column(
            "modality",
            _enum(
                "observationmodality",
                "audio_speaker",
                "photo_face",
                "video_face_track",
                "voice_reference",
                "manual",
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            _enum("identityreferencestatus", "active", "inactive", "rejected"),
            nullable=False,
            server_default="active",
        ),
        sa.Column("quality_score", sa.Float(), nullable=True),
        sa.Column("approved_by", sa.String(length=200), nullable=False),
        sa.Column("approved_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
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
            "quality_score IS NULL OR (quality_score >= 0 AND quality_score <= 1)",
            name=op.f("ck_identity_references_identity_reference_quality_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["identities.id"],
            name=op.f("fk_identity_references_identity_id_identities"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["observation_id"],
            ["identity_observations.id"],
            name=op.f("fk_identity_references_observation_id_identity_observations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_identity_references")),
    )
    op.create_index(
        op.f("ix_identity_references_identity_id"),
        "identity_references",
        ["identity_id"],
    )
    op.create_index(
        op.f("ix_identity_references_modality"),
        "identity_references",
        ["modality"],
    )
    op.create_index(
        op.f("ix_identity_references_observation_id"),
        "identity_references",
        ["observation_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_identity_references_status"),
        "identity_references",
        ["status"],
    )

    # Keep the evidence migration executable in offline-generated SQL.
    op.execute(
        """
        INSERT INTO identities (
            id, display_name, description, status, scope, tags, meta,
            created_at, updated_at
        )
        SELECT
            id, name, COALESCE(notes, ''), 'active', 'workspace', '[]'::jsonb,
            '{"migrated_from":"global_speaker"}'::jsonb, created_at, updated_at
        FROM global_speakers
        ORDER BY created_at, id;
        """
    )
    op.execute(
        """
        INSERT INTO identity_aliases (
            id, identity_id, value, normalized_value, kind, source,
            is_primary, created_at, updated_at
        )
        SELECT
            gen_random_uuid(), id, name, lower(btrim(name)), 'alias',
            'global_speaker', TRUE, created_at, updated_at
        FROM global_speakers
        ORDER BY created_at, id;
        """
    )
    op.execute("UPDATE global_speakers SET identity_id = id")
    op.execute(
        """
        UPDATE voice_profiles AS vp
        SET identity_id = gs.identity_id
        FROM global_speakers AS gs
        WHERE vp.global_speaker_id = gs.id
          AND vp.identity_id IS NULL
        """
    )
    op.execute(
        """
        DO $migration$
        DECLARE
            voice_row RECORD;
            speaker_row RECORD;
            canonical_identity_id uuid;
            observation_id uuid;
            reference_asset_id uuid;
        BEGIN
            FOR voice_row IN
                SELECT id, name, description, reference_asset_ids,
                       consent_attested_by, consent_attested_at,
                       created_at, updated_at, identity_id
                FROM voice_profiles
                ORDER BY created_at, id
            LOOP
                canonical_identity_id := voice_row.identity_id;
                IF canonical_identity_id IS NULL THEN
                    canonical_identity_id := gen_random_uuid();
                    INSERT INTO identities (
                        id, display_name, description, status, scope, tags, meta,
                        created_at, updated_at
                    ) VALUES (
                        canonical_identity_id, voice_row.name,
                        COALESCE(voice_row.description, ''), 'active', 'workspace',
                        '[]'::jsonb, '{"migrated_from":"voice_profile"}'::jsonb,
                        voice_row.created_at, voice_row.updated_at
                    );
                    UPDATE voice_profiles
                    SET identity_id = canonical_identity_id
                    WHERE id = voice_row.id;
                END IF;

                reference_asset_id := NULL;
                IF jsonb_typeof(voice_row.reference_asset_ids) = 'array' THEN
                    SELECT asset.id
                    INTO reference_asset_id
                    FROM jsonb_array_elements_text(
                        voice_row.reference_asset_ids
                    ) WITH ORDINALITY AS candidate(value, position)
                    JOIN assets AS asset
                      ON candidate.value ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'
                     AND asset.id = candidate.value::uuid
                    ORDER BY candidate.position
                    LIMIT 1;
                END IF;

                observation_id := gen_random_uuid();
                INSERT INTO identity_observations (
                    id, identity_id, asset_id, modality, status,
                    source_entity_type, source_entity_id, region, meta,
                    created_at, updated_at
                ) VALUES (
                    observation_id, canonical_identity_id, reference_asset_id,
                    'voice_reference', 'active', 'voice_profile', voice_row.id,
                    '{}'::jsonb, jsonb_build_object('migrated', TRUE),
                    voice_row.created_at, voice_row.updated_at
                );
                INSERT INTO identity_references (
                    id, identity_id, observation_id, modality, status,
                    approved_by, approved_at, note, created_at, updated_at
                ) VALUES (
                    gen_random_uuid(), canonical_identity_id, observation_id,
                    'voice_reference', 'active', voice_row.consent_attested_by,
                    voice_row.consent_attested_at,
                    'Migrated from consent-gated voice profile',
                    voice_row.created_at, voice_row.updated_at
                );
            END LOOP;

            FOR speaker_row IN
                SELECT id, project_id, media_file_id, global_speaker_id,
                       created_at, updated_at
                FROM speakers
                ORDER BY created_at, id
            LOOP
                observation_id := gen_random_uuid();
                INSERT INTO identity_observations (
                    id, identity_id, project_id, media_file_id, modality,
                    status, source_entity_type, source_entity_id, region, meta,
                    created_at, updated_at
                ) VALUES (
                    observation_id, speaker_row.global_speaker_id,
                    speaker_row.project_id, speaker_row.media_file_id,
                    'audio_speaker', 'active', 'speaker', speaker_row.id,
                    '{}'::jsonb, jsonb_build_object('migrated', TRUE),
                    speaker_row.created_at, speaker_row.updated_at
                );
                IF speaker_row.global_speaker_id IS NOT NULL THEN
                    INSERT INTO identity_match_assertions (
                        id, observation_id, candidate_identity_id, decision,
                        source, actor, reason, created_at
                    ) VALUES (
                        gen_random_uuid(), observation_id,
                        speaker_row.global_speaker_id, 'confirmed', 'migration',
                        'migration:20260723_000013',
                        'Migrated from an existing global speaker link',
                        speaker_row.updated_at
                    );
                END IF;
            END LOOP;
        END
        $migration$;
        """
    )


def downgrade() -> None:
    op.drop_table("identity_references")
    op.drop_table("identity_match_assertions")
    op.drop_table("identity_observations")
    op.drop_table("identity_aliases")

    op.drop_index(op.f("ix_voice_profiles_identity_id"), table_name="voice_profiles")
    op.drop_constraint(
        op.f("fk_voice_profiles_identity_id_identities"),
        "voice_profiles",
        type_="foreignkey",
    )
    op.drop_column("voice_profiles", "identity_id")

    op.drop_index(
        op.f("ix_global_speakers_identity_id"), table_name="global_speakers"
    )
    op.drop_constraint(
        op.f("fk_global_speakers_identity_id_identities"),
        "global_speakers",
        type_="foreignkey",
    )
    op.drop_column("global_speakers", "identity_id")

    op.drop_table("identities")
