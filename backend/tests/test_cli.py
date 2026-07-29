import json
import uuid

import httpx

from studio.tools.cli import _parser, execute


async def test_cli_lists_projects_with_bearer_token():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/api/v1/projects"
        assert request.headers["authorization"] == "Bearer studio_pat_test"
        return httpx.Response(200, json=[{"id": str(uuid.uuid4()), "name": "Archive"}])

    args = _parser().parse_args(["--token", "studio_pat_test", "projects", "list"])
    payload = await execute(args, transport=httpx.MockTransport(handler))
    assert payload[0]["name"] == "Archive"


async def test_cli_mutation_sends_idempotency_key_and_json():
    project_id = uuid.uuid4()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["idempotency-key"] == "stable-project-create"
        assert json.loads(request.content) == {
            "name": "Campaign",
            "description": "Identity-safe media",
        }
        return httpx.Response(
            201,
            json={"id": str(project_id), "name": "Campaign"},
        )

    args = _parser().parse_args(
        [
            "--token",
            "studio_pat_test",
            "projects",
            "create",
            "--name",
            "Campaign",
            "--description",
            "Identity-safe media",
            "--idempotency-key",
            "stable-project-create",
        ]
    )
    payload = await execute(args, transport=httpx.MockTransport(handler))
    assert payload["id"] == str(project_id)


async def test_cli_surfaces_safe_api_error():
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"detail": "API token requires scope media:read"})

    args = _parser().parse_args(
        [
            "--token",
            "studio_pat_test",
            "media",
            "list",
            "--project-id",
            str(uuid.uuid4()),
        ]
    )
    try:
        await execute(args, transport=httpx.MockTransport(handler))
    except RuntimeError as exc:
        assert "403" in str(exc)
        assert "media:read" in str(exc)
    else:
        raise AssertionError("expected CLI request to fail")
