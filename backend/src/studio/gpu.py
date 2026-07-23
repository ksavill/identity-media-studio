"""In-process GPU ownership shared by jobs and realtime sessions."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass


@dataclass
class GpuLease:
    coordinator: GpuCoordinator
    owner: str
    wait_ms: float
    acquired_at: float
    _released: bool = False

    async def release(self) -> None:
        if not self._released:
            self._released = True
            await self.coordinator.release(self)


class GpuCoordinator:
    """Fair asyncio lock with observable ownership and queue depth."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._state_lock = asyncio.Lock()
        self._owner: str | None = None
        self._waiters = 0
        self._acquisitions = 0

    async def acquire(self, owner: str) -> GpuLease:
        started = time.monotonic()
        async with self._state_lock:
            self._waiters += 1
        try:
            await self._lock.acquire()
        finally:
            async with self._state_lock:
                self._waiters -= 1
        acquired = time.monotonic()
        async with self._state_lock:
            self._owner = owner
            self._acquisitions += 1
        return GpuLease(self, owner, (acquired - started) * 1000, acquired)

    async def release(self, lease: GpuLease) -> None:
        async with self._state_lock:
            if self._owner != lease.owner:
                raise RuntimeError("GPU lease owner mismatch")
            self._owner = None
        self._lock.release()

    async def snapshot(self) -> dict[str, object]:
        async with self._state_lock:
            return {
                "owner": self._owner,
                "waiters": self._waiters,
                "acquisitions": self._acquisitions,
            }

    @asynccontextmanager
    async def reserve(self, owner: str):
        lease = await self.acquire(owner)
        try:
            yield lease
        finally:
            await lease.release()
