"""Execution context handed to job handlers."""

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from studio.core.config import Settings
from studio.db.models import Job
from studio.engines.registry import EngineRegistry
from studio.jobs import queue
from studio.storage import Storage


@dataclass
class JobContext:
    job: Job
    session_factory: async_sessionmaker[AsyncSession]
    storage: Storage
    engines: EngineRegistry
    settings: Settings
    work_dir: Path  # scratch directory unique to this job run, cleaned afterwards

    async def progress(self, fraction: float, message: str = "") -> None:
        """Report progress. Raises JobCanceled if the job was canceled."""
        async with self.session_factory() as session:
            await queue.update_progress(session, self.job.id, fraction, message)
