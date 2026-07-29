import asyncio
import subprocess
import time
import uuid

import httpx
import pytest
import sqlalchemy as sa

from studio.api.routes import media as media_routes
from studio.db.models import Asset, AssetKind, MediaFile, MediaKind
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


def _make_image(path, ffmpeg_path: str) -> None:
    subprocess.run(
        [
            ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=32x24",
            "-frames:v",
            "1",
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
    detail = response.json()
    assert detail["kind"] == "compound"
    assert detail["mime_type"] == "video/mp4"
    assert {stream["type"] for stream in detail["streams"]} == {"audio", "video"}
    assert {"proxy", "thumbnail", "keyframe", "waveform"} <= {
        rendition["role"] for rendition in detail["renditions"]
    }
    kinds = {asset["kind"] for asset in detail["assets"]}
    assert {
        "master_wav",
        "proxy_wav",
        "peaks",
        "video_proxy",
        "hls_playlist",
        "poster_frame",
        "filmstrip",
        "video_thumbnail",
        "keyframe_index",
        "scene_index",
    } <= kinds
    assert ("source" in kinds) is source_retained
    assert application.state.storage.exists(source_uri) is source_retained
    scene_asset = next(asset for asset in detail["assets"] if asset["kind"] == "scene_index")
    scene_index = await client.get(f"/api/v1/assets/{scene_asset['id']}/download?inline=true")
    assert scene_index.status_code == 200, scene_index.text
    assert scene_index.json()["schema"] == "identity-media-studio.video-scenes.v1"
    assert scene_index.json()["source_sha256"] == detail["sha256"]
    assert scene_index.json()["entries"][0]["start_ms"] == 0
    thumbnails = sorted(
        (asset for asset in detail["assets"] if asset["kind"] == "video_thumbnail"),
        key=lambda asset: asset["meta"]["index"],
    )
    assert len(thumbnails) == 6
    assert [asset["meta"]["index"] for asset in thumbnails] == list(range(6))
    assert {asset["meta"]["set_id"] for asset in thumbnails} == {
        thumbnails[0]["meta"]["set_id"]
    }
    assert thumbnails[0]["meta"]["at_ms"] == 0
    assert 700 <= thumbnails[-1]["meta"]["at_ms"] <= 1000
    assert all(asset["meta"]["metadata_stripped"] for asset in thumbnails)
    thumbnail = await client.get(
        f"/api/v1/assets/{thumbnails[2]['id']}/download?inline=true"
    )
    assert thumbnail.status_code == 200, thumbnail.text
    assert thumbnail.headers["content-type"].startswith("image/jpeg")
    hls_master = next(
        asset
        for asset in detail["assets"]
        if asset["kind"] == "hls_playlist" and asset["meta"]["playlist_type"] == "master"
    )
    master_playlist = await client.get(f"/api/v1/assets/{hls_master['id']}/download?inline=true")
    assert master_playlist.status_code == 200, master_playlist.text
    assert master_playlist.headers["content-type"].startswith("application/vnd.apple.mpegurl")
    variant_url = next(
        line for line in master_playlist.text.splitlines() if line.startswith("/api/")
    )
    variant_playlist = await client.get(variant_url)
    assert variant_playlist.status_code == 200, variant_playlist.text
    segment_url = next(
        line for line in variant_playlist.text.splitlines() if line.startswith("/api/")
    )
    segment = await client.get(segment_url)
    assert segment.status_code == 200, segment.text
    assert segment.headers["content-type"].startswith("video/mp2t")
    assert segment.content

    async with session_factory() as session:
        media = await session.get(MediaFile, media_id)
        assert media.probe["studio"] == {
            "has_video": True,
            "source_retained": source_retained,
        }


async def test_video_face_tracks_use_cross_modal_identity_matching(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    video = tmp_path / "face-track.mp4"
    _make_video(video, settings.ffmpeg_path)
    project = await client.post(
        "/api/v1/projects",
        json={"name": "video identity review"},
    )
    project_id = project.json()["id"]
    policy = await client.put(
        f"/api/v1/projects/{project_id}/face-naming-policy",
        json={
            "enabled": True,
            "minimum_confidence": 0.85,
        },
    )
    assert policy.status_code == 200, policy.text
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        data={"keep_video": "true"},
        files={"file": (video.name, video.read_bytes(), "video/mp4")},
    )
    assert uploaded.status_code == 201, uploaded.text
    media_id = uploaded.json()["id"]
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )

    identity = await client.post(
        "/api/v1/identities",
        json={"display_name": "Cross-modal Person"},
    )
    identity_id = identity.json()["id"]
    reference_observation = await client.post(
        "/api/v1/identity-observations",
        json={
            "identity_id": identity_id,
            "project_id": project_id,
            "modality": "photo_face",
            "quality_score": 0.99,
            "engine_id": "human-reference",
        },
    )
    observation_id = reference_observation.json()["id"]
    embedded = await client.post(
        f"/api/v1/identity-observations/{observation_id}/embeddings",
        json={
            "model_id": "stub-face-detection",
            "model_version": "1",
            "vector": [1, 0, 0, 0],
            "normalized": True,
        },
    )
    assert embedded.status_code == 201, embedded.text
    reference = await client.post(
        f"/api/v1/identities/{identity_id}/references",
        json={
            "observation_id": observation_id,
            "quality_score": 0.99,
            "note": "Photo reference for cross-modal matching",
        },
    )
    assert reference.status_code == 201, reference.text

    queued = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={
            "preset": "analyze_video_faces",
            "params": {"engine": "stub-face-tracking"},
        },
    )
    assert queued.status_code == 201, queued.text
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )
    faces = await client.get(f"/api/v1/media/{media_id}/faces")
    assert faces.status_code == 200, faces.text
    assert len(faces.json()) == 1
    track = faces.json()[0]
    assert track["observation"]["modality"] == "video_face_track"
    assert track["observation"]["start_ms"] == 0
    assert track["observation"]["end_ms"] == 1000
    assert track["assigned_identity_id"] == identity_id
    assert track["suggestions"][0]["candidate_identity_id"] == identity_id
    assert track["suggestions"][0]["status"] == "applied"
    redaction = await client.post(
        f"/api/v1/media/{media_id}/video-redact",
        json={
            "observation_ids": [track["observation"]["id"]],
            "mode": "black",
            "reason": "Privacy-safe review copy",
        },
    )
    assert redaction.status_code == 201, redaction.text
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )
    detail = (await client.get(f"/api/v1/media/{media_id}")).json()
    assert any(row["kind"] == "video_analysis" for row in detail["assets"])
    video_redaction = next(row for row in detail["assets"] if row["kind"] == "video_redaction")
    assert (
        video_redaction["meta"]["manifest"]["schema"] == "identity-media-studio.video-redaction.v1"
    )
    assert video_redaction["meta"]["manifest"]["identity_ids"] == [identity_id]
    downloaded = await client.get(f"/api/v1/assets/{video_redaction['id']}/download")
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.headers["content-type"].startswith("video/mp4")


