"""PostgreSQL API/job coverage for voice-conversion batches."""

import httpx
import pytest

from studio.db.models import (
    VoiceProfile,
    VoiceProfileStatus,
)
from tests.conftest import drain_jobs, make_test_app, make_wav, requires_db

pytestmark = requires_db


@pytest.fixture
async def batch_api(session_factory):
    async with session_factory() as session:
        session.add(
            VoiceProfile(
                name="Batch target voice",
                description="batch integration profile",
                status=VoiceProfileStatus.READY,
                engine_id="stub-vc",
                artifacts={},
                reference_asset_ids=[],
            )
        )
        await session.commit()
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            yield client, application


async def _drain(application, session_factory, settings):
    return await drain_jobs(
        session_factory,
        application.state.storage,
        application.state.engines,
        settings,
    )


async def test_batch_preflight_render_manifest_and_cancel(
    batch_api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = batch_api
    project = await client.post("/api/v1/projects", json={"name": "Batch project"})
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]

    media_ids = []
    for index in range(2):
        # Distinct content per file so content-addressed dedup does not reject the second.
        wav = make_wav(tmp_path / f"batch-{index}.wav", duration_s=6, freq=220 + index * 40)
        uploaded = await client.post(
            f"/api/v1/projects/{project_id}/media",
            files={"file": (wav.name, wav.read_bytes(), "audio/wav")},
        )
        assert uploaded.status_code == 201, uploaded.text
        media_ids.append(uploaded.json()["id"])
    assert await _drain(application, session_factory, settings) == 2

    for media_id in media_ids:
        queued = await client.post(
            f"/api/v1/media/{media_id}/process",
            json={"preset": "diarize", "params": {"engine": "stub-diarization"}},
        )
        assert queued.status_code == 201, queued.text
    assert await _drain(application, session_factory, settings) == 2

    speakers = (
        await client.get(f"/api/v1/projects/{project_id}/speakers")
    ).json()
    profiles = (await client.get("/api/v1/voice-profiles")).json()
    profile_id = next(
        row["id"] for row in profiles if row["name"] == "Batch target voice"
    )
    items = []
    for media_id in media_ids:
        speaker = next(
            row for row in speakers if row["media_file_id"] == media_id
        )
        items.append(
            {
                "media_file_id": media_id,
                "target_speaker_id": speaker["id"],
                "voice_profile_id": profile_id,
            }
        )
    request = {
        "project_id": project_id,
        "name": "Two-file batch",
        "items": items,
        "params": {
            "pitch_shift_semitones": -2,
            "overlap_policy": "skip",
        },
    }
    preflight = await client.post("/api/v1/render-batches/preflight", json=request)
    assert preflight.status_code == 200, preflight.text
    assert preflight.json()["ready"] is True
    assert preflight.json()["item_count"] == 2
    assert len(preflight.json()["input_hash"]) == 64

    without_preflight_hash = await client.post(
        "/api/v1/render-batches",
        json=request,
    )
    assert without_preflight_hash.status_code == 409
    assert (
        without_preflight_hash.json()["detail"]["code"]
        == "render_batch_preflight_required"
    )

    create_request = {
        **request,
        "expected_input_hash": preflight.json()["input_hash"],
    }
    created = await client.post("/api/v1/render-batches", json=create_request)
    assert created.status_code == 201, created.text
    batch_id = created.json()["id"]
    assert created.json()["input_hash"] == preflight.json()["input_hash"]
    assert created.json()["aggregate"]["pending"] == 2
    assert all(item["job_id"] for item in created.json()["items"])

    assert await _drain(application, session_factory, settings) == 2
    complete = await client.get(f"/api/v1/render-batches/{batch_id}")
    assert complete.status_code == 200
    assert complete.json()["aggregate"]["status"] == "succeeded"
    assert complete.json()["aggregate"]["succeeded"] == 2
    assert all(item["output_asset_id"] for item in complete.json()["items"])
    first_output_id = complete.json()["items"][0]["output_asset_id"]
    output = await client.get(f"/api/v1/assets/{first_output_id}/download")
    assert output.status_code == 200, output.text
    assert output.headers["x-studio-synthetic-audio"] == "true"
    detection = await client.get(
        f"/api/v1/assets/{first_output_id}/detect-synthetic-audio"
    )
    assert detection.status_code == 200, detection.text
    assert detection.json()["status"] == "verified"

    manifest = await client.get(f"/api/v1/render-batches/{batch_id}/manifest")
    assert manifest.status_code == 200
    assert manifest.json()["schema"] == "identity-media-studio.render-batch.v1"
    assert all(item["output"]["sha256"] for item in manifest.json()["items"])

    canceled_request = {**request, "name": "Canceled batch"}
    canceled_preflight = await client.post(
        "/api/v1/render-batches/preflight",
        json=canceled_request,
    )
    assert canceled_preflight.status_code == 200
    canceled = await client.post(
        "/api/v1/render-batches",
        json={
            **canceled_request,
            "expected_input_hash": canceled_preflight.json()["input_hash"],
        },
    )
    assert canceled.status_code == 201, canceled.text
    canceled_id = canceled.json()["id"]
    cancellation = await client.post(
        f"/api/v1/render-batches/{canceled_id}/cancel"
    )
    assert cancellation.status_code == 200
    assert cancellation.json()["aggregate"]["status"] == "canceled"
    assert cancellation.json()["aggregate"]["canceled"] == 2
