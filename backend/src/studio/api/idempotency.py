"""Durable idempotency for authenticated JSON mutations and job starts."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import IdempotencyRecord

_KEY = re.compile(r"^[A-Za-z0-9._:-]{8,200}$")
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_EXCLUDED_PREFIXES = (
    "/api/v1/auth/",
    "/api/v1/developer/",
    "/api/v1/uploads/",
)
_MAX_BODY_BYTES = 2 * 1024 * 1024
_RECORD_TTL = timedelta(hours=24)
_PROCESSING_TIMEOUT = timedelta(minutes=10)
_REPLAY_HEADERS = frozenset(
    {
        "content-type",
        "content-language",
        "location",
        "etag",
        "cache-control",
    }
)


async def prune_expired(session: AsyncSession, *, now: datetime | None = None) -> int:
    result = await session.execute(
        sa.delete(IdempotencyRecord).where(
            IdempotencyRecord.expires_at <= (now or datetime.now(UTC))
        )
    )
    return int(getattr(result, "rowcount", 0) or 0)


def _header(headers: list[tuple[bytes, bytes]], name: bytes) -> str:
    lowered = name.lower()
    for key, value in headers:
        if key.lower() == lowered:
            return value.decode("latin-1")
    return ""


def _json_response(
    status: int,
    payload: dict,
    *,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> list[dict[str, Any]]:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    headers.extend(extra_headers or [])
    return [
        {"type": "http.response.start", "status": status, "headers": headers},
        {"type": "http.response.body", "body": body, "more_body": False},
    ]


async def _send_messages(
    send: Callable[[dict[str, Any]], Awaitable[None]],
    messages: list[dict[str, Any]],
) -> None:
    for message in messages:
        await send(message)


class IdempotencyMiddleware:
    """Replay completed JSON mutations and reject key reuse with changed input."""

    def __init__(self, app: Callable[..., Awaitable[None]]):
        self.app = app

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[..., Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if not self._eligible(scope):
            await self.app(scope, receive, send)
            return
        headers = list(scope.get("headers") or [])
        key = _header(headers, b"idempotency-key")
        if not key:
            await self.app(scope, receive, send)
            return
        if not _KEY.fullmatch(key):
            await _send_messages(
                send,
                _json_response(
                    400,
                    {
                        "detail": (
                            "Idempotency-Key must be 8-200 characters using "
                            "letters, digits, dot, underscore, colon, or hyphen"
                        )
                    },
                ),
            )
            return
        credential = _header(headers, b"authorization") or _header(headers, b"cookie")
        if not credential:
            await _send_messages(
                send,
                _json_response(401, {"detail": "authentication required"}),
            )
            return
        body = await self._read_body(receive)
        if body is None:
            await _send_messages(
                send,
                _json_response(413, {"detail": "idempotent JSON body exceeds 2 MiB"}),
            )
            return
        query = scope.get("query_string", b"").decode("latin-1")
        request_path = scope["path"] + (f"?{query}" if query else "")
        principal_hash = hashlib.sha256(credential.encode("utf-8")).hexdigest()
        request_hash = hashlib.sha256(
            b"\0".join(
                (
                    scope["method"].encode("ascii"),
                    request_path.encode("utf-8"),
                    body,
                )
            )
        ).hexdigest()

        record, replay = await self._claim(
            scope,
            principal_hash=principal_hash,
            key=key,
            method=scope["method"],
            path=request_path,
            request_hash=request_hash,
        )
        if replay is not None:
            await _send_messages(send, replay)
            return
        if record is None:
            await _send_messages(
                send,
                _json_response(
                    409,
                    {"detail": "an identical idempotent request is still processing"},
                    extra_headers=[(b"retry-after", b"2")],
                ),
            )
            return

        sent_request = False

        async def replay_receive() -> dict[str, Any]:
            nonlocal sent_request
            if not sent_request:
                sent_request = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.request", "body": b"", "more_body": False}

        response_messages: list[dict[str, Any]] = []

        async def capture(message: dict[str, Any]) -> None:
            response_messages.append(message)

        try:
            await self.app(scope, replay_receive, capture)
        except Exception:
            await self._discard(scope, record.id)
            raise
        start = next(
            (message for message in response_messages if message["type"] == "http.response.start"),
            None,
        )
        response_body = b"".join(
            message.get("body", b"")
            for message in response_messages
            if message["type"] == "http.response.body"
        )
        if start is None or start["status"] >= 500 or len(response_body) > _MAX_BODY_BYTES:
            await self._discard(scope, record.id)
        else:
            await self._complete(
                scope,
                record.id,
                status=start["status"],
                headers=list(start.get("headers") or []),
                body=response_body,
            )
        await _send_messages(send, response_messages)

    @staticmethod
    def _eligible(scope: dict[str, Any]) -> bool:
        if scope.get("type") != "http":
            return False
        if scope.get("method") not in _MUTATING_METHODS:
            return False
        path = str(scope.get("path") or "")
        if not path.startswith("/api/v1/") or path.startswith(_EXCLUDED_PREFIXES):
            return False
        content_type = _header(list(scope.get("headers") or []), b"content-type")
        return not content_type or content_type.split(";", 1)[0].strip() in {
            "application/json",
            "application/merge-patch+json",
        }

    @staticmethod
    async def _read_body(
        receive: Callable[..., Awaitable[dict[str, Any]]],
    ) -> bytes | None:
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return b""
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > _MAX_BODY_BYTES:
                return None
            chunks.append(chunk)
            if not message.get("more_body", False):
                return b"".join(chunks)

    async def _claim(
        self,
        scope: dict[str, Any],
        *,
        principal_hash: str,
        key: str,
        method: str,
        path: str,
        request_hash: str,
    ) -> tuple[IdempotencyRecord | None, list[dict[str, Any]] | None]:
        factory = scope["app"].state.session_factory
        now = datetime.now(UTC)
        async with factory() as session:
            record = await session.scalar(
                sa.select(IdempotencyRecord).where(
                    IdempotencyRecord.principal_hash == principal_hash,
                    IdempotencyRecord.key == key,
                )
            )
            if record is not None and record.expires_at <= now:
                await session.delete(record)
                await session.commit()
                record = None
            if record is not None:
                if (
                    record.request_hash != request_hash
                    or record.method != method
                    or record.path != path
                ):
                    return None, _json_response(
                        409,
                        {"detail": "Idempotency-Key was already used for different input"},
                    )
                if record.state == "completed":
                    headers = [
                        (name.encode("latin-1"), value.encode("latin-1"))
                        for name, value in record.response_headers.items()
                    ]
                    body = (record.response_body or "").encode("utf-8")
                    headers.extend(
                        [
                            (b"content-length", str(len(body)).encode("ascii")),
                            (b"idempotency-replayed", b"true"),
                        ]
                    )
                    return None, [
                        {
                            "type": "http.response.start",
                            "status": record.response_status,
                            "headers": headers,
                        },
                        {
                            "type": "http.response.body",
                            "body": body,
                            "more_body": False,
                        },
                    ]
                if record.updated_at >= now - _PROCESSING_TIMEOUT:
                    return None, None
                await session.delete(record)
                await session.commit()
            record = IdempotencyRecord(
                principal_hash=principal_hash,
                key=key,
                method=method,
                path=path,
                request_hash=request_hash,
                state="processing",
                expires_at=now + _RECORD_TTL,
            )
            session.add(record)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                return None, None
            return record, None

    @staticmethod
    async def _discard(scope: dict[str, Any], record_id: uuid.UUID) -> None:
        async with scope["app"].state.session_factory() as session:
            record = await session.get(IdempotencyRecord, record_id)
            if record is not None:
                await session.delete(record)
                await session.commit()

    @staticmethod
    async def _complete(
        scope: dict[str, Any],
        record_id: uuid.UUID,
        *,
        status: int,
        headers: list[tuple[bytes, bytes]],
        body: bytes,
    ) -> None:
        stored_headers = {
            name.decode("latin-1").lower(): value.decode("latin-1")
            for name, value in headers
            if name.decode("latin-1").lower() in _REPLAY_HEADERS
        }
        async with scope["app"].state.session_factory() as session:
            record = await session.get(
                IdempotencyRecord,
                record_id,
                with_for_update=True,
            )
            if record is None:
                return
            record.state = "completed"
            record.response_status = status
            record.response_headers = stored_headers
            record.response_body = body.decode("utf-8")
            await session.commit()
