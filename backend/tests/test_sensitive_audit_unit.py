"""Pure coverage-floor tests for the authenticated API access ledger."""

from types import SimpleNamespace

import pytest

from studio.api.routes.mcp import _audit_tool_access
from studio.api.sensitive_audit import (
    SensitiveAccessAuditMiddleware,
    access_classes,
    record_from_scope,
)
from studio.core.request_context import RequestContextMiddleware, set_request_principal


def test_access_classes_cover_required_sensitive_action_families():
    assert access_classes("GET", "/api/v1/identities/{identity_id}") == (
        "identity",
        "read",
    )
    assert access_classes("POST", "/api/v1/render-batches") == ("mutation", "render")
    assert access_classes("GET", "/api/v1/assets/{asset_id}/download") == (
        "export",
        "read",
    )
    assert access_classes("POST", "/api/v1/external-reviews/{token}/share") == (
        "mutation",
        "share",
    )


def test_record_uses_route_template_and_never_raw_path_or_query_values():
    scope = {
        "method": "GET",
        "path": "/api/v1/identities/secret-person-id",
        "query_string": b"q=private",
        "route": SimpleNamespace(path="/api/v1/identities/{identity_id}"),
    }
    record = record_from_scope(scope, actor="reviewer@example.test", status=200)
    assert record.route_template == "/api/v1/identities/{identity_id}"
    assert "secret-person-id" not in repr(record)
    assert "private" not in repr(record)


@pytest.mark.asyncio
async def test_middleware_records_authenticated_attempt_after_route_matching():
    recorded = []

    async def endpoint(scope, _receive, send):
        scope["route"] = SimpleNamespace(path="/api/v1/speakers/{speaker_id}/sample")
        set_request_principal("member@example.test")
        await send({"type": "http.response.start", "status": 403, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def writer(_scope, record):
        recorded.append(record)

    middleware = RequestContextMiddleware(
        SensitiveAccessAuditMiddleware(endpoint, writer=writer)
    )
    await middleware(
        {"type": "http", "method": "GET"},
        _empty_receive,
        _discard_send,
    )

    assert len(recorded) == 1
    assert recorded[0].actor == "member@example.test"
    assert recorded[0].status == 403
    assert recorded[0].classes == ("identity", "read")


@pytest.mark.asyncio
async def test_mcp_action_ledger_allowlists_tool_names_and_omits_content():
    events = []

    class RecordingSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def add(self, event):
            events.append(event)

        async def commit(self):
            return None

    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(session_factory=RecordingSession),
        )
    )
    await _audit_tool_access(
        request,
        actor="token@example.test",
        tool_name="user-supplied secret",
        success=False,
    )

    assert events[0].details == {
        "tool_name": "<unknown>",
        "success": False,
        "content_captured": False,
    }
    assert "user-supplied secret" not in repr(events[0].details)


async def _empty_receive():
    return {"type": "http.request", "body": b"", "more_body": False}


async def _discard_send(_message):
    return None
