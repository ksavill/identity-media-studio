import io

import httpx
import pytest
import sqlalchemy as sa
from PIL import Image

from studio.db.models import Job, JobStatus, JobType, Lane, ModelProvider, ProviderLifecycle
from studio.jobs import queue as job_queue
from tests.conftest import drain_jobs, make_test_app, requires_db

pytestmark = requires_db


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


def _image(color: tuple[int, int, int]) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (240, 180), color).save(output, "PNG")
    return output.getvalue()


async def _enable_replacement_provider(session_factory):
    async with session_factory() as session:
        provider = (
            (
                await session.execute(
                    sa.select(ModelProvider).where(
                        ModelProvider.capabilities.contains(["replacement"])
                    )
                )
            )
            .scalars()
            .first()
        )
        assert provider is not None
        provider.enabled = True
        provider.lifecycle = ProviderLifecycle.ACTIVE
        await session.commit()
        return provider.id


async def test_face_replacement_emergency_disable_is_admin_audited_and_cancels_jobs(
    api,
    session_factory,
):
    client, _application = api
    provider_id = await _enable_replacement_provider(session_factory)
    async with session_factory() as session:
        job = await job_queue.enqueue(
            session,
            type=JobType.FACE_REPLACEMENT,
            lane=Lane.GPU,
            payload={"emergency_test": True},
        )
        await session.commit()
        job_id = job.id

    disabled = await client.post(
        "/api/v1/face-replacement-emergency-disable",
        json={
            "confirmation": "DISABLE FACE REPLACEMENT",
            "reason": "Operator safety stop during a replacement incident.",
        },
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["disabled_providers"] >= 1
    assert disabled.json()["canceled_jobs"] >= 1
    async with session_factory() as session:
        provider = await session.get(ModelProvider, provider_id)
        job = await session.get(Job, job_id)
        assert provider.lifecycle == ProviderLifecycle.DISABLED
        assert provider.enabled is False
        assert job.status == JobStatus.CANCELED


async def test_face_replacement_runs_directly_and_retains_provenance(
    api,
    session_factory,
    settings,
):
    client, application = api
    await _enable_replacement_provider(session_factory)
    project = await client.post(
        "/api/v1/projects",
        json={"name": "face replacement"},
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]

    media_ids = []
    for name, color in (
        ("source.png", (60, 90, 130)),
        ("target.png", (130, 80, 70)),
    ):
        uploaded = await client.post(
            f"/api/v1/projects/{project_id}/media",
            files={"file": (name, _image(color), "image/png")},
        )
        assert uploaded.status_code == 201, uploaded.text
        media_ids.append(uploaded.json()["id"])
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 2
    )

    naming = await client.put(
        f"/api/v1/projects/{project_id}/face-naming-policy",
        json={"enabled": True},
    )
    assert naming.status_code == 200, naming.text
    for media_id in media_ids:
        queued = await client.post(
            f"/api/v1/media/{media_id}/process",
            json={
                "preset": "analyze_faces",
                "params": {"engine": "stub-face-detection"},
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
        == 2
    )
    crop_ids = []
    for media_id in media_ids:
        faces = await client.get(f"/api/v1/media/{media_id}/faces")
        assert faces.status_code == 200, faces.text
        crop_ids.append(faces.json()[0]["crop_asset_id"])

    identities = []
    for display_name in ("Source Person", "Target Person"):
        created = await client.post(
            "/api/v1/identities",
            json={"display_name": display_name},
        )
        assert created.status_code == 201, created.text
        identities.append(created.json()["id"])
    _, target_identity_id = identities

    observations = []
    region = {
        "x": 48,
        "y": 27,
        "width": 120,
        "height": 120,
        "normalized": {
            "x": 0.2,
            "y": 0.15,
            "width": 0.5,
            "height": 0.6666667,
        },
    }
    for identity_id, media_id, asset_id in zip(
        identities,
        media_ids,
        crop_ids,
        strict=True,
    ):
        observation = await client.post(
            "/api/v1/identity-observations",
            json={
                "identity_id": identity_id,
                "project_id": project_id,
                "media_file_id": media_id,
                "asset_id": asset_id,
                "modality": "photo_face",
                "region": region,
                "quality_score": 0.98,
                "engine_id": "human-annotated",
            },
        )
        assert observation.status_code == 201, observation.text
        observations.append(observation.json())
    target_reference = await client.post(
        f"/api/v1/identities/{target_identity_id}/references",
        json={
            "observation_id": observations[1]["id"],
            "quality_score": 0.98,
            "note": "Target likeness reference",
        },
    )
    assert target_reference.status_code == 201, target_reference.text

    request_body = {
        "source_observation_id": observations[0]["id"],
        "target_identity_id": target_identity_id,
        "target_reference_id": target_reference.json()["id"],
        "parameters": {"style": "photorealistic", "preserve_background": True},
        "use_context": {"channel": "internal_review"},
        "disclosure": "Synthetic face replacement created for internal review only.",
    }
    preview = await client.post("/api/v1/face-replacements/preview", json=request_body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["eligible"] is True
    assert preview.json()["blockers"] == []

    created = await client.post("/api/v1/face-replacements", json=request_body)
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "ready"
    request_id = created.json()["id"]
    execute = await client.post(
        f"/api/v1/face-replacements/{request_id}/execute",
        json={"engine": "stub-face-replacement"},
    )
    assert execute.status_code == 201, execute.text
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )

    completed = await client.get(f"/api/v1/face-replacements/{request_id}")
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "succeeded"
    detail = await client.get(f"/api/v1/media/{media_ids[0]}")
    assert detail.status_code == 200, detail.text
    output = next(
        row
        for row in detail.json()["assets"]
        if row["id"] == completed.json()["output_asset_id"]
    )
    assert output["kind"] == "face_replacement_output"
    assert output["meta"]["synthetic_media"] is True
    assert output["meta"]["disclosure"] == request_body["disclosure"]
    manifest = output["meta"]["manifest"]
    assert manifest["schema"] == "identity-media-studio.face-replacement.v1"
    assert manifest["provider"]["id"] == "stub-face-replacement"
    assert manifest["integrity"]["signature_algorithm"] == "hmac-sha256"