async def test_video_face_tracking_runs_anonymously_without_naming_policy(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    video = tmp_path / "anonymous-face-track.mp4"
    _make_video(video, settings.ffmpeg_path)
    project = await client.post(
        "/api/v1/projects",
        json={"name": "anonymous video face review"},
    )
    project_id = project.json()["id"]
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        data={"keep_video": "true"},
        files={"file": (video.name, video.read_bytes(), "video/mp4")},
    )
    assert uploaded.status_code == 201, uploaded.text
    media_id = uploaded.json()["id"]
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )

    queued = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={
            "preset": "analyze_video_faces",
            "params": {"engine": "stub-face-tracking"},
        },
    )
    assert queued.status_code == 201, queued.text
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )

    faces = await client.get(f"/api/v1/media/{media_id}/faces")
    assert faces.status_code == 200, faces.text
    assert len(faces.json()) == 1
    assert faces.json()[0]["assigned_identity_id"] is None
    assert faces.json()[0]["suggestions"] == []
    detail = (await client.get(f"/api/v1/media/{media_id}")).json()
    analysis = next(row for row in detail["assets"] if row["kind"] == "video_analysis")
    assert analysis["meta"]["automatic_naming_enabled"] is False
    exported_json = await client.get(
        f"/api/v1/media/{media_id}/face-tracks/export",
        params={"format": "json"},
    )
    assert exported_json.status_code == 200, exported_json.text
    assert exported_json.json()["schema"] == "identity-media-studio.video-face-tracks.v1"
    assert exported_json.json()["track_count"] == 1
    assert exported_json.json()["sample_count"] >= 1
    exported_csv = await client.get(
        f"/api/v1/media/{media_id}/face-tracks/export",
        params={"format": "csv"},
    )
    assert exported_csv.status_code == 200, exported_csv.text
    assert exported_csv.headers["content-type"].startswith("text/csv")
    assert "observation_id,identity_id,identity_display_name" in exported_csv.text


