"""Low-overhead API timing and event-loop health instrumentation."""

import asyncio
import contextlib
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.datastructures import MutableHeaders

from studio.core.logging import get_logger

log = get_logger("studio.api")

_CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "base-uri 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "form-action 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "media-src 'self' blob:",
        "connect-src 'self' ws: wss:",
        "font-src 'self' data:",
    )
)


class ApiMetrics:
    """Bounded-label process-local counters rendered through Prometheus text."""

    def __init__(self) -> None:
        self.requests: dict[tuple[str, str], int] = defaultdict(int)
        self.duration_seconds: dict[tuple[str, str], float] = defaultdict(float)

    def observe(self, method: str, status: int, duration_seconds: float) -> None:
        key = (method.upper(), f"{status // 100}xx")
        self.requests[key] += 1
        self.duration_seconds[key] += duration_seconds

    def snapshot(self) -> list[tuple[str, str, int, float]]:
        return [
            (method, status_class, count, self.duration_seconds[(method, status_class)])
            for (method, status_class), count in sorted(self.requests.items())
        ]


api_metrics = ApiMetrics()


class SecurityHeadersMiddleware:
    """Apply a same-origin browser baseline without weakening media capture."""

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

        async def secured_send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = _CONTENT_SECURITY_POLICY
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                headers["Permissions-Policy"] = (
                    "camera=(self), microphone=(self), geolocation=(), "
                    "payment=(), usb=(), browsing-topics=()"
                )
                headers["Cross-Origin-Opener-Policy"] = "same-origin"
                if scope.get("scheme") == "https":
                    headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
            await send(message)

        await self.app(scope, receive, secured_send)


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
                elapsed_seconds = time.perf_counter() - started_at
                elapsed_ms = elapsed_seconds * 1000
                api_metrics.observe(
                    str(scope.get("method") or "UNKNOWN"),
                    int(message.get("status") or 500),
                    elapsed_seconds,
                )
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
            if not response_started:
                api_metrics.observe(
                    str(scope.get("method") or "UNKNOWN"),
                    500,
                    elapsed_ms / 1000,
                )
            if not response_started and elapsed_ms >= self.slow_ms:
                log.exception(
                    "slow_api_request_failed",
                    method=scope.get("method"),
                    path=scope.get("path"),
                    duration_ms=round(elapsed_ms, 1),
                )
            raise
