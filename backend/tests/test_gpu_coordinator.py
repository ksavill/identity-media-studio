import asyncio

from studio.gpu import GpuCoordinator


async def test_gpu_coordinator_serializes_and_reports_waiters():
    gpu = GpuCoordinator()
    first = await gpu.acquire("job:one")
    acquired = asyncio.Event()

    async def second_owner():
        lease = await gpu.acquire("realtime:two")
        acquired.set()
        await lease.release()

    task = asyncio.create_task(second_owner())
    await asyncio.sleep(0)
    state = await gpu.snapshot()
    assert state == {"owner": "job:one", "waiters": 1, "acquisitions": 1}
    assert not acquired.is_set()

    await first.release()
    await task
    final = await gpu.snapshot()
    assert final["owner"] is None
    assert final["waiters"] == 0
    assert final["acquisitions"] == 2
