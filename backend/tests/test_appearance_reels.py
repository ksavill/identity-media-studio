import hashlib
import hmac
import json
import subprocess
import uuid

import httpx
import pytest

from tests.conftest import drain_jobs, make_test_app, requires_db

pytestmark = requires_db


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
            "testsrc2=s=320x180:r=10:d=4",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=4",
            "-shortest",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )


@pytest.fixture
async def api(session_factory):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            yield client, application


async def test_identity_appearance_reel_is_bounded_and_signed(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": f"appearance-reel-{uuid.uuid4()}"},
    )
    project_id = project.json()["id"]
    video = tmp_path / "appearances.mp4"
    _make_video(video, settings.ffmpeg_path)
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        data={"keep_video": "false"},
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
    detail = (await client.get(f"/api/v1/media/{media_id}")).json()
    video_proxy = next(
        asset for asset in detail["assets"] if asset["kind"] == "video_proxy"
    )
    identity = await client.post(
        "/api/v1/identities",
        json={"display_name": "Appearance Reel Subject", "scope": "restricted"},
    )
    identity_id = identity.json()["id"]
    observation_ids = []
    for start_ms, end_ms in ((500, 1_200), (2_500, 3_200)):
        observation = await client.post(
            "/api/v1/identity-observations",
            json={
                "identity_id": identity_id,
                "project_id": project_id,
                "media_file_id": media_id,
                "asset_id": video_proxy["id"],
                "modality": "video_face_track",
                "source_entity_type": "test_appearance_track",
                "source_entity_id": str(uuid.uuid4()),
                "start_ms": start_ms,
                "end_ms": end_ms,
                "region": {
                    "normalized": {
                        "x": 0.2,
                        "y": 0.1,
                        "width": 0.3,
                        "height": 0.5,
                    }
                },
                "quality_score": 0.9,
                "engine_id": "reviewed-tracker",
                "engine_version": "1",
            },
        )
        assert observation.status_code == 201, observation.text
        observation_ids.append(observation.json()["id"])

    requested = await client.post(
        f"/api/v1/identities/{identity_id}/appearance-reel",
        json={
            "project_id": project_id,
            "context_ms": 250,
            "maximum_clips": 10,
            "maximum_clip_ms": 2_000,
            "maximum_total_ms": 10_000,
            "reason": "Casting review",
        },
    )
    assert requested.status_code == 202, requested.text
    assert requested.json()["type"] == "render_appearance_reel"
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )
    reels = await client.get(
        f"/api/v1/identities/{identity_id}/appearance-reels",
        params={"project_id": project_id},
    )
    assert reels.status_code == 200, reels.text
    assert len(reels.json()) == 1
    asset = reels.json()[0]
    assert asset["kind"] == "appearance_reel"
    assert asset["meta"]["clip_count"] == 2
    manifest = asset["meta"]["manifest"]
    assert manifest["schema"] == "identity-media-studio.identity-appearance-reel.v1"
    assert manifest["identity"]["id"] == identity_id
    assert manifest["reason"] == "Casting review"
    assert [row["observation_id"] for row in manifest["sources"]] == observation_ids
    assert [(row["source_start_ms"], row["source_end_ms"]) for row in manifest["sources"]] == [
        (250, 1_450),
        (2_250, 3_450),
    ]
    assert manifest["selection"]["truncated"] is False
    integrity = manifest["integrity"]
    unsigned = {key: value for key, value in manifest.items() if key != "integrity"}
    canonical = json.dumps(
        unsigned,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()
    digest = hashlib.sha256(canonical).hexdigest()
    assert digest == integrity["payload_sha256"]
    assert hmac.compare_digest(
        integrity["signature"],
        hmac.new(
            settings.secret_key.get_secret_value().encode(),
            digest.encode("ascii"),
            hashlib.sha256,
        ).hexdigest(),
    )

    download = await client.get(f"/api/v1/assets/{asset['id']}/download")
    assert download.status_code == 200, download.text
    assert download.headers["content-type"].startswith("video/mp4")
    assert len(download.content) > 1_000
