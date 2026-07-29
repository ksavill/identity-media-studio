import json
import uuid

import httpx

from studio.db.models import (
    Identity,
    IdentityObservation,
    MediaFile,
    MediaKind,
    MediaStatus,
    ObservationModality,
)
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


_HELP_GETTING_STARTED = """\
---
slug: getting-started
title: Getting Started
audience: everyone
routes:
  - /
order: 1
---

# Getting Started

Upload media, then queue processing.
"""

_HELP_SPEAKER_REVIEW = """\
---
slug: speaker-review
title: Reviewing Speakers
audience: reviewer
routes: [/identities]
order: 2
---

Confirm or reject speaker matches from the review queue.
"""


async def _rpc(client, request_id: int, method: str, params: dict | None = None):
    payload = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        payload["params"] = params
    response = await client.post("/mcp", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


async def _tool(client, request_id: int, name: str, arguments: dict):
    response = await client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    return result, json.loads(result["content"][0]["text"])


async def test_mcp_safe_discovery_confirmations_and_idempotent_actions(
    session_factory,
):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as admin:
            assert (
                await admin.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "admin@studio.test",
                        "password": "test-admin-password",
                    },
                )
            ).status_code == 200
            project = await admin.post(
                "/api/v1/projects",
                json={"name": "MCP Searchable Archive"},
            )
            assert project.status_code == 201, project.text
            project_id = uuid.UUID(project.json()["id"])
            async with session_factory() as session:
                media = MediaFile(
                    project_id=project_id,
                    display_name="Interview.wav",
                    original_filename="Interview.wav",
                    kind=MediaKind.AUDIO,
                    sha256="a" * 64,
                    size_bytes=1024,
                    status=MediaStatus.READY,
                )
                identity = Identity(display_name="Avery Reviewer")
                session.add_all([media, identity])
                await session.flush()
                observation = IdentityObservation(
                    project_id=project_id,
                    media_file_id=media.id,
                    modality=ObservationModality.AUDIO_SPEAKER,
                    quality_score=0.91,
                    meta={"source": "test"},
                )
                session.add(observation)
                await session.flush()
                await session.commit()
                media_id = media.id
                identity_id = identity.id
                observation_id = observation.id
            token_response = await admin.post(
                "/api/v1/developer/tokens",
                json={
                    "name": "expanded MCP agent",
                    "scopes": [
                        "projects:read",
                        "media:read",
                        "processing:write",
                        "identities:read",
                        "identities:review",
                    ],
                },
            )
            assert token_response.status_code == 201, token_response.text
            headers = {"Authorization": f"Bearer {token_response.json()['token']}"}
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
                headers=headers,
            ) as agent:
                tools = await agent.post(
                    "/mcp",
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/list",
                    },
                )
                definitions = {tool["name"]: tool for tool in tools.json()["result"]["tools"]}
                assert {
                    "search_studio",
                    "list_jobs",
                    "get_job_status",
                    "queue_media_process",
                    "list_identities",
                    "list_identity_observations",
                    "review_identity_observation",
                } <= definitions.keys()
                assert definitions["search_studio"]["annotations"]["readOnlyHint"] is True
                assert (
                    definitions["review_identity_observation"]["annotations"]["destructiveHint"]
                    is True
                )

                search_result, search = await _tool(
                    agent,
                    2,
                    "search_studio",
                    {
                        "query": "Searchable Archive",
                        "kinds": ["project"],
                    },
                )
                assert search_result["isError"] is False
                assert any(row["project_id"] == str(project_id) for row in search["items"])

                missing_confirmation, error = await _tool(
                    agent,
                    3,
                    "queue_media_process",
                    {
                        "media_id": str(media_id),
                        "preset": "diarize",
                        "idempotency_key": "mcp-process-0001",
                    },
                )
                assert missing_confirmation["isError"] is True
                assert "confirmation" in error["error"]
                process_args = {
                    "media_id": str(media_id),
                    "preset": "diarize",
                    "parameters": {"engine": "stub-diarization"},
                    "confirmation": "queue-processing",
                    "idempotency_key": "mcp-process-0001",
                }
                queued_result, queued = await _tool(
                    agent,
                    4,
                    "queue_media_process",
                    process_args,
                )
                assert queued_result["isError"] is False
                assert queued["status"] == "queued"
                replay_result, replay = await _tool(
                    agent,
                    5,
                    "queue_media_process",
                    process_args,
                )
                assert replay_result["isError"] is False
                assert replay["id"] == queued["id"]
                changed_result, changed = await _tool(
                    agent,
                    6,
                    "queue_media_process",
                    {
                        **process_args,
                        "preset": "transcribe",
                    },
                )
                assert changed_result["isError"] is True
                assert "different MCP input" in changed["error"]
                _, jobs = await _tool(
                    agent,
                    7,
                    "list_jobs",
                    {"project_id": str(project_id)},
                )
                assert any(row["id"] == queued["id"] for row in jobs)
                _, status = await _tool(
                    agent,
                    8,
                    "get_job_status",
                    {"job_id": queued["id"]},
                )
                assert status["status"] == "queued"

                _, identity_page = await _tool(
                    agent,
                    9,
                    "list_identities",
                    {"limit": 10},
                )
                assert any(row["id"] == str(identity_id) for row in identity_page["items"])
                _, observation_page = await _tool(
                    agent,
                    10,
                    "list_identity_observations",
                    {"unassigned": True, "limit": 10},
                )
                assert any(row["id"] == str(observation_id) for row in observation_page["items"])
                review_args = {
                    "observation_id": str(observation_id),
                    "candidate_identity_id": str(identity_id),
                    "decision": "confirmed",
                    "reason": "Human-reviewed evidence agrees.",
                    "confirmation": "confirm-identity-review",
                    "idempotency_key": "mcp-identity-review-0001",
                }
                review_result, assertion = await _tool(
                    agent,
                    11,
                    "review_identity_observation",
                    review_args,
                )
                assert review_result["isError"] is False
                replay_review, same_assertion = await _tool(
                    agent,
                    12,
                    "review_identity_observation",
                    review_args,
                )
                assert replay_review["isError"] is False
                assert same_assertion["id"] == assertion["id"]

            async with session_factory() as session:
                refreshed_observation = await session.get(
                    IdentityObservation,
                    observation_id,
                )
                assert refreshed_observation.identity_id == identity_id


