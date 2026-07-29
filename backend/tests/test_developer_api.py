import httpx

from studio.db.models import MediaFile, MediaStatus
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


async def test_api_token_lifecycle_rest_and_mcp(session_factory):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as admin:
            login = await admin.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text
            idempotency_headers = {"Idempotency-Key": "project-create-test-0001"}
            first_project = await admin.post(
                "/api/v1/projects",
                json={"name": "Idempotent project"},
                headers=idempotency_headers,
            )
            assert first_project.status_code == 201, first_project.text
            replayed_project = await admin.post(
                "/api/v1/projects",
                json={"name": "Idempotent project"},
                headers=idempotency_headers,
            )
            assert replayed_project.status_code == 201, replayed_project.text
            assert replayed_project.json()["id"] == first_project.json()["id"]
            assert replayed_project.headers["idempotency-replayed"] == "true"
            projects_after_replay = await admin.get("/api/v1/projects")
            assert (
                sum(row["id"] == first_project.json()["id"] for row in projects_after_replay.json())
                == 1
            )
            changed_input = await admin.post(
                "/api/v1/projects",
                json={"name": "Different payload"},
                headers=idempotency_headers,
            )
            assert changed_input.status_code == 409, changed_input.text
            assert "different input" in changed_input.text
            created = await admin.post(
                "/api/v1/developer/tokens",
                json={
                    "name": "test agent",
                    "scopes": [
                        "projects:read",
                        "projects:write",
                        "processing:write",
                    ],
                },
            )
            assert created.status_code == 201, created.text
            token = created.json()["token"]
            token_id = created.json()["id"]
            assert token.startswith("studio_pat_")
            assert token not in (await admin.get("/api/v1/developer/tokens")).text

            headers = {"Authorization": f"Bearer {token}"}
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test", headers=headers
            ) as agent:
                assert (await agent.get("/api/v1/projects")).status_code == 200
                assert (await agent.get("/api/v1/settings")).status_code == 403
                initialized = await agent.post(
                    "/mcp",
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {"protocolVersion": "2025-06-18", "capabilities": {}},
                    },
                )
                assert initialized.status_code == 200, initialized.text
                assert initialized.json()["result"]["serverInfo"]["name"] == "Studio V4"
                tools = await agent.post(
                    "/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
                )
                names = {tool["name"] for tool in tools.json()["result"]["tools"]}
                assert {"list_projects", "create_project", "update_project"} <= names
                called = await agent.post(
                    "/mcp",
                    json={
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "create_project",
                            "arguments": {"name": "Created by MCP", "description": "agent"},
                        },
                    },
                )
                assert called.status_code == 200, called.text
                assert called.json()["result"]["isError"] is False
                projects = await agent.get("/api/v1/projects")
                assert any(row["name"] == "Created by MCP" for row in projects.json())

            assert (await admin.delete(f"/api/v1/developer/tokens/{token_id}")).status_code == 204
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test", headers=headers
            ) as revoked:
                assert (await revoked.get("/api/v1/projects")).status_code == 401

            service_account = await admin.post(
                "/api/v1/developer/service-accounts",
                json={
                    "name": "Read-only archive indexer",
                    "slug": "archive-indexer",
                    "description": "Non-human project inventory principal.",
                    "role": "member",
                },
            )
            assert service_account.status_code == 201, service_account.text
            service_id = service_account.json()["id"]
            service_token = await admin.post(
                "/api/v1/developer/tokens",
                json={
                    "name": "archive inventory token",
                    "service_account_id": service_id,
                    "scopes": ["projects:read"],
                },
            )
            assert service_token.status_code == 201, service_token.text
            assert service_token.json()["created_by_id"] is None
            assert service_token.json()["service_account_id"] == service_id
            service_headers = {"Authorization": f"Bearer {service_token.json()['token']}"}
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
                headers=service_headers,
            ) as service:
                assert (await service.get("/api/v1/projects")).status_code == 200
                denied_write = await service.post(
                    "/api/v1/projects",
                    json={"name": "must not be created"},
                )
                assert denied_write.status_code == 403
                assert "projects:write" in denied_write.text
            disabled = await admin.patch(
                f"/api/v1/developer/service-accounts/{service_id}",
                json={"is_active": False},
            )
            assert disabled.status_code == 200, disabled.text
            assert disabled.json()["is_active"] is False
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
                headers=service_headers,
            ) as disabled_service:
                assert (await disabled_service.get("/api/v1/projects")).status_code == 401


async def test_openai_diarization_setting_changes_pipeline_job(session_factory):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            project = await client.post("/api/v1/projects", json={"name": "provider test"})
            project_id = project.json()["id"]
            pipeline = await client.put(
                f"/api/v1/projects/{project_id}/pipeline",
                json={
                    "isolate_vocals": False,
                    "detect_overlaps": True,
                    "transcribe": True,
                    "speaker_count": None,
                    "language": None,
                },
            )
            assert pipeline.status_code == 200
            async with session_factory() as session:
                media = MediaFile(
                    project_id=project_id,
                    display_name="ready.wav",
                    sha256="1" * 64,
                    size_bytes=1,
                    status=MediaStatus.READY,
                )
                session.add(media)
                await session.commit()
                media_id = media.id
            setting = await client.put(
                "/api/v1/settings",
                json={"key": "processing.diarization_provider", "value": "openai"},
            )
            assert setting.status_code == 200
            queued = await client.post(
                f"/api/v1/media/{media_id}/process",
                json={"preset": "run_pipeline", "params": {}},
            )
            assert queued.status_code == 201, queued.text
            assert queued.json()["type"] == "diarize_transcribe"
