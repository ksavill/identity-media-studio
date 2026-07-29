"""Bound request bodies before framework parsing and pre-authenticate large uploads."""

from __future__ import annotations

from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from studio.api.deps import get_current_user
from studio.core.config import Settings


class _BodyTooLarge(Exception):
    pass


class RequestBodyLimitMiddleware:
    """Count ASGI body bytes so JSON/form parsing cannot allocate without a bound."""

    def __init__(self, app: ASGIApp, *, settings: Settings):
        self.app = app
        self.settings = settings

    def _limit(self, scope: Scope) -> tuple[int, bool]:
        headers = {key.lower(): value for key, value in (scope.get("headers") or [])}
        content_type = headers.get(b"content-type", b"").decode("latin-1").lower()
        path = str(scope.get("path") or "")
        method = str(scope.get("method") or "GET").upper()
        if method == "PUT" and path.startswith("/api/v1/media/uploads/"):
            return self.settings.upload_chunk_request_max_bytes, True
        if content_type.startswith("multipart/form-data"):
            return self.settings.multipart_request_max_bytes, True
        return self.settings.request_max_bytes, False

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit, preauthenticate = self._limit(scope)
        headers = {key.lower(): value for key, value in (scope.get("headers") or [])}
        raw_length = headers.get(b"content-length")
        if raw_length:
            try:
                content_length = int(raw_length)
            except ValueError:
                await JSONResponse({"detail": "invalid Content-Length"}, status_code=400)(
                    scope, receive, send
                )
                return
            if content_length < 0:
                await JSONResponse({"detail": "invalid Content-Length"}, status_code=400)(
                    scope, receive, send
                )
                return
            if content_length > limit:
                await self._reject(scope, receive, send, limit)
                return

        if preauthenticate:
            try:
                await get_current_user(Request(scope))
            except HTTPException as exc:
                await JSONResponse(
                    {"detail": exc.detail},
                    status_code=exc.status_code,
                    headers=exc.headers,
                )(scope, receive, send)
                return

        received = 0

        async def bounded_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _BodyTooLarge
            return message

        response_started = False

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, bounded_receive, tracked_send)
        except _BodyTooLarge:
            if not response_started:
                await self._reject(scope, receive, send, limit)
            else:
                raise

    @staticmethod
    async def _reject(
        scope: Scope,
        receive: Receive,
        send: Send,
        limit: int,
    ) -> None:
        await JSONResponse(
            {
                "detail": {
                    "code": "request_body_too_large",
                    "message": f"request body exceeds the configured {limit} byte limit",
                    "limit_bytes": limit,
                }
            },
            status_code=413,
            headers={"Connection": "close"},
        )(scope, receive, send)
