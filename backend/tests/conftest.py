"""Test fixtures: isolated studio_test database (migrated via Alembic), tmp storage,
stub-engine registry, and an inline job runner standing in for the worker."""

import asyncio
import os
import tempfile
import uuid
from pathlib import Path

# Point studio at the test database BEFORE any studio import resolves settings.
TEST_DB_URL = os.environ.setdefault(
    "STUDIO_TEST_DATABASE_URL", "postgresql+asyncpg://studio:studio@localhost:5433/studio_test"
)
os.environ["STUDIO_DATABASE_URL"] = TEST_DB_URL
os.environ["STUDIO_DATA_DIR"] = tempfile.mkdtemp(prefix="studio-test-data-")
os.environ["STUDIO_AUTH_DISABLED"] = "false"
os.environ["STUDIO_SECRET_KEY"] = "studio-tests-only-secret"
os.environ["STUDIO_INITIAL_ADMIN_EMAIL"] = "admin@studio.test"
os.environ["STUDIO_INITIAL_ADMIN_PASSWORD"] = "test-admin-password"
os.environ["STUDIO_INITIAL_ADMIN_FORCE_PASSWORD_CHANGE"] = "false"

import numpy as np
import pytest
import soundfile as sf
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from studio.core.config import get_settings
from studio.db.base import Base
from studio.db.models import JobStatus, Lane
from studio.engines.registry import EngineRegistry, build_default_registry
from studio.jobs import queue as job_queue
from studio.jobs.context import JobContext
from studio.storage import LocalStorage
from tests.stub_engines import (
    StubAlignment,
    StubAsr,
    StubAudioEvents,
    StubDiarization,
    StubEmbedding,
    StubFaceDetection,
    StubFaceReplacement,
    StubFaceTracking,
    StubFused,
    StubSemanticEmbedding,
    StubSeparation,
    StubTranslation,
    StubVc,
)


def _ensure_test_db() -> bool:
    """Create studio_test and migrate it. Returns False if Postgres is unreachable."""
    import asyncpg

    async def _create() -> None:
        admin_dsn = TEST_DB_URL.replace("postgresql+asyncpg://", "postgresql://", 1)
        admin_dsn = admin_dsn.rsplit("/", 1)[0] + "/postgres"
        conn = await asyncpg.connect(admin_dsn, timeout=5)
        try:
            db_name = TEST_DB_URL.rsplit("/", 1)[1]
            exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname=$1", db_name)
            if not exists:
                await conn.execute(f'CREATE DATABASE "{db_name}"')
        finally:
            await conn.close()

    try:
        asyncio.run(_create())
    except Exception:
        return False

    from alembic import command
    from alembic.config import Config

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    os.environ["STUDIO_ALEMBIC_URL"] = TEST_DB_URL
    command.upgrade(cfg, "head")
    return True


_DB_AVAILABLE = _ensure_test_db()

requires_db = pytest.mark.skipif(not _DB_AVAILABLE, reason="test Postgres unavailable")


@pytest.fixture(scope="session")
def settings():
    get_settings.cache_clear()
    return get_settings()


@pytest.fixture
async def session_factory(settings):
    if not _DB_AVAILABLE:
        pytest.skip("test Postgres unavailable")
    engine = create_async_engine(TEST_DB_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    # Clean slate per test.
    async with engine.begin() as conn:
        tables = ", ".join(f'"{t.name}"' for t in reversed(Base.metadata.sorted_tables))
        await conn.exec_driver_sql(f"TRUNCATE {tables} RESTART IDENTITY CASCADE")
    yield factory
    await engine.dispose()


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "data")


@pytest.fixture
def registry():
    return build_test_registry()


def build_test_registry() -> EngineRegistry:
    """Production engines plus explicitly registered test doubles."""
    registry = build_default_registry()
    for engine in (
        StubSeparation(),
        StubDiarization(),
        StubAsr(),
        StubAlignment(),
        StubAudioEvents(),
        StubTranslation(),
        StubFused(),
        StubEmbedding(),
        StubSemanticEmbedding(),
        StubVc(),
        StubFaceDetection(),
        StubFaceTracking(),
        StubFaceReplacement(),
    ):
        registry.register(engine)
    return registry


def make_test_app():
    """Build the API with test doubles that never enter the production registry."""
    from studio.api.app import app

    return app(engine_registry=build_test_registry())


def make_wav(
    path: Path,
    *,
    duration_s: float = 6.0,
    sample_rate: int = 16000,
    block_s: float = 2.0,
    amplitudes: tuple[float, ...] = (0.1, 0.4),
    freq: float = 220.0,
) -> Path:
    """Tone wav whose amplitude alternates per block — pairs with StubDiarization's
    2s alternating speakers and StubEmbedding's amplitude-bucket vectors."""
    t = np.arange(int(duration_s * sample_rate)) / sample_rate
    signal = np.sin(2 * np.pi * freq * t).astype(np.float32)
    block = int(block_s * sample_rate)
    for i in range(0, len(signal), block):
        amp = amplitudes[(i // block) % len(amplitudes)]
        signal[i : i + block] *= amp
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), signal, sample_rate, subtype="PCM_16")
    return path


@pytest.fixture
def wav_factory(tmp_path):
    def _make(name: str = "tone.wav", **kwargs) -> Path:
        return make_wav(tmp_path / name, **kwargs)

    return _make


@pytest.fixture
async def api(session_factory):
    """Admin-authenticated API client and application, shared across test modules.

    Yields ``(client, application)``. Modules that need a different shape (or a
    differently-authenticated client) define their own ``api`` fixture, which overrides
    this one locally.
    """
    import httpx

    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text
            yield client, application


async def drain_jobs(session_factory, storage, registry, settings, *, max_jobs: int = 50) -> int:
    """Inline worker: run queued jobs to completion; failures raise."""
    from studio.jobs.handlers import HANDLERS

    ran = 0
    for _ in range(max_jobs):
        job = None
        for lane in (Lane.CPU, Lane.GPU):
            async with session_factory() as session:
                job = await job_queue.claim_next(session, lane, "test-worker")
            if job is not None:
                break
        if job is None:
            break
        work_dir = Path(tempfile.mkdtemp(prefix=f"studio-test-job-{uuid.uuid4().hex[:6]}-"))
        ctx = JobContext(
            job=job,
            session_factory=session_factory,
            storage=storage,
            engines=registry,
            settings=settings,
            work_dir=work_dir,
        )
        try:
            await HANDLERS[job.type](ctx)
        except Exception:
            async with session_factory() as session:
                await job_queue.fail(session, job.id, "test failure")
            raise
        async with session_factory() as session:
            await job_queue.complete(session, job.id)
            from studio.services import provider_routing

            await provider_routing.record_job_usage(
                session,
                job_id=job.id,
                success=True,
                error_code=None,
                latency_ms=0,
            )
        ran += 1
    return ran


async def job_statuses(session_factory) -> list[tuple[str, JobStatus]]:
    import sqlalchemy as sa

    from studio.db.models import Job

    async with session_factory() as session:
        rows = (await session.execute(sa.select(Job.type, Job.status))).all()
    return [(t.value, s) for t, s in rows]
