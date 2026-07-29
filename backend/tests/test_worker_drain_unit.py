import asyncio
import uuid
from contextlib import suppress
from types import SimpleNamespace

from studio.db.models import Lane
from studio.jobs import queue
from studio.jobs.worker import Worker


class _SessionContext:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, exc_type, exc, traceback):
        return False


def _session_factory():
    return _SessionContext()


async def test_drain_stops_claiming_and_finishes_inflight_job(monkeypatch):
    settings = SimpleNamespace(worker_poll_seconds=60.0)
    worker = Worker(
        _session_factory,
        storage=object(),
        engines=object(),
        settings=settings,
    )
    started = asyncio.Event()
    release = asyncio.Event()
    claims = 0
    job = SimpleNamespace(id=uuid.uuid4())

    async def claim_next(session, lane, worker_id):
        nonlocal claims
        del session, lane, worker_id
        claims += 1
        return job

    async def run_job(candidate):
        assert candidate is job
        started.set()
        await release.wait()

    monkeypatch.setattr(queue, "claim_next", claim_next)
    monkeypatch.setattr(worker, "_run_job", run_job)
    task = asyncio.create_task(worker._lane_loop(Lane.CPU, 0))
    await asyncio.wait_for(started.wait(), timeout=1)

    worker.stop()
    await asyncio.sleep(0)
    assert task.done() is False
    release.set()
    await asyncio.wait_for(task, timeout=1)
    assert claims == 1


async def test_idle_worker_wakes_immediately_for_drain(monkeypatch):
    settings = SimpleNamespace(worker_poll_seconds=60.0)
    worker = Worker(
        _session_factory,
        storage=object(),
        engines=object(),
        settings=settings,
    )
    claimed = asyncio.Event()

    async def claim_next(session, lane, worker_id):
        del session, lane, worker_id
        claimed.set()
        return None

    monkeypatch.setattr(queue, "claim_next", claim_next)
    task = asyncio.create_task(worker._lane_loop(Lane.CPU, 0))
    await asyncio.wait_for(claimed.wait(), timeout=1)
    worker.stop()
    await asyncio.wait_for(task, timeout=1)


async def test_deadline_cancellation_requeues_claimed_job(monkeypatch):
    settings = SimpleNamespace(worker_poll_seconds=60.0)
    worker = Worker(
        _session_factory,
        storage=object(),
        engines=object(),
        settings=settings,
    )
    started = asyncio.Event()
    job = SimpleNamespace(id=uuid.uuid4())
    requeued = []

    async def claim_next(session, lane, worker_id):
        del session, lane, worker_id
        return job

    async def run_job(candidate):
        assert candidate is job
        started.set()
        await asyncio.Event().wait()

    async def requeue(session, job_id):
        del session
        requeued.append(job_id)

    monkeypatch.setattr(queue, "claim_next", claim_next)
    monkeypatch.setattr(queue, "requeue", requeue)
    monkeypatch.setattr(worker, "_run_job", run_job)
    task = asyncio.create_task(worker._lane_loop(Lane.GPU, 0))
    await asyncio.wait_for(started.wait(), timeout=1)
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    assert requeued == [job.id]
