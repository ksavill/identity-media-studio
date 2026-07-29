import asyncio
import json
import struct
import uuid

import pytest
import sqlalchemy as sa

from studio.db.models import (
    Asset,
    AssetKind,
    ImportConflictResolution,
    ImportConflictStatus,
    Job,
    MediaFile,
    MediaImportConflict,
    PrivacyMode,
    Project,
)
from studio.services import content_safety, media_catalog, media_import
from tests.conftest import requires_db

pytestmark = requires_db


async def test_bulk_media_import_discovers_sidecars_and_reports_duplicates(
    session_factory,
    storage,
    settings,
    wav_factory,
):
    project_id = uuid.uuid4()
    async with session_factory() as session:
        session.add(Project(id=project_id, name=f"bulk-{uuid.uuid4().hex}"))
        await session.commit()

    media_path = wav_factory("interview.en.wav", duration_s=1)
    media_path.with_suffix(".json").write_text(
        json.dumps({"event": "launch", "gps": {"lat": 1, "lon": 2}}),
        "utf-8",
    )
    media_path.with_suffix(".srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nHello\n",
        "utf-8",
    )
    assert media_import.discover_files(media_path.parent)
    assert len(media_import.discover_sidecars(media_path)) == 2

    async with session_factory() as session:
        media, result = await media_import.import_media_path(
            session,
            storage,
            project_id=project_id,
            path=media_path,
            actor="test:bulk",
            settings=settings,
            include_sidecars=True,
        )
    assert media is not None
    assert result["status"] == "imported"
    assert len(result["sidecars"]) == 2

    async with session_factory() as session:
        imported = await session.get(MediaFile, media.id)
        kinds = set(
            (
                await session.execute(sa.select(Asset.kind).where(Asset.media_file_id == media.id))
            ).scalars()
        )
        jobs = await session.scalar(
            sa.select(sa.func.count()).select_from(Job).where(Job.media_file_id == media.id)
        )
    assert imported is not None
    assert imported.source_metadata["sidecars"]["interview.en.json"]["event"] == "launch"
    assert kinds == {
        AssetKind.SOURCE,
        AssetKind.CAPTION_SOURCE,
        AssetKind.METADATA_SIDECAR,
    }
    assert jobs == 1

    async with session_factory() as session:
        duplicate, duplicate_result = await media_import.import_media_path(
            session,
            storage,
            project_id=project_id,
            path=media_path,
            actor="test:bulk",
            settings=settings,
        )
    assert duplicate is None
    assert duplicate_result["status"] == "review_required"
    assert duplicate_result["conflict_type"] == "exact_duplicate"
    assert duplicate_result["existing_media_id"] == str(media.id)
    conflict_id = uuid.UUID(duplicate_result["conflict_id"])

    async with session_factory() as session:
        conflict = await session.get(MediaImportConflict, conflict_id)
        assert conflict is not None
        result_media_id = await media_import.resolve_import_conflict(
            session,
            storage,
            conflict=conflict,
            resolution=ImportConflictResolution.KEEP_EXISTING,
            actor="test:reviewer",
            note="The existing import is the intended project copy.",
            settings=settings,
        )
        assert result_media_id == media.id
        assert conflict.status == ImportConflictStatus.RESOLVED


async def test_clamd_stream_rejects_detected_content(settings, tmp_path):
    received = bytearray()

    async def handle(reader, writer):
        assert await reader.readuntil(b"\0") == b"zINSTREAM\0"
        while True:
            length = struct.unpack(">I", await reader.readexactly(4))[0]
            if length == 0:
                break
            received.extend(await reader.readexactly(length))
        writer.write(b"stream: Unit-Test-Signature FOUND\0")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    sample = tmp_path / "sample.bin"
    sample.write_bytes(b"scanner contract")
    scan_settings = settings.model_copy(
        update={
            "malware_scan_mode": "clamd",
            "clamd_host": "127.0.0.1",
            "clamd_port": port,
        }
    )
    try:
        with pytest.raises(
            content_safety.MalwareDetectedError,
            match="Unit-Test-Signature",
        ):
            await content_safety.scan_file(sample, scan_settings)
    finally:
        server.close()
        await server.wait_closed()
    assert received == b"scanner contract"


async def test_clamd_early_limit_response_is_not_masked_by_broken_pipe(settings, tmp_path):
    async def handle(reader, writer):
        assert await reader.readuntil(b"\0") == b"zINSTREAM\0"
        length = struct.unpack(">I", await reader.readexactly(4))[0]
        await reader.readexactly(length)
        writer.write(b"INSTREAM size limit exceeded. ERROR\0")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    sample = tmp_path / "over-limit.bin"
    sample.write_bytes(b"x" * (2 * 1024 * 1024))
    scan_settings = settings.model_copy(
        update={
            "malware_scan_mode": "clamd",
            "clamd_host": "127.0.0.1",
            "clamd_port": port,
        }
    )
    try:
        with pytest.raises(
            content_safety.MalwareScannerUnavailableError,
            match="unexpected ClamAV response: INSTREAM size limit exceeded",
        ):
            await content_safety.scan_file(sample, scan_settings)
    finally:
        server.close()
        await server.wait_closed()


def test_image_exif_metadata_and_privacy_policy(tmp_path):
    from PIL import Image

    path = tmp_path / "camera.jpg"
    exif = Image.Exif()
    exif[271] = "Camera Company"
    exif[272] = "Studio Camera"
    exif[274] = 6
    exif[315] = "Private Artist"
    exif[36867] = "2026:07:23 12:34:56"
    Image.new("RGB", (16, 8), "blue").save(path, exif=exif)

    preserved = media_catalog.image_metadata(path, PrivacyMode.PRESERVE)
    assert preserved["exif"]["Make"] == "Camera Company"
    assert preserved["exif"]["Artist"] == "Private Artist"
    assert media_catalog.image_orientation(preserved) == 90
    assert media_catalog.image_captured_at(preserved).isoformat() == ("2026-07-23T12:34:56+00:00")

    private = media_catalog.image_metadata(path, PrivacyMode.STRIP_SENSITIVE)
    assert "Artist" not in private["exif"]
    assert private["exif"]["Model"] == "Studio Camera"
