"""Request-scoped principal context and rate-limit response evidence."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

from starlette.datastructures import MutableHeaders

from studio.core.tracing import new_request_id, request_id_var, sanitize_request_id
from studio.services.rate_limits import RateLimitDecision

_request_principal: ContextVar[str | None] = ContextVar(
    "studio_request_principal",
    default=None,
)


def set_request_principal(value: str) -> None:
    _request_principal.set(value)


def request_principal() -> str | None:
    return _request_principal.get()


class RequestContextMiddleware:
    """Prevent context leakage and disclose the effective authenticated API limit."""

    def __init__(self, app: Callable[..., Awaitable[None]]):
        self.app = app

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[..., Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        token = _request_principal.set(None)
        request_id = _inbound_request_id(scope) or new_request_id()
        request_id_token = request_id_var.set(request_id)

        async def context_send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                decision = scope.get("state", {}).get("rate_limit")
                if isinstance(decision, RateLimitDecision):
                    headers["RateLimit-Limit"] = str(decision.limit)
                    headers["RateLimit-Remaining"] = str(decision.remaining)
                    headers["RateLimit-Reset"] = str(decision.reset_epoch)
            await send(message)

        try:
            await self.app(scope, receive, context_send)
        finally:
            _request_principal.reset(token)
            request_id_var.reset(request_id_token)


def _inbound_request_id(scope: dict[str, Any]) -> str | None:
    for key, value in scope.get("headers", ()):
        if key == b"x-request-id":
            return sanitize_request_id(value.decode("latin-1"))
    return None
