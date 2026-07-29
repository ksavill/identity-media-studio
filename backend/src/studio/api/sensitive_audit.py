"""Content-minimal, exhaustive ledger for authenticated API access.

Route-specific audits retain domain evidence. This middleware supplies the coverage
floor: every authenticated HTTP request is recorded without request bodies, query
strings, response bodies, or path-parameter values.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from studio.core.logging import get_logger
from studio.core.request_context import request_principal
from studio.db.models import AuditEvent

log = get_logger("studio.api.sensitive_audit")

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_CLASS_MARKERS = {
    "render": ("render", "dub", "replacement", "convert", "generate"),
    "export": ("export", "download", "/audio", "transcript", "bundle"),
    "share": ("share", "publish", "external-review", "portal"),
    "identity": ("identit", "speaker", "voice", "face"),
}


@dataclass(frozen=True)
class SensitiveAccessRecord:
    actor: str
    method: str
    route_template: str
    status: int
    classes: tuple[str, ...]


def access_classes(method: str, route_template: str) -> tuple[str, ...]:
    """Classify without inspecting user-supplied paths, queries, or content."""
    normalized_method = method.upper()
    normalized_route = route_template.lower()
    classes = {
        "read" if normalized_method in _SAFE_METHODS else "mutation",
    }
    for name, markers in _CLASS_MARKERS.items():
        if any(marker in normalized_route for marker in markers):
            classes.add(name)
    return tuple(sorted(classes))


def route_template_from_scope(scope: dict[str, Any]) -> str:
    """Full matched route template with no path-parameter values.

    FastAPI's nested include-router structure leaves ``scope['route'].path`` as the
    router-relative path (e.g. ``/identities``) and resets ``root_path`` before this
    middleware runs, so the ``/api/v1`` prefix is only present in ``scope['path']``.
    Rebuild the full template from the actual path by replacing each concrete
    path-parameter value with its ``{name}`` placeholder, which restores the prefix
    without ever recording a user-supplied value.
    """
    route = scope.get("route")
    route_path = getattr(route, "path", None)
    # App-level routes (and callers that supply the full template) already carry the
    # complete path with placeholders; use it directly.
    if isinstance(route_path, str) and route_path.startswith("/api"):
        return route_path
    path = scope.get("path")
    if isinstance(path, str) and path:
        template = path
        for name, value in (scope.get("path_params") or {}).items():
            text = str(value)
            if text:
                template = template.replace(text, "{" + str(name) + "}")
        return template
    if isinstance(route_path, str) and route_path:
        return route_path
    return "<unmatched>"


def record_from_scope(
    scope: dict[str, Any],
    *,
    actor: str,
    status: int,
) -> SensitiveAccessRecord:
    route_template = route_template_from_scope(scope)
    method = str(scope.get("method") or "UNKNOWN").upper()
    return SensitiveAccessRecord(
        actor=actor,
        method=method,
        route_template=route_template,
        status=status,
        classes=access_classes(method, route_template),
    )


async def _write_record(
    scope: dict[str, Any],
    record: SensitiveAccessRecord,
) -> None:
    application = scope.get("app")
    session_factory = getattr(getattr(application, "state", None), "session_factory", None)
    if session_factory is None:
        return
    try:
        async with session_factory() as session:
            session.add(
                AuditEvent(
                    actor=record.actor,
                    action="sensitive_api_access",
                    entity_type="api_route",
                    entity_id=None,
                    details={
                        "method": record.method,
                        "route_template": record.route_template,
                        "status": record.status,
                        "classes": list(record.classes),
                        "content_captured": False,
                    },
                )
            )
            await session.commit()
    except Exception:
        # The access response has already been produced. Preserve availability while
        # surfacing a hard operational signal that the coverage ledger is unhealthy.
        log.exception(
            "sensitive_api_access_audit_failed",
            method=record.method,
            route_template=record.route_template,
            status=record.status,
        )


class SensitiveAccessAuditMiddleware:
    """Record every authenticated HTTP attempt after routing determines its template."""

    def __init__(
        self,
        app: Callable[..., Awaitable[None]],
        *,
        writer: Callable[
            [dict[str, Any], SensitiveAccessRecord],
            Awaitable[None],
        ] = _write_record,
    ):
        self.app = app
        self.writer = writer

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[..., Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status: int | None = None

        async def audited_send(message: dict[str, Any]) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message.get("status") or 500)
            await send(message)

        try:
            await self.app(scope, receive, audited_send)
        except Exception:
            status = status or 500
            raise
        finally:
            actor = request_principal()
            if actor is not None:
                record = record_from_scope(
                    scope,
                    actor=actor,
                    status=status or 499,
                )
                await self.writer(scope, record)