async def test_general_media_metadata_duplicates_and_collections(api, session_factory):
    client, _ = api
    first_project = await client.post("/api/v1/projects", json={"name": "general-media-one"})
    second_project = await client.post("/api/v1/projects", json={"name": "general-media-two"})
    async with session_factory() as session:
        first = MediaFile(
            project_id=uuid.UUID(first_project.json()["id"]),
            display_name="portrait.jpg",
            original_filename="IMG_0001.JPG",
            kind=MediaKind.IMAGE,
            mime_type="image/jpeg",
            sha256="d" * 64,
            size_bytes=100,
        )
        duplicate = MediaFile(
            project_id=uuid.UUID(second_project.json()["id"]),
            display_name="portrait-copy.jpg",
            original_filename="portrait-copy.jpg",
            kind=MediaKind.IMAGE,
            mime_type="image/jpeg",
            sha256="d" * 64,
            size_bytes=100,
        )
        session.add_all([first, duplicate])
        await session.commit()
        first_id = first.id
        duplicate_id = duplicate.id

    patched = await client.patch(
        f"/api/v1/media/{first_id}",
        json={
            "tags": ["portrait", "portfolio", "portrait"],
            "favorite": True,
            "external_ids": {"dam": "asset-42"},
            "privacy_mode": "strip_sensitive",
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["tags"] == ["portrait", "portfolio"]
    assert patched.json()["favorite"] is True
    assert patched.json()["external_ids"] == {"dam": "asset-42"}
    hidden_duplicates = await client.get(f"/api/v1/media/{first_id}/duplicates")
    assert hidden_duplicates.status_code == 200, hidden_duplicates.text
    assert hidden_duplicates.json() == []
    visibility = await client.put(
        f"/api/v1/projects/{second_project.json()['id']}/deduplication",
        json={"visibility": "workspace"},
    )
    assert visibility.status_code == 200, visibility.text
    duplicates = await client.get(f"/api/v1/media/{first_id}/duplicates")
    assert duplicates.status_code == 200, duplicates.text
    assert [row["media"]["id"] for row in duplicates.json()] == [str(duplicate_id)]
    assert duplicates.json()[0]["visibility"] == "workspace"

    created = await client.post(
        "/api/v1/media-collections",
        json={
            "project_id": first_project.json()["id"],
            "name": "Portfolio selects",
            "description": "Curated favorites",
        },
    )
    assert created.status_code == 201, created.text
    collection_id = created.json()["id"]
    added = await client.post(
        f"/api/v1/media-collections/{collection_id}/items",
        json={"media_file_id": str(first_id)},
    )
    assert added.status_code == 200, added.text
    assert added.json()["item_count"] == 1
    items = await client.get(f"/api/v1/media-collections/{collection_id}/items")
    assert items.status_code == 200, items.text
    assert items.json()[0]["id"] == str(first_id)
    contact_sheet = await client.get(f"/api/v1/media-collections/{collection_id}/contact-sheet")
    assert contact_sheet.status_code == 200, contact_sheet.text
    assert contact_sheet.json()["collection"]["item_count"] == 1
    assert contact_sheet.json()["items"] == [{"media": items.json()[0], "preview_asset_id": None}]
    removed = await client.delete(f"/api/v1/media-collections/{collection_id}/items/{first_id}")
    assert removed.status_code == 204


async def test_image_ingest_catalogs_visual_stream_without_audio_derivatives(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    image = tmp_path / "still.png"
    _make_image(image, settings.ffmpeg_path)
    project = await client.post("/api/v1/projects", json={"name": "general-image-ingest"})
    uploaded = await client.post(
        f"/api/v1/projects/{project.json()['id']}/media",
        data={"privacy_mode": "strip_sensitive"},
        files={"file": (image.name, image.read_bytes(), "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    media_id = uploaded.json()["id"]
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )
    detail = await client.get(f"/api/v1/media/{media_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["kind"] == "image"
    assert detail.json()["status"] == "ready"
    assert detail.json()["privacy_mode"] == "strip_sensitive"
    assert {stream["type"] for stream in detail.json()["streams"]} == {"video"}
    assert {asset["kind"] for asset in detail.json()["assets"]} == {
        "source",
        "photo_preview",
        "thumbnail",
    }
    assert detail.json()["renditions"][0]["role"] == "original"


async def test_sidecar_metadata_and_caption_survive_ingest(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    image = tmp_path / "sidecar-photo.png"
    _make_image(image, settings.ffmpeg_path)
    project = await client.post(
        "/api/v1/projects",
        json={"name": f"sidecars-{uuid.uuid4().hex}"},
    )
    project_id = project.json()["id"]
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        data={"privacy_mode": "strip_sensitive"},
        files={"file": (image.name, image.read_bytes(), "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    media_id = uploaded.json()["id"]

    metadata = await client.post(
        f"/api/v1/media/{media_id}/sidecars",
        files={
            "file": (
                "sidecar-photo.json",
                b'{"title":"Launch","gps":{"lat":1,"lon":2},"camera":"A"}',
                "application/json",
            )
        },
    )
    assert metadata.status_code == 201, metadata.text
    assert metadata.json()["kind"] == "metadata_sidecar"
    caption = await client.post(
        f"/api/v1/media/{media_id}/sidecars",
        files={
            "file": (
                "sidecar-photo.en.srt",
                b"1\n00:00:00,000 --> 00:00:01,000\nHello\n",
                "application/x-subrip",
            )
        },
    )
    assert caption.status_code == 201, caption.text
    assert caption.json()["kind"] == "caption_source"

    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )
    detail_response = await client.get(f"/api/v1/media/{media_id}")
    assert detail_response.status_code == 200
    detail = detail_response.json()
    imported = detail["source_metadata"]["sidecars"]["sidecar-photo.json"]
    assert imported["title"] == "Launch"
    assert "gps" not in imported
    streams = {
        (stream["type"], stream["codec"], stream["language"]) for stream in detail["streams"]
    }
    assert ("caption", "srt", "en") in streams
    assert ("video", "png", None) in streams
    assert {
        "source",
        "caption_source",
        "metadata_sidecar",
        "photo_preview",
        "thumbnail",
    } == {asset["kind"] for asset in detail["assets"]}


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
    complete_task = asyncio.create_task(client.post(f"/api/v1/media/uploads/{upload_id}/complete"))
    await asyncio.sleep(0.02)
    assert not complete_task.done()
    assert (await client.get("/api/v1/health")).status_code == 200
    completed = await complete_task
    assert completed.status_code == 201, completed.text
    assert completed.json()["display_name"] == "long-session.mp4"
    assert completed.json()["size_bytes"] == len(payload)
    assert (await client.get(f"/api/v1/media/uploads/{upload_id}")).status_code == 404


async def test_resumable_upload_session_is_bound_to_its_creator(api):
    client, application = api
    project = await client.post("/api/v1/projects", json={"name": "owned-upload"})
    created_user = await client.post(
        "/api/v1/auth/users",
        json={
            "email": "other-uploader@example.com",
            "password": "temporary-password",
            "role": "member",
            "must_change_password": False,
        },
    )
    assert created_user.status_code == 201
    upload = await client.post(
        f"/api/v1/projects/{project.json()['id']}/media/uploads",
        json={
            "display_name": "private.wav",
            "filename": "private.wav",
            "content_type": "audio/wav",
            "size_bytes": 4,
            "source_size_bytes": 4,
        },
    )
    assert upload.status_code == 201, upload.text
    upload_path = f"/api/v1/media/uploads/{upload.json()['id']}"

    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as other:
        login = await other.post(
            "/api/v1/auth/login",
            json={
                "email": "other-uploader@example.com",
                "password": "temporary-password",
            },
        )
        assert login.status_code == 200
        assert (await other.get(upload_path)).status_code == 404
        assert (await other.put(f"{upload_path}?offset=0", content=b"1234")).status_code == 404
        assert (await other.delete(upload_path)).status_code == 404

    assert (await client.delete(upload_path)).status_code == 204
