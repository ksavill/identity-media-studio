import uuid
from datetime import UTC, datetime

import httpx
import pytest

from studio.db.models import Job, JobStatus, JobType, Lane, Project
from studio.jobs import queue
from studio.services.processing_quotas import ProcessingQuotaExceeded
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


async def test_enqueue_claim_complete(session_factory):
    async with session_factory() as session:
        job = await queue.enqueue(session, type=JobType.INGEST, payload={"x": 1})
        await session.commit()
        job_id = job.id

    async with session_factory() as session:
        claimed = await queue.claim_next(session, Lane.CPU, "w1")
        assert claimed is not None and claimed.id == job_id
        assert claimed.status == JobStatus.RUNNING
        assert claimed.attempts == 1

    async with session_factory() as session:
        assert await queue.claim_next(session, Lane.CPU, "w2") is None  # nothing left
        await queue.complete(session, job_id)

    async with session_factory() as session:
        job = await session.get(Job, job_id)
        assert job.status == JobStatus.SUCCEEDED
        assert job.progress == 1.0


async def test_processing_quota_counts_root_submissions_not_pipeline_children(
    session_factory,
):
    async with session_factory() as session:
        project = Project(
            name="quota-roots",
            settings={
                "processing_quota": {
                    "max_active_submissions": 1,
                    "max_daily_submissions": 2,
                }
            },
        )
        session.add(project)
        await session.flush()
        root = await queue.enqueue(
            session,
            type=JobType.INGEST,
            project_id=project.id,
        )
        child = await queue.enqueue(
            session,
            type=JobType.DIARIZE,
            project_id=project.id,
            internal_chain=True,
        )
        await session.commit()
        root_id = root.id
        child_id = child.id
        assert root.payload["_submission"]["root"] is True
        assert "_submission" not in child.payload

    async with session_factory() as session:
        with pytest.raises(ProcessingQuotaExceeded) as blocked:
            await queue.enqueue(
                session,
                type=JobType.INGEST,
                project_id=project.id,
            )
        assert blocked.value.dimension == "active submissions"
        await session.rollback()

    async with session_factory() as session:
        await queue.complete(session, root_id)
        second = await queue.enqueue(
            session,
            type=JobType.INGEST,
            project_id=project.id,
        )
        await session.commit()
        second_id = second.id

    async with session_factory() as session:
        await queue.complete(session, second_id)
        with pytest.raises(ProcessingQuotaExceeded) as blocked:
            await queue.enqueue(
                session,
                type=JobType.INGEST,
                project_id=project.id,
            )
        assert blocked.value.dimension == "daily submissions"
        await session.rollback()
        assert await session.get(Job, child_id) is not None


async def test_lanes_and_priority(session_factory):
    async with session_factory() as session:
        await queue.enqueue(session, type=JobType.DIARIZE, lane=Lane.GPU, priority=0)
        high = await queue.enqueue(session, type=JobType.SEPARATE, lane=Lane.GPU, priority=5)
        await session.commit()
        high_id = high.id

    async with session_factory() as session:
        assert await queue.claim_next(session, Lane.CPU, "w") is None
        first = await queue.claim_next(session, Lane.GPU, "w")
        assert first.id == high_id  # priority wins


async def test_fail_retries_then_fails(session_factory):
    async with session_factory() as session:
        job = await queue.enqueue(session, type=JobType.INGEST, max_attempts=2)
        await session.commit()
        job_id = job.id

    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        await queue.fail(
            session,
            job_id,
            "connection timed out",
            error_code="service_temporarily_unavailable",
            remediation="Studio will retry automatically.",
            transient=True,
        )
    async with session_factory() as session:
        job = await session.get(Job, job_id)
        assert job.status == JobStatus.QUEUED  # attempt 1 of 2 → requeued

    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        await queue.fail(
            session,
            job_id,
            "connection timed out again",
            error_code="service_temporarily_unavailable",
            remediation="Retry later.",
            transient=True,
        )
    async with session_factory() as session:
        job = await session.get(Job, job_id)
        assert job.status == JobStatus.FAILED
        assert "timed out again" in job.error
        assert job.error_code == "service_temporarily_unavailable"
        assert job.error_is_transient is True


