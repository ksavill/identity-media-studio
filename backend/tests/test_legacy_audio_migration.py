"""Disposable-database proof that legacy audio evidence survives the full upgrade."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest

from tests.conftest import requires_db

pytestmark = requires_db

_PROJECT = uuid.UUID("10000000-0000-4000-8000-000000000001")
_MEDIA_A = uuid.UUID("20000000-0000-4000-8000-000000000001")
_MEDIA_B = uuid.UUID("20000000-0000-4000-8000-000000000002")
_ASSET_A = uuid.UUID("30000000-0000-4000-8000-000000000001")
_ASSET_B = uuid.UUID("30000000-0000-4000-8000-000000000002")
_GLOBAL = uuid.UUID("40000000-0000-4000-8000-000000000001")
_SPEAKER = uuid.UUID("50000000-0000-4000-8000-000000000001")
_REVISION_A = uuid.UUID("60000000-0000-4000-8000-000000000001")
_REVISION_B = uuid.UUID("60000000-0000-4000-8000-000000000002")


def _asyncpg_dsn(url: str, database: str) -> str:
    base = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    return f"{base.rsplit('/', 1)[0]}/{database}"


async def _run_alembic(backend: Path, database_url: str, target: str) -> None:
    environment = {
        **os.environ,
        "STUDIO_ALEMBIC_URL": database_url,
    }
    await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", "upgrade", target],
        cwd=backend,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )


async def test_legacy_audio_uri_provenance_identity_and_speaker_scope_survive(
    settings,
):
    backend = Path(__file__).resolve().parents[1]
    database_name = f"studio_legacy_{uuid.uuid4().hex[:12]}"
    admin_dsn = _asyncpg_dsn(settings.database_url, "postgres")
    database_url = _asyncpg_dsn(settings.database_url, database_name).replace(
        "postgresql://",
        "postgresql+asyncpg://",
        1,
    )
    admin = await asyncpg.connect(admin_dsn, timeout=5)
    try:
        try:
            await admin.execute(f'CREATE DATABASE "{database_name}"')
        except asyncpg.InsufficientPrivilegeError:
            pytest.skip("database user cannot create a disposable migration database")

        await _run_alembic(backend, database_url, "20260722_000011")
        legacy = await asyncpg.connect(_asyncpg_dsn(database_url, database_name))
        try:
            probe = """
            {
              "format": {"tags": {"artist": "Legacy Artist"}},
              "streams": [{
                "index": 0,
                "codec_type": "audio",
                "codec_name": "pcm_s16le",
                "duration": "1.5",
                "time_base": "1/48000",
                "sample_rate": "48000",
                "channels": 2,
                "tags": {"language": "eng"}
              }],
              "studio": {"has_video": false}
            }
            """
            async with legacy.transaction():
                await legacy.execute(
                    """
                    INSERT INTO projects (id, name, description, settings)
                    VALUES ($1, 'Legacy audio project', '', '{}'::jsonb)
                    """,
                    _PROJECT,
                )
                for media_id, name, digest in (
                    (_MEDIA_A, "legacy-one.wav", "a" * 64),
                    (_MEDIA_B, "legacy-two.wav", "b" * 64),
                ):
                    await legacy.execute(
                        """
                        INSERT INTO media_files (
                            id, project_id, display_name, sha256, size_bytes,
                            probe, duration_ms, status
                        )
                        VALUES ($1, $2, $3, $4, 144000, $5::jsonb, 1500, 'ready')
                        """,
                        media_id,
                        _PROJECT,
                        name,
                        digest,
                        probe,
                    )
                await legacy.execute(
                    """
                    INSERT INTO assets (
                        id, project_id, media_file_id, kind, uri, sha256,
                        size_bytes, engine_id, engine_version, meta
                    )
                    VALUES
                    ($1, $3, $4, 'source', 's3://legacy-bucket/audio-one.wav',
                     $6, 144000, 'legacy-ingest', '2.7',
                     '{"content_type":"audio/wav","legacy_provenance":{"tape":"A17"}}'::jsonb),
                    ($2, $3, $5, 'source', 'store/bb/legacy-two.wav',
                     $7, 144000, 'legacy-ingest', '2.7',
                     '{"content_type":"audio/wav","legacy_provenance":{"tape":"B09"}}'::jsonb)
                    """,
                    _ASSET_A,
                    _ASSET_B,
                    _PROJECT,
                    _MEDIA_A,
                    _MEDIA_B,
                    "c" * 64,
                    "d" * 64,
                )
                await legacy.execute(
                    """
                    INSERT INTO global_speakers (
                        id, name, notes, sample_seconds
                    )
                    VALUES ($1, 'Legacy Narrator', 'human curated', 3.0)
                    """,
                    _GLOBAL,
                )
                await legacy.execute(
                    """
                    INSERT INTO speakers (
                        id, project_id, label, color, notes, global_speaker_id
                    )
                    VALUES ($1, $2, 'SPEAKER_00', '#7755aa', 'legacy label', $3)
                    """,
                    _SPEAKER,
                    _PROJECT,
                    _GLOBAL,
                )
                for revision_id, media_id, segment_id in (
                    (_REVISION_A, _MEDIA_A, uuid.uuid4()),
                    (_REVISION_B, _MEDIA_B, uuid.uuid4()),
                ):
                    await legacy.execute(
                        """
                        INSERT INTO segment_revisions (
                            id, media_file_id, rev, author, note,
                            has_diarization, has_transcription
                        )
                        VALUES ($1, $2, 1, 'legacy-system', 'original', true, false)
                        """,
                        revision_id,
                        media_id,
                    )
                    await legacy.execute(
                        """
                        INSERT INTO segments (
                            id, revision_id, start_ms, end_ms, speaker_id,
                            confidence, source
                        )
                        VALUES ($1, $2, 0, 1500, $3, 0.91, 'diarization')
                        """,
                        segment_id,
                        revision_id,
                        _SPEAKER,
                    )
                    await legacy.execute(
                        """
                        UPDATE media_files SET current_revision_id = $1 WHERE id = $2
                        """,
                        revision_id,
                        media_id,
                    )
        finally:
            await legacy.close()

        await _run_alembic(backend, database_url, "head")
        upgraded = await asyncpg.connect(_asyncpg_dsn(database_url, database_name))
        try:
            asset = await upgraded.fetchrow(
                """
                SELECT uri, sha256, storage_backend, engine_id, engine_version, meta
                FROM assets WHERE id = $1
                """,
                _ASSET_A,
            )
            assert asset["uri"] == "s3://legacy-bucket/audio-one.wav"
            assert asset["sha256"] == "c" * 64
            assert asset["storage_backend"] == "s3"
            assert asset["engine_id"] == "legacy-ingest"
            assert asset["engine_version"] == "2.7"
            assert json.loads(asset["meta"])["legacy_provenance"] == {"tape": "A17"}

            media = await upgraded.fetchrow(
                """
                SELECT original_filename, kind, mime_type, source_metadata
                FROM media_files WHERE id = $1
                """,
                _MEDIA_A,
            )
            assert media["original_filename"] == "legacy-one.wav"
            assert media["kind"] == "audio"
            assert media["mime_type"] == "audio/wav"
            source_metadata = json.loads(media["source_metadata"])
            assert source_metadata["format_tags"]["artist"] == "Legacy Artist"
            assert source_metadata["migration_source"] == "legacy_probe"

            stream = await upgraded.fetchrow(
                """
                SELECT type, codec, language, duration_ms, sample_rate, channels
                FROM media_streams WHERE media_file_id = $1
                """,
                _MEDIA_A,
            )
            assert tuple(stream.values()) == (
                "audio",
                "pcm_s16le",
                "eng",
                1500,
                48000,
                2,
            )
            rendition = await upgraded.fetchrow(
                """
                SELECT asset_id, role, mime_type
                FROM media_renditions WHERE media_file_id = $1
                """,
                _MEDIA_A,
            )
            assert rendition["asset_id"] == _ASSET_A
            assert rendition["role"] == "original"
            assert rendition["mime_type"] == "audio/wav"

            scoped = await upgraded.fetch(
                """
                SELECT s.media_file_id, s.global_speaker_id, count(seg.id) AS segments
                FROM speakers s
                JOIN segments seg ON seg.speaker_id = s.id
                WHERE s.project_id = $1 AND s.label = 'SPEAKER_00'
                GROUP BY s.media_file_id, s.global_speaker_id
                ORDER BY s.media_file_id
                """,
                _PROJECT,
            )
            assert {row["media_file_id"] for row in scoped} == {_MEDIA_A, _MEDIA_B}
            assert all(row["global_speaker_id"] == _GLOBAL for row in scoped)
            assert all(row["segments"] == 1 for row in scoped)
            identity = await upgraded.fetchrow(
                """
                SELECT gs.identity_id, i.display_name, i.meta
                FROM global_speakers gs
                JOIN identities i ON i.id = gs.identity_id
                WHERE gs.id = $1
                """,
                _GLOBAL,
            )
            assert identity["identity_id"] == _GLOBAL
            assert identity["display_name"] == "Legacy Narrator"
            assert json.loads(identity["meta"])["migrated_from"] == "global_speaker"
        finally:
            await upgraded.close()
    finally:
        await admin.execute(
            """
            SELECT pg_terminate_backend(pid)
            FROM pg_stat_activity
            WHERE datname = $1 AND pid <> pg_backend_pid()
            """,
            database_name,
        )
        await admin.execute(f'DROP DATABASE IF EXISTS "{database_name}"')
        await admin.close()
