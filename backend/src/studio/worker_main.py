"""Entry point: `studio-worker` (or `python -m studio.worker_main`)."""

import asyncio
import contextlib
import signal

from studio.core.config import get_settings
from studio.core.logging import configure_logging
from studio.db.session import build_engine, build_session_factory
from studio.engines.registry import build_default_registry
from studio.gpu import GpuCoordinator
from studio.jobs.worker import Worker
from studio.storage import LocalStorage


async def _run() -> None:
    settings = get_settings()
    session_factory = build_session_factory(build_engine())
    storage = LocalStorage(settings.data_dir)
    gpu = GpuCoordinator()
    worker = Worker(
        session_factory=session_factory,
        storage=storage,
        engines=build_default_registry(),
        settings=settings,
        gpu=gpu,
    )

    # Studio's native RVC package provides offline and SOLA realtime VC.
    realtime = None
    if settings.realtime_port:
        from studio.realtime import RealtimeServer, streaming_available

        if streaming_available(settings):
            realtime = RealtimeServer(session_factory, storage, settings, gpu=gpu)
            await realtime.start()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        # add_signal_handler is not implemented on Windows event loops; KeyboardInterrupt
        # still lands as CancelledError via asyncio.run.
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, worker.stop)
    try:
        await worker.run()
    finally:
        if realtime is not None:
            await realtime.stop()


def main() -> None:
    configure_logging()
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_run())


if __name__ == "__main__":
    main()
