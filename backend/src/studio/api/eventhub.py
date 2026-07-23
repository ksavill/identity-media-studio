"""LISTEN studio_events → fan out to SSE clients (one pg connection, N queues)."""

import asyncio
import contextlib

import asyncpg

from studio.core.logging import get_logger
from studio.events import CHANNEL

log = get_logger("studio.events")


class EventHub:
    def __init__(self, dsn: str):
        self._dsn = dsn
        self._conn: asyncpg.Connection | None = None
        self._clients: set[asyncio.Queue[str]] = set()
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        while True:
            try:
                self._conn = await asyncpg.connect(self._dsn)
                await self._conn.add_listener(CHANNEL, self._on_notify)
                log.info("event hub listening", channel=CHANNEL)
                while True:
                    await asyncio.sleep(30)
                    await self._conn.execute("SELECT 1")
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("event hub connection lost; retrying in 3s")
                await asyncio.sleep(3)
            finally:
                if self._conn is not None:
                    with contextlib.suppress(Exception):
                        await self._conn.close()
                    self._conn = None

    def _on_notify(self, _conn, _pid, _channel, payload: str) -> None:
        for q in list(self._clients):
            if q.qsize() < 500:
                q.put_nowait(payload)

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue()
        self._clients.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._clients.discard(q)

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
