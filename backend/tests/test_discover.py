"""Stats, search, and global-speaker export."""

import uuid
import zipfile

import httpx
import pytest
import sqlalchemy as sa

from studio.db.models import AssetKind, Job, JobType, Lane
from studio.jobs import queue as job_queue
from studio.jobs.context import JobContext
from studio.jobs.handlers.export import handle_export_speakers
from tests.conftest import drain_jobs, make_test_app, make_wav, requires_db
from tests.test_speaker_hub import _seed

pytestmark = requires_db


@pytest.fixture
async def api(session_factory, settings):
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


async def test_stats_and_search(api, session_factory, settings, tmp_path):
    client, application = api

    r = await client.post("/api/v1/projects", json={"name": "discover-p"})
    project_id = r.json()["id"]
    wav = make_wav(tmp_path / "d.wav", duration_s=6.0)
    r = await client.post(
        f"/api/v1/projects/{project_id}/media", files={"file": ("d.wav", wav.read_bytes(), "audio/wav")}
    )
    media_id = r.json()["id"]
    await drain_jobs(session_factory, application.state.storage, application.state.engines, settings)
    await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "diarize_transcribe", "params": {"engine": "stub-diarize-transcribe"}},
    )
    await drain_jobs(session_factory, application.state.storage, application.state.engines, settings)

    stats = (await client.get(f"/api/v1/projects/{project_id}/stats")).json()
    assert stats["media_count"] == 1
    assert stats["ready_count"] == 1
    assert stats["segment_count"] == 3
    assert stats["speaker_count"] == 2
    assert 5900 <= stats["total_duration_ms"] <= 6100

    hits = (await client.get("/api/v1/search", params={"q": "stub fused"})).json()
    assert any(h["kind"] == "text" and h["media_file_id"] == media_id for h in hits)
    hits = (await client.get("/api/v1/search", params={"q": "d.wav"})).json()
    assert any(h["kind"] == "name" for h in hits)


async def test_global_speaker_export(session_factory, storage, registry, settings, tmp_path):
    _, _, _, g_alice, _ = await _seed(session_factory, storage, tmp_path)
    async with session_factory() as session:
        job = await job_queue.enqueue(
            session,
            type=JobType.EXPORT_SPEAKERS,
            payload={"global_speaker_id": str(g_alice)},
        )
        await session.commit()
        job_id = job.id

    async with session_factory() as session:
        job = await session.get(Job, job_id)
        ctx = JobContext(
            job=job, session_factory=session_factory, storage=storage,
            engines=registry, settings=settings, work_dir=tmp_path / "w",
        )
        (tmp_path / "w").mkdir(exist_ok=True)
    await handle_export_speakers(ctx)

    async with session_factory() as session:
        from studio.db.models import Asset

        asset = (
            await session.execute(
                sa.select(Asset).where(Asset.kind == AssetKind.EXPORT_BUNDLE).limit(1)
            )
        ).scalar_one()
        # alice: 2 files × 7s = 14s of speech in the bundle
        assert asset.meta["seconds"] == 14.0
        assert len(asset.meta["sources"]) == 2
        with zipfile.ZipFile(storage.path_for(asset.uri)) as zf:
            names = zf.namelist()
            assert "manifest.json" in names
            assert any(n.endswith(".wav") for n in names)


async def test_attention_counts_only_unresolved_failures(api, session_factory):
    client, _application = api
    project = await client.post("/api/v1/projects", json={"name": "failure-count-project"})
    project_id = uuid.UUID(project.json()["id"])

    failed_ids = []
    async with session_factory() as session:
        for _ in range(2):
            job = await job_queue.enqueue(
                session,
                type=JobType.MATCH_SPEAKERS,
                project_id=project_id,
                payload={"project_id": str(project_id)},
                max_attempts=1,
            )
            failed_ids.append(job.id)
        await session.commit()
    for job_id in failed_ids:
        async with session_factory() as session:
            await job_queue.claim_next(session, Lane.CPU, "w")
        async with session_factory() as session:
            await job_queue.fail(session, job_id, "matching failed")
    async with session_factory() as session:
        await job_queue.dismiss_failure(session, failed_ids[0])

    overview = await client.get("/api/v1/workspace/overview")
    assert overview.json()["attention"]["failed_jobs"] == 1
    stats = await client.get(f"/api/v1/projects/{project_id}/stats")
    assert stats.json()["failed_jobs"] == 1
