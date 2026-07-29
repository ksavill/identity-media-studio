import json
import uuid

import httpx

from identity_media_studio import AsyncStudioClient, StudioAPIError, StudioClient


def test_sync_sdk_auth_idempotency_and_error_contract():
    project_id = uuid.uuid4()
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.headers["authorization"] == "Bearer studio_pat_sdk"
        assert request.headers["user-agent"].startswith("identity-media-studio-python/")
        if request.url.path.endswith("/projects"):
            assert request.headers["idempotency-key"] == "stable-sdk-key"
            assert json.loads(request.content)["name"] == "Campaign"
            return httpx.Response(201, json={"id": str(project_id), "name": "Campaign"})
        return httpx.Response(
            403,
            headers={"X-Request-Id": "request-123"},
            json={"detail": "API token requires scope automation:write"},
        )

    with StudioClient(
        "https://studio.example",
        "studio_pat_sdk",
        transport=httpx.MockTransport(handler),
    ) as client:
        created = client.create_project(
            "Campaign",
            idempotency_key="stable-sdk-key",
        )
        assert created["id"] == str(project_id)
        try:
            client.run_workflow_recipe(uuid.uuid4())
        except StudioAPIError as exc:
            assert exc.status_code == 403
            assert exc.request_id == "request-123"
            assert "automation:write" in str(exc)
            assert "studio_pat_sdk" not in str(exc)
        else:
            raise AssertionError("expected StudioAPIError")
    assert len(calls) == 2


async def test_async_sdk_waits_for_terminal_job():
    job_id = uuid.uuid4()
    statuses = iter(("running", "succeeded"))

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/api/v1/jobs/{job_id}"
        return httpx.Response(200, json={"id": str(job_id), "status": next(statuses)})

    async with AsyncStudioClient(
        "https://studio.example/",
        "studio_pat_async",
        transport=httpx.MockTransport(handler),
    ) as client:
        job = await client.wait_for_job(job_id, timeout=1, poll_interval=0.01)
    assert job["status"] == "succeeded"


def test_sync_sdk_external_identity_binding_and_resolution():
    identity_id = uuid.uuid4()
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "POST":
            body = json.loads(request.content)
            assert body["system"] == "casting"
            assert body["namespace"] == "north-america"
            assert request.headers["idempotency-key"] == "external-id-42"
            return httpx.Response(201, json={"id": "binding-1", **body})
        assert request.url.params["value"] == "TALENT-0042"
        return httpx.Response(200, json={"id": str(identity_id)})

    with StudioClient(
        "https://studio.example",
        "studio_pat_sdk",
        transport=httpx.MockTransport(handler),
    ) as client:
        client.add_external_identity_id(
            identity_id,
            system="casting",
            namespace="north-america",
            value="TALENT-0042",
            idempotency_key="external-id-42",
        )
        resolved = client.resolve_external_identity_id(
            "casting",
            "TALENT-0042",
            namespace="north-america",
        )
    assert resolved["id"] == str(identity_id)
    assert requests[1].url.path == "/api/v1/identity-external-ids/resolve"
