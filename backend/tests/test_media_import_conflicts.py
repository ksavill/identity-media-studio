"""PostgreSQL API lifecycle for durable import conflict review."""

import uuid

import sqlalchemy as sa

from studio.db.models import Asset, AssetKind, MediaFile
from studio.services import media_import
from tests.conftest import requires_db

pytestmark = requires_db


async def test_import_conflict_queue_attaches_sidecars_and_imports_reviewed_collision(
    api,
    session_factory,
    storage,
    settings,
    wav_factory,
    tmp_path,
):
    client, _application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": f"import-review-{uuid.uuid4().hex}"},
    )
    assert project.status_code == 201, project.text
    project_id = uuid.UUID(project.json()["id"])
    source = wav_factory("reviewed-interview.wav", duration_s=1)

    async with session_factory() as session:
        media, imported = await media_import.import_media_path(
            session,
            storage,
            project_id=project_id,
            path=source,
            actor="test:bulk",
            settings=settings,
            include_sidecars=False,
        )
    assert media is not None
    assert imported["status"] == "imported"
    source.with_suffix(".srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nReviewed caption\n",
        "utf-8",
    )

    async with session_factory() as session:
        duplicate, conflict_result = await media_import.import_media_path(
            session,
            storage,
            project_id=project_id,
            path=source,
            actor="test:bulk",
            settings=settings,
            include_sidecars=True,
        )
    assert duplicate is None
    assert conflict_result["status"] == "review_required"

    pending = await client.get(
        "/api/v1/media-import-conflicts",
        params={"project_id": str(project_id)},
    )
    assert pending.status_code == 200, pending.text
    exact = pending.json()[0]
    assert exact["source_name"] == source.name
    assert exact["type"] == "exact_duplicate"
    assert set(exact["allowed_resolutions"]) == {
        "keep_existing",
        "attach_sidecars",
    }
    assert "source_path" not in exact
    resolved = await client.post(
        f"/api/v1/media-import-conflicts/{exact['id']}/resolve",
        json={
            "resolution": "attach_sidecars",
            "note": "The new caption belongs to the existing media.",
        },
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["result_media_id"] == str(media.id)

    collision_dir = tmp_path / "collision"
    collision_dir.mkdir()
    collision = collision_dir / source.name
    collision.write_bytes(source.read_bytes() + b"different-content")
    async with session_factory() as session:
        imported_collision, collision_result = await media_import.import_media_path(
            session,
            storage,
            project_id=project_id,
            path=collision,
            actor="test:bulk",
            settings=settings,
            include_sidecars=False,
        )
    assert imported_collision is None
    assert collision_result["conflict_type"] == "filename_collision"
    imported_new = await client.post(
        f"/api/v1/media-import-conflicts/{collision_result['conflict_id']}/resolve",
        json={
            "resolution": "import_new",
            "note": "The byte-different recording is a separate source.",
        },
    )
    assert imported_new.status_code == 200, imported_new.text
    assert imported_new.json()["result_media_id"] not in {
        None,
        str(media.id),
    }

    async with session_factory() as session:
        media_count = await session.scalar(
            sa.select(sa.func.count())
            .select_from(MediaFile)
            .where(MediaFile.project_id == project_id)
        )
        caption_count = await session.scalar(
            sa.select(sa.func.count())
            .select_from(Asset)
            .where(
                Asset.media_file_id == media.id,
                Asset.kind == AssetKind.CAPTION_SOURCE,
            )
        )
    assert media_count == 2
    assert caption_count == 1
