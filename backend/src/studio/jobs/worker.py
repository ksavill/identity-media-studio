"""The studio worker: lane-based job executor (ADR-1).

One worker process per box. The gpu lane runs serially (concurrency 1) so models
never fight for VRAM; the cpu lane runs ffmpeg/peaks/export work in parallel.
"""

import asyncio
import shutil
import socket
import tempfile
import uuid
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from studio.core.config import Settings
from studio.core.logging import get_logger
from studio.db.models import Job, Lane
from studio.engines.registry import EngineRegistry
from studio.gpu import GpuCoordinator
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.jobs.failures import classify_exception
from studio.jobs.handlers import HANDLERS
from studio.storage import Storage

log = get_logger("studio.worker")


class Worker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        storage: Storage,
        engines: EngineRegistry,
        settings: Settings,
        gpu: GpuCoordinator | None = None,
    ):
        self.session_factory = session_factory
        self.storage = storage
        self.engines = engines
        self.settings = settings
        self.gpu = gpu or GpuCoordinator()
        self.worker_id = f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self._stop = asyncio.Event()

    async def run(self) -> None:
        log.info("worker starting", worker_id=self.worker_id)
        lanes = [
            *([Lane.GPU] * self.settings.gpu_lane_concurrency),
            *([Lane.CPU] * self.settings.cpu_lane_concurrency),
        ]
        tasks = [asyncio.create_task(self._lane_loop(lane, i)) for i, lane in enumerate(lanes)]
        tasks.append(asyncio.create_task(self._janitor_loop()))
        try:
            await self._stop.wait()
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            log.info("worker stopped", worker_id=self.worker_id)

    def stop(self) -> None:
        self._stop.set()

    async def _lane_loop(self, lane: Lane, slot: int) -> None:
        while True:
            job: Job | None = None
            try:
                async with self.session_factory() as session:
                    job = await queue.claim_next(session, lane, self.worker_id)
                if job is None:
                    await asyncio.sleep(self.settings.worker_poll_seconds)
                    continue
                await self._run_job(job)
            except asyncio.CancelledError:
                if job is not None:
                    async with self.session_factory() as session:
                        await queue.requeue(session, job.id)
                raise
            except Exception:
                log.exception("lane loop error", lane=lane.value, slot=slot)
                await asyncio.sleep(self.settings.worker_poll_seconds)

    async def _run_job(self, job: Job) -> None:
        handler = HANDLERS.get(job.type)
        log.info("job start", job_id=str(job.id), type=job.type.value, lane=job.lane.value)
        if handler is None:
            async with self.session_factory() as session:
                await queue.fail(
                    session,
                    job.id,
                    f"no handler for job type {job.type.value}",
                    error_code="handler_unavailable",
                    remediation="Update the worker to a version that supports this job type.",
                )
            return

        work_dir = Path(tempfile.mkdtemp(prefix=f"studio-job-{job.id.hex[:8]}-"))
        ctx = JobContext(
            job=job,
            session_factory=self.session_factory,
            storage=self.storage,
            engines=self.engines,
            settings=self.settings,
            work_dir=work_dir,
        )
        heartbeat = asyncio.create_task(self._heartbeat_loop(job.id))
        try:
            if job.lane == Lane.GPU:
                async with self.gpu.reserve(f"job:{job.id}") as lease:
                    log.info("gpu acquired", owner=lease.owner, wait_ms=round(lease.wait_ms, 1))
                    await handler(ctx)
            else:
                await handler(ctx)
            async with self.session_factory() as session:
                await queue.complete(session, job.id)
            log.info("job done", job_id=str(job.id), type=job.type.value)
        except queue.JobCanceled:
            log.info("job canceled", job_id=str(job.id))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("job failed", job_id=str(job.id), type=job.type.value)
            failure = classify_exception(exc)
            async with self.session_factory() as session:
                await queue.fail(
                    session,
                    job.id,
                    failure.message,
                    error_code=failure.code,
                    remediation=failure.remediation,
                    transient=failure.transient,
                )
        finally:
            heartbeat.cancel()
            shutil.rmtree(work_dir, ignore_errors=True)

    async def _heartbeat_loop(self, job_id: uuid.UUID) -> None:
        while True:
            await asyncio.sleep(self.settings.job_heartbeat_seconds)
            try:
                async with self.session_factory() as session:
                    await queue.touch(session, job_id)
            except Exception:
                log.exception("heartbeat failed", job_id=str(job_id))

    async def _janitor_loop(self) -> None:
        """Requeue jobs whose worker died (heartbeat timeout)."""
        while True:
            await asyncio.sleep(self.settings.job_stale_seconds)
            try:
                async with self.session_factory() as session:
                    n = await queue.requeue_stale(session, self.settings.job_stale_seconds)
                if n:
                    log.info("requeued stale jobs", count=n)
            except Exception:
                log.exception("janitor failed")
