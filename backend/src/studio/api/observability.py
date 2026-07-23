"""Low-overhead API timing and event-loop health instrumentation."""

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.datastructures import MutableHeaders

from studio.core.logging import get_logger

log = get_logger("studio.api")


class EventLoopLagMonitor:
    def __init__(self, interval_seconds: float = 1.0):
        self.interval_seconds = interval_seconds
        self.latest_ms = 0.0
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="api-event-loop-lag")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        expected = loop.time() + self.interval_seconds
        while True:
            await asyncio.sleep(max(0.0, expected - loop.time()))
            now = loop.time()
            self.latest_ms = max(0.0, (now - expected) * 1000)
            expected = now + self.interval_seconds


class RequestTimingMiddleware:
    """Expose time-to-response in Server-Timing and log slow API requests."""

    def __init__(self, app: Callable[..., Awaitable[None]], slow_ms: float = 1000.0):
        self.app = app
        self.slow_ms = slow_ms

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[..., Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started_at = time.perf_counter()
        response_started = False

        async def observed_send(message: dict[str, Any]) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start" and not response_started:
                response_started = True
                elapsed_ms = (time.perf_counter() - started_at) * 1000
                MutableHeaders(scope=message).append("Server-Timing", f"app;dur={elapsed_ms:.1f}")
                if elapsed_ms >= self.slow_ms:
                    log.warning(
                        "slow_api_request",
                        method=scope.get("method"),
                        path=scope.get("path"),
                        status=message.get("status"),
                        duration_ms=round(elapsed_ms, 1),
                    )
            await send(message)

        try:
            await self.app(scope, receive, observed_send)
        except Exception:
            elapsed_ms = (time.perf_counter() - started_at) * 1000
            if not response_started and elapsed_ms >= self.slow_ms:
                log.exception(
                    "slow_api_request_failed",
                    method=scope.get("method"),
                    path=scope.get("path"),
                    duration_ms=round(elapsed_ms, 1),
                )
            raise