async def test_mcp_resources_and_prompts(session_factory, tmp_path, monkeypatch, settings):
    docs = tmp_path / "user-docs"
    docs.mkdir()
    (docs / "speaker-review.md").write_text(_HELP_SPEAKER_REVIEW, encoding="utf-8")
    (docs / "getting-started.md").write_text(_HELP_GETTING_STARTED, encoding="utf-8")
    monkeypatch.setattr(settings, "user_docs_dir", docs)

    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as admin:
            assert (
                await admin.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "admin@studio.test",
                        "password": "test-admin-password",
                    },
                )
            ).status_code == 200
            token_response = await admin.post(
                "/api/v1/developer/tokens",
                json={"name": "docs-reading agent", "scopes": ["projects:read"]},
            )
            assert token_response.status_code == 201, token_response.text
            headers = {"Authorization": f"Bearer {token_response.json()['token']}"}
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
                headers=headers,
            ) as agent:
                init = await _rpc(agent, 1, "initialize")
                capabilities = init["result"]["capabilities"]
                assert capabilities["tools"] == {"listChanged": False}
                assert capabilities["resources"] == {
                    "listChanged": False,
                    "subscribe": False,
                }
                assert capabilities["prompts"] == {"listChanged": False}

                listing = await _rpc(agent, 2, "resources/list")
                resources = {
                    entry["uri"]: entry for entry in listing["result"]["resources"]
                }
                assert list(resources)[:2] == [
                    "studio-docs://getting-started",
                    "studio-docs://speaker-review",
                ]
                getting_started = resources["studio-docs://getting-started"]
                assert getting_started["name"] == "Getting Started"
                assert getting_started["mimeType"] == "text/markdown"
                assert getting_started["description"] == "Getting Started (everyone)"
                # docs/capabilities.json ships in the source repo.
                assert resources["studio://capabilities"]["mimeType"] == "application/json"

                read = await _rpc(
                    agent,
                    3,
                    "resources/read",
                    {"uri": "studio-docs://getting-started"},
                )
                contents = read["result"]["contents"]
                assert contents[0]["uri"] == "studio-docs://getting-started"
                assert contents[0]["mimeType"] == "text/markdown"
                assert contents[0]["text"].startswith("# Getting Started")

                registry = await _rpc(
                    agent,
                    4,
                    "resources/read",
                    {"uri": "studio://capabilities"},
                )
                registry_payload = json.loads(registry["result"]["contents"][0]["text"])
                assert registry_payload["schema_version"] == 1

                unknown = await _rpc(
                    agent,
                    5,
                    "resources/read",
                    {"uri": "studio-docs://never-written"},
                )
                assert unknown["error"]["code"] == -32002

                prompts = await _rpc(agent, 6, "prompts/list")
                assert [prompt["name"] for prompt in prompts["result"]["prompts"]] == [
                    "transcribe-and-label",
                    "review-identities",
                    "batch-loudness",
                ]

                filled = await _rpc(
                    agent,
                    7,
                    "prompts/get",
                    {
                        "name": "transcribe-and-label",
                        "arguments": {"project_name": "Field Recordings"},
                    },
                )
                text = filled["result"]["messages"][0]["content"]["text"]
                assert filled["result"]["messages"][0]["role"] == "user"
                assert "'Field Recordings'" in text
                assert "diarize_transcribe" in text
                assert "queue-processing" in text

                loudness = await _rpc(
                    agent,
                    8,
                    "prompts/get",
                    {"name": "batch-loudness", "arguments": {"target": "podcast"}},
                )
                assert (
                    "normalize_podcast"
                    in loudness["result"]["messages"][0]["content"]["text"]
                )

                bad_prompt = await _rpc(
                    agent,
                    9,
                    "prompts/get",
                    {"name": "not-a-prompt", "arguments": {}},
                )
                assert bad_prompt["error"]["code"] == -32602
                bad_target = await _rpc(
                    agent,
                    10,
                    "prompts/get",
                    {"name": "batch-loudness", "arguments": {"target": "club"}},
                )
                assert bad_target["error"]["code"] == -32602

                tools = await _rpc(agent, 11, "tools/list")
                definitions = {
                    tool["name"]: tool for tool in tools["result"]["tools"]
                }
                assert "list_projects" in definitions
                assert (
                    "diarize = Find who spoke when"
                    in definitions["queue_media_process"]["description"]
                )

                monkeypatch.setattr(settings, "user_docs_dir", tmp_path / "absent")
                empty = await _rpc(agent, 12, "resources/list")
                assert [entry["uri"] for entry in empty["result"]["resources"]] == [
                    "studio://capabilities"
                ]