async def test_provider_retry_policy_delays_and_allow_lists_automatic_retry(session_factory):
    async with session_factory() as session:
        job = await queue.enqueue(
            session,
            type=JobType.INGEST,
            max_attempts=4,
            payload={
                "_provider_retry": {
                    "max_attempts": 4,
                    "retry_base_seconds": 5,
                    "retry_max_seconds": 20,
                    "retryable_error_codes": ["provider_rate_limited"],
                    "provider_keys": ["hosted-test"],
                }
            },
        )
        await session.commit()
        job_id = job.id

    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        before = datetime.now(UTC)
        await queue.fail(
            session,
            job_id,
            "provider returned 429",
            error_code="provider_rate_limited",
            transient=True,
        )
        delayed = await session.get(Job, job_id)
        assert delayed.status == JobStatus.QUEUED
        assert delayed.available_at >= before
        assert (delayed.available_at - before).total_seconds() >= 4.5

    async with session_factory() as session:
        assert await queue.claim_next(session, Lane.CPU, "too-early") is None
        delayed = await session.get(Job, job_id)
        delayed.available_at = datetime.now(UTC)
        await session.commit()
    async with session_factory() as session:
        claimed = await queue.claim_next(session, Lane.CPU, "w")
        assert claimed is not None and claimed.id == job_id
    async with session_factory() as session:
        await queue.fail(
            session,
            job_id,
            "a different transient failure",
            error_code="service_temporarily_unavailable",
            transient=True,
        )
        blocked = await session.get(Job, job_id)
        assert blocked.status == JobStatus.FAILED
        assert blocked.attempts == 2
        assert blocked.max_attempts == 4


async def test_permanent_failure_does_not_consume_automatic_retry(session_factory):
    async with session_factory() as session:
        job = await queue.enqueue(session, type=JobType.INGEST)
        await session.commit()
        job_id = job.id
    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        await queue.fail(
            session,
            job_id,
            "source asset is missing",
            error_code="missing_asset",
            remediation="Re-upload the source.",
        )
    async with session_factory() as session:
        failed = await session.get(Job, job_id)
        assert failed.status == JobStatus.FAILED
        assert failed.attempts == 1
        assert failed.max_attempts == 2
        assert failed.error_code == "missing_asset"
        assert failed.error_remediation == "Re-upload the source."


async def test_external_job_text_replaces_postgres_invalid_nul(session_factory):
    async with session_factory() as session:
        job = await queue.enqueue(session, type=JobType.INGEST)
        await session.commit()
        job_id = job.id
    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        await queue.update_progress(session, job_id, 0.5, "native\x00progress")
    async with session_factory() as session:
        await queue.fail(
            session,
            job_id,
            "native\x00error",
            error_code="native\x00failure",
            remediation="retry\x00the stage",
        )
    async with session_factory() as session:
        failed = await session.get(Job, job_id)
        assert failed.progress_message == "native\ufffdprogress"
        assert failed.error == "native\ufffderror"
        assert failed.error_code == "native\ufffdfailure"
        assert failed.error_remediation == "retry\ufffdthe stage"


async def test_cancel_running_job_raises_in_progress(session_factory):
    async with session_factory() as session:
        job = await queue.enqueue(session, type=JobType.INGEST)
        await session.commit()
        job_id = job.id
    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        await queue.cancel(session, job_id)
    async with session_factory() as session:
        with pytest.raises(queue.JobCanceled):
            await queue.update_progress(session, job_id, 0.5, "step")


async def test_canceled_job_cannot_be_completed(session_factory):
    async with session_factory() as session:
        job = await queue.enqueue(session, type=JobType.INGEST)
        await session.commit()
        job_id = job.id
    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        await queue.cancel(session, job_id)
    async with session_factory() as session:
        with pytest.raises(queue.JobCanceled):
            await queue.complete(session, job_id)
    async with session_factory() as session:
        job = await session.get(Job, job_id)
        assert job.status == JobStatus.CANCELED


async def test_failed_job_can_be_manually_retried(session_factory):
    async with session_factory() as session:
        job = await queue.enqueue(
            session,
            type=JobType.INGEST,
            payload={"media_file_id": "00000000-0000-0000-0000-000000000001"},
        )
        await session.commit()
        job_id = job.id

    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        await queue.update_progress(session, job_id, 0.6, "rendering")
    async with session_factory() as session:
        await queue.fail(session, job_id, "ffmpeg exited with code 1")

    async with session_factory() as session:
        retried = await queue.retry_failed(session, job_id)
        assert retried is not None
        assert retried.id != job_id
        assert retried.status == JobStatus.QUEUED
        assert retried.progress == 0.0
        assert retried.progress_message == "Queued as a manual retry"
        assert retried.error is None
        assert retried.attempts == 0
        assert retried.started_at is None
        assert retried.finished_at is None
        assert retried.retry_of_job_id == job_id
        original = await session.get(Job, job_id)
        assert original.resolution == "retried"
        assert original.resolved_at is not None
        assert original.resolved_by_job_id == retried.id


async def test_redacted_voice_lab_script_cannot_be_retried(session_factory):
    render_id = uuid.uuid4()
    async with session_factory() as session:
        job = await queue.enqueue(
            session,
            type=JobType.VOICE_LAB,
            payload={"render_id": str(render_id), "script": "hello"},
        )
        await session.commit()
        queued_job_id = job.id

    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        job = await session.get(Job, queued_job_id)
        job.payload = {"render_id": str(render_id), "script": "[redacted after dispatch]"}
        await session.commit()
    async with session_factory() as session:
        await queue.fail(session, queued_job_id, "provider unavailable")

    async with session_factory() as session:
        with pytest.raises(queue.JobRetryUnavailable, match="script was removed"):
            await queue.retry_failed(session, queued_job_id)


