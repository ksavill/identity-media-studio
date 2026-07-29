import uuid

import pytest
from fastapi import HTTPException
from starlette.datastructures import URL
from starlette.requests import Request

from studio.api.deps import AuthenticatedUser, _enforce_api_token_scope
from studio.db.models import UserRole


def _request(path: str, *, host: str, method: str = "GET") -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [(b"host", host.encode())],
            "server": ("127.0.0.1", 8100),
            "client": ("127.0.0.1", 12345),
            "root_path": "",
        }
    )


def _limited_admin_token(*scopes: str) -> AuthenticatedUser:
    return AuthenticatedUser(
        id=uuid.uuid4(),
        email="admin@example.test",
        role=UserRole.ADMIN,
        api_token_id=uuid.uuid4(),
        scopes=frozenset(scopes),
    )


@pytest.mark.parametrize(
    "path,method,scopes",
    [
        ("/api/v1/settings", "GET", ("projects:read",)),
        ("/api/v1/developer/tokens", "POST", ("projects:write",)),
        ("/api/v1/auth/users", "POST", ("projects:write",)),
    ],
)
def test_api_token_administration_guard_uses_routed_path(
    path: str,
    method: str,
    scopes: tuple[str, ...],
) -> None:
    request = _request(path, host="example.test/hidden?x=", method=method)
    # Preserve a poisoned reconstructed URL in the regression even on patched
    # Starlette releases; authorization must remain tied to the ASGI route.
    request._url = URL("http://example.test/hidden")  # type: ignore[attr-defined]
    assert request.url.path == "/hidden"

    with pytest.raises(HTTPException) as denied:
        _enforce_api_token_scope(request, _limited_admin_token(*scopes))

    assert denied.value.status_code == 403


def test_api_token_project_scope_still_allows_project_routes() -> None:
    _enforce_api_token_scope(
        _request("/api/v1/projects", host="example.test"),
        _limited_admin_token("projects:read"),
    )
