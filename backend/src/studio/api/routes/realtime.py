"""Authenticated, capacity-bounded WebSocket relay to the private GPU worker."""

import asyncio
import contextlib
import json
from datetime import UTC, datetime
from typing import Any

import websockets
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from websockets.exceptions import ConnectionClosed

from studio.api.deps import (
    enforce_auth_failure_rate_limit,
    enforce_authenticated_rate_limit,
)
from studio.core.config import get_settings
from studio.core.security import AuthenticationError, decode_token
from studio.db.models import User, UserSession

router = APIRouter(tags=["realtime"])


async def _authenticate_hello(client: WebSocket, hello: dict[str, Any]) -> None:
    settings = get_settings()
    async with client.app.state.session_factory() as session:
        if settings.auth_disabled:
            await enforce_authenticated_rate_limit(
                client,  # type: ignore[arg-type]
                session,
                settings,
                principal_value="realtime:local",
            )
            return
        token = hello.get("auth_token")
        try:
            if not isinstance(token, str) or not token:
                raise AuthenticationError("authentication required")
            claims = decode_token(settings, token, token_type="realtime")
            if claims.session_id is None:
                raise AuthenticationError("ticket is not session-bound")
            user = await session.get(User, claims.subject)
            login_session = await session.get(UserSession, claims.session_id)
            if (
                user is None
                or not user.is_active
                or user.must_change_password
                or login_session is None
                or login_session.user_id != user.id
                or login_session.revoked_at is not None
                or login_session.expires_at <= datetime.now(UTC)
            ):
                raise AuthenticationError("account or session is unavailable")
        except AuthenticationError:
            await enforce_auth_failure_rate_limit(
                client,  # type: ignore[arg-type]
                session,
                settings,
            )
            raise HTTPException(401, "invalid or expired realtime ticket") from None
        await enforce_authenticated_rate_limit(
            client,  # type: ignore[arg-type]
            session,
            settings,
            principal_value=f"realtime:{claims.subject}:{claims.session_id}",
        )


@router.websocket("/realtime")
async def relay_realtime(client: WebSocket) -> None:
    await client.accept()
    settings = get_settings()
    slots: asyncio.Semaphore = client.app.state.realtime_slots
    try:
        await asyncio.wait_for(slots.acquire(), timeout=0.05)
    except TimeoutError:
        await client.send_json(
            {"type": "error", "message": "realtime connection capacity is full"}
        )
        await client.close(code=1013)
        return
    try:
        raw_hello = await asyncio.wait_for(
            client.receive_text(),
            timeout=settings.realtime_hello_timeout_seconds,
        )
        if len(raw_hello.encode("utf-8")) > 64 * 1024:
            raise ValueError("realtime hello is too large")
        hello = json.loads(raw_hello)
        if not isinstance(hello, dict):
            raise ValueError("realtime hello must be an object")
        await _authenticate_hello(client, hello)

        async with websockets.connect(
            settings.realtime_worker_url,
            max_size=2**22,
            open_timeout=10,
        ) as worker:
            # The worker independently validates the same ticket before loading a
            # model. Forward it only after the API has authenticated and admitted it.
            await worker.send(raw_hello)

            async def to_worker() -> None:
                while True:
                    message = await client.receive()
                    if message["type"] == "websocket.disconnect":
                        return
                    if message.get("text") is not None:
                        await worker.send(message["text"])
                    elif message.get("bytes") is not None:
                        await worker.send(message["bytes"])

            async def to_client() -> None:
                async for message in worker:
                    if isinstance(message, str):
                        await client.send_text(message)
                    else:
                        await client.send_bytes(message)

            tasks = {asyncio.create_task(to_worker()), asyncio.create_task(to_client())}
            _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
    except (WebSocketDisconnect, ConnectionClosed):
        pass
    except HTTPException as exc:
        with contextlib.suppress(Exception):
            await client.send_json({"type": "error", "message": exc.detail})
            await client.close(code=1008)
    except (TimeoutError, json.JSONDecodeError, ValueError):
        with contextlib.suppress(Exception):
            await client.send_json(
                {"type": "error", "message": "valid realtime hello required"}
            )
            await client.close(code=1008)
    except Exception:
        with contextlib.suppress(Exception):
            await client.send_json(
                {"type": "error", "message": "realtime GPU worker is unavailable"}
            )
    finally:
        slots.release()
        with contextlib.suppress(Exception):
            await client.close()
