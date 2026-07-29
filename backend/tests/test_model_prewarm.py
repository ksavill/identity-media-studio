import sqlalchemy as sa

from studio.db.models import AuditEvent, Job, JobStatus, JobType
from tests.conftest import drain_jobs, requires_db

pytestmark = requires_db


async def test_worker_model_prewarm_and_eviction(
    api,
    session_factory,
    settings,
):
    client, application = api
    providers = (await client.get("/api/v1/model-providers")).json()
    provider = next(row for row in providers if row["key"] == "stub-asr")
    engine = application.state.engines.get("stub-asr")
    assert engine.cache_status().loaded is False

    wrong = await client.post(
        f"/api/v1/model-providers/{provider['id']}/prewarm-cache",
        json={
            "confirmation": "prewarm-the-wrong-cache",
            "reason": "Prepare the evaluated transcription model for the shift",
            "lane": "cpu",
        },
    )
    assert wrong.status_code == 422

    queued = await client.post(
        f"/api/v1/model-providers/{provider['id']}/prewarm-cache",
        json={
            "confirmation": "prewarm-stub-asr-cache",
            "reason": "Prepare the evaluated transcription model for the shift",
            "lane": "cpu",
        },
    )
    assert queued.status_code == 201, queued.text
    assert queued.json()["type"] == "prewarm_model"
    assert queued.json()["status"] == "queued"
    job_id = queued.json()["id"]

    duplicate = await client.post(
        f"/api/v1/model-providers/{provider['id']}/prewarm-cache",
        json={
            "confirmation": "prewarm-stub-asr-cache",
            "reason": "Prepare the evaluated transcription model for the shift",
            "lane": "cpu",
        },
    )
    assert duplicate.status_code == 409

    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )
    assert engine.cache_status().loaded is True
    async with session_factory() as session:
        job = await session.get(Job, job_id)
        assert job is not None
        assert job.type == JobType.PREWARM_MODEL
        assert job.status == JobStatus.SUCCEEDED
        assert job.payload["result"] == {
            "loaded": True,
            "entries": 1,
            "capacity": 1,
            "policy": "lazy",
            "identity": "stub-asr",
            "scope": "worker_process",
        }
        actions = set(
            (
                await session.execute(
                    sa.select(AuditEvent.action).where(
                        AuditEvent.entity_id == provider["id"]
                    )
                )
            ).scalars()
        )
        assert "model_provider_cache_prewarm_queued" in actions
        assert "model_provider_cache_prewarmed" in actions

    evicted = await client.post(
        f"/api/v1/model-providers/{provider['id']}/evict-cache",
        json={
            "confirmation": "evict-stub-asr-cache",
            "reason": "Release the test worker model after verification",
        },
    )
    assert evicted.status_code == 200, evicted.text
    assert engine.cache_status().loaded is False
