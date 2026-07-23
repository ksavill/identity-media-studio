import asyncio
import subprocess
import time
import uuid

import httpx
import pytest
import sqlalchemy as sa

from studio.api.routes import media as media_routes
from studio.db.models import Asset, AssetKind, MediaFile
from tests.conftest import drain_jobs, make_test_app, requires_db

pytestmark = requires_db


@pytest.fixture
async def api(session_factory):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text
            yield client, application


def _make_video(path, ffmpeg_path: str) -> None:
    subprocess.run(
        [
            ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x90:r=10:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=16000:duration=1",
            "-shortest",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )


@pytest.mark.parametrize(("keep_video", "source_retained"), [(False, False), (True, True)])
async def test_video_source_retention(
    api,
    session_factory,
    settings,
    tmp_path,
    keep_video,
    source_retained,
):
    client, application = api
    video = tmp_path / "sample.mp4"
    _make_video(video, settings.ffmpeg_path)

    response = await client.post(
        "/api/v1/projects",
        json={"name": f"video-retention-{keep_video}"},
    )
    project_id = response.json()["id"]
    response = await client.post(
        f"/api/v1/projects/{project_id}/media",
        data={"keep_video": str(keep_video).lower()},
        files={"file": (video.name, video.read_bytes(), "video/mp4")},
    )
    assert response.status_code == 201, response.text
    media_id = uuid.UUID(response.json()["id"])

    async with session_factory() as session:
        source = await session.scalar(
            sa.select(Asset).where(
                Asset.media_file_id == media_id,
                Asset.kind == AssetKind.SOURCE,
            )
        )
        source_uri = source.uri
    assert application.state.storage.exists(source_uri)

    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )

    response = await client.get(f"/api/v1/media/{media_id}")
    assert response.status_code == 200, response.text
    kinds = {asset["kind"] for asset in response.json()["assets"]}
    assert {"master_wav", "proxy_wav", "peaks"} <= kinds
    assert ("source" in kinds) is source_retained
    assert application.state.storage.exists(source_uri) is source_retained

    async with session_factory() as session:
        media = await session.get(MediaFile, media_id)
        assert media.probe["studio"] == {
            "has_video": True,
            "source_retained": source_retained,
        }


async def test_resumable_upload_survives_chunk_boundaries(api, monkeypatch):
    client, _ = api
    project = await client.post("/api/v1/projects", json={"name": "resumable-upload"})
    project_id = project.json()["id"]
    payload = b"resumable-audio-payload"

    created = await client.post(
        f"/api/v1/projects/{project_id}/media/uploads",
        json={
            "display_name": "long-session.mp4",
            "filename": "long-session.audio.webm",
            "content_type": "audio/webm",
            "size_bytes": len(payload),
            "source_size_bytes": 9_000_000_000,
            "client_audio_extracted": True,
        },
    )
    assert created.status_code == 201, created.text
    upload_id = created.json()["id"]

    first = await client.put(
        f"/api/v1/media/uploads/{upload_id}?offset=0",
        content=payload[:7],
        headers={"Content-Type": "application/octet-stream"},
    )
    assert first.status_code == 200, first.text
    assert first.json()["uploaded_bytes"] == 7

    status = await client.get(f"/api/v1/media/uploads/{upload_id}")
    assert status.json()["uploaded_bytes"] == 7
    wrong_offset = await client.put(
        f"/api/v1/media/uploads/{upload_id}?offset=0",
        content=payload[7:],
    )
    assert wrong_offset.status_code == 409

    second = await client.put(
        f"/api/v1/media/uploads/{upload_id}?offset=7",
        content=payload[7:],
    )
    assert second.status_code == 200, second.text
    original_sha256_file = media_routes.sha256_file

    def slow_sha256_file(path):
        time.sleep(0.15)
        return original_sha256_file(path)

    monkeypatch.setattr(media_routes, "sha256_file", slow_sha256_file)
    complete_task = asyncio.create_task(
        client.post(f"/api/v1/media/uploads/{upload_id}/complete")
    )
    await asyncio.sleep(0.02)
    assert not complete_task.done()
    assert (await client.get("/api/v1/health")).status_code == 200
    completed = await complete_task
    assert completed.status_code == 201, completed.text
    assert completed.json()["display_name"] == "long-session.mp4"
    assert completed.json()["size_bytes"] == len(payload)
    assert (await client.get(f"/api/v1/media/uploads/{upload_id}")).status_code == 404
