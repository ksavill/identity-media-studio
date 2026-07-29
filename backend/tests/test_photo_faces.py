import io

import httpx
import pytest
from PIL import Image

from tests.conftest import drain_jobs, make_test_app, requires_db

pytestmark = requires_db


@pytest.fixture
async def api(session_factory, settings):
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


def _png(color: tuple[int, int, int] = (44, 70, 110)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(output, format="PNG")
    return output.getvalue()


async def test_repeated_unknown_faces_are_grouped_by_model_release(
    api,
    session_factory,
    settings,
):
    client, application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": "unknown face grouping"},
    )
    project_id = project.json()["id"]
    naming_policy = await client.put(
        f"/api/v1/projects/{project_id}/face-naming-policy",
        json={
            "enabled": True,
            "minimum_confidence": 0.85,
            "clustering_distance": 0.2,
            "assigned_to": "admin@studio.test",
        },
    )
    assert naming_policy.status_code == 200, naming_policy.text

    media_ids = []
    for index, name in enumerate(("appearance-a.png", "appearance-b.png")):
        uploaded = await client.post(
            f"/api/v1/projects/{project_id}/media",
            files={
                "file": (
                    name,
                    _png((44 + index, 70, 110)),
                    "image/png",
                )
            },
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

    clusters = await client.get(f"/api/v1/projects/{project_id}/face-clusters")
    assert clusters.status_code == 200, clusters.text
    assert len(clusters.json()) == 1
    cluster = clusters.json()[0]
    assert cluster["member_count"] == 2
    assert {row["media_file_id"] for row in cluster["members"]} == set(media_ids)
    assert cluster["model_id"] == "stub-face-detection"
    assert cluster["model_version"] == "1"