async def test_success_resolves_older_failure_for_same_target(session_factory):
    async with session_factory() as session:
        project = Project(name="supersede-project")
        session.add(project)
        await session.flush()
        failed = await queue.enqueue(
            session,
            type=JobType.MATCH_SPEAKERS,
            project_id=project.id,
            payload={"project_id": str(project.id)},
        )
        await session.commit()
        failed_id = failed.id
        project_id = project.id
    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        await queue.fail(session, failed_id, "old matching bug")

    async with session_factory() as session:
        succeeded = await queue.enqueue(
            session,
            type=JobType.MATCH_SPEAKERS,
            project_id=project_id,
            payload={"project_id": str(project_id)},
        )
        await session.commit()
        succeeded_id = succeeded.id
    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        await queue.complete(session, succeeded_id)
    async with session_factory() as session:
        historical = await session.get(Job, failed_id)
        assert historical.resolution == "superseded"
        assert historical.resolved_at is not None
        assert historical.resolved_by_job_id == succeeded_id


async def test_worker_loss_gets_one_bounded_retry(session_factory):
    async with session_factory() as session:
        job = await queue.enqueue(session, type=JobType.INGEST)
        await session.commit()
        job_id = job.id
    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        assert await queue.requeue_stale(session, 0) == 1
    async with session_factory() as session:
        retried = await session.get(Job, job_id)
        assert retried.status == JobStatus.QUEUED
        assert retried.error_code == "worker_lost"

    async with session_factory() as session:
        await queue.claim_next(session, Lane.CPU, "w")
    async with session_factory() as session:
        assert await queue.requeue_stale(session, 0) == 1
    async with session_factory() as session:
        exhausted = await session.get(Job, job_id)
        assert exhausted.status == JobStatus.FAILED
        assert exhausted.attempts == exhausted.max_attempts == 2


async def test_jobs_api_surfaces_failure_details_and_retries(session_factory):
    async with session_factory() as session:
        project = Project(name="retry-api-project")
        session.add(project)
        await session.flush()
        job = await queue.enqueue(
            session,
            type=JobType.MATCH_SPEAKERS,
            lane=Lane.GPU,
            project_id=project.id,
            payload={"project_id": str(project.id), "params": {}},
        )
        await session.commit()
        job_id = job.id
    async with session_factory() as session:
        await queue.claim_next(session, Lane.GPU, "w")
    async with session_factory() as session:
        await queue.fail(session, job_id, "decoder could not read the source")

    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text

            response = await client.get(f"/api/v1/jobs/{job_id}")
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status"] == "failed"
            assert body["error"] == "decoder could not read the source"
            assert body["attempts"] == 1
            assert body["max_attempts"] == 2
            assert body["error_code"] == "internal_error"
            assert body["can_retry"] is True
            assert body["retry_unavailable_reason"] is None

            response = await client.post(f"/api/v1/jobs/{job_id}/retry")
            assert response.status_code == 200, response.text
            assert response.json()["status"] == "queued"
            assert response.json()["can_retry"] is False
            assert response.json()["retry_of_job_id"] == str(job_id)

            unresolved = await client.get("/api/v1/jobs?status=failed&limit=50")
            assert all(item["id"] != str(job_id) for item in unresolved.json())
            history = await client.get("/api/v1/jobs?status=failed&include_resolved=true&limit=50")
            assert any(item["id"] == str(job_id) for item in history.json())

            response = await client.post(f"/api/v1/jobs/{job_id}/retry")
            assert response.status_code == 409
            assert "already been resolved" in response.json()["detail"]


async def test_jobs_api_blocks_retry_when_target_dependencies_are_gone(session_factory):
    async with session_factory() as session:
        job = await queue.enqueue(
            session,
            type=JobType.REPLACE_VOICE,
            payload={"render_id": str(uuid.uuid4())},
            lane=Lane.GPU,
        )
        await session.commit()
        job_id = job.id
    async with session_factory() as session:
        await queue.claim_next(session, Lane.GPU, "w")
    async with session_factory() as session:
        await queue.fail(session, job_id, "legacy render failed")

    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text
            detail = await client.get(f"/api/v1/jobs/{job_id}")
            assert detail.status_code == 200
            assert detail.json()["can_retry"] is False
            assert "render no longer exists" in detail.json()["retry_unavailable_reason"]
            retry = await client.post(f"/api/v1/jobs/{job_id}/retry")
            assert retry.status_code == 409
