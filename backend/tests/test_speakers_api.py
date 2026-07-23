import httpx

from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


async def test_create_empty_project_speaker(session_factory):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text

            project = await client.post("/api/v1/projects", json={"name": "manual-speakers"})
            assert project.status_code == 201, project.text
            project_id = project.json()["id"]

            created = await client.post(
                f"/api/v1/projects/{project_id}/speakers",
                json={"label": "Host", "notes": "Created before diarization"},
            )
            assert created.status_code == 201, created.text
            assert created.json()["label"] == "Host"
            assert created.json()["color"]

            speakers = await client.get(f"/api/v1/projects/{project_id}/speakers")
            assert [speaker["label"] for speaker in speakers.json()] == ["Host"]

            duplicate = await client.post(
                f"/api/v1/projects/{project_id}/speakers",
                json={"label": "Host"},
            )
            assert duplicate.status_code == 409

            blank = await client.post(
                f"/api/v1/projects/{project_id}/speakers",
                json={"label": "   "},
            )
            assert blank.status_code == 422
