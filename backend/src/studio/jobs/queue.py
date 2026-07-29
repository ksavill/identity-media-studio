"""Postgres-backed job queue (ADR-1): SELECT ... FOR UPDATE SKIP LOCKED.

The jobs table is the source of truth; every transition emits a NOTIFY event.
"""

import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.core.config import get_settings
from studio.core.request_context import request_principal
from studio.db.models import Job, JobStatus, JobType, Lane
from studio.services import processing_quotas


class JobCanceled(Exception):
    """Raised inside a handler when the job was canceled externally."""


class JobRetryUnavailable(ValueError):
    """Raised when a terminal job cannot be manually retried."""


def _postgres_text(value: str, limit: int) -> str:
    """Bound external text and replace NUL, which PostgreSQL text rejects."""
    return value.replace("\x00", "\N{REPLACEMENT CHARACTER}")[:limit]


def _job_event(job: Job) -> dict:
    return {
        "job_id": str(job.id),
        "type": job.type.value,
        "status": job.status.value,
        "progress": job.progress,
        "message": job.progress_message,
        "project_id": str(job.project_id) if job.project_id else None,
        "media_file_id": str(job.media_file_id) if job.media_file_id else None,
        "error": job.error,
        "error_code": job.error_code,
        "error_remediation": job.error_remediation,
        "resolved_at": job.resolved_at.isoformat() if job.resolved_at else None,
        "resolution": job.resolution,
        "available_at": job.available_at.isoformat() if job.available_at else None,
    }


def _target_key(job: Job) -> tuple[str, str] | None:
    if job.media_file_id is not None:
        return ("media", str(job.media_file_id))
    if job.project_id is not None:
        return ("project", str(job.project_id))
    payload = job.payload or {}
    for key in (
        "render_id",
        "voice_profile_id",
        "global_speaker_id",
        "project_id",
        "media_file_id",
    ):
        value = payload.get(key)
        if value:
            return (key, str(value))
    return None


def _static_retry_unavailable_reason(job: Job) -> str | None:
    if job.status != JobStatus.FAILED:
        return "Only failed jobs can be retried."
    if job.resolved_at is not None:
        return "This failure has already been resolved."
    if job.type == JobType.VOICE_LAB:
        script = (job.payload or {}).get("script")
        if isinstance(script, str) and script.startswith("[redacted"):
            return (
                "This script-based Voice Lab job cannot be retried because its script "
                "was removed after dispatch. Start a new script render from Voice Lab."
            )
    return None


def _can_automatically_retry(job: Job) -> bool:
    if job.type == JobType.VOICE_LAB:
        script = (job.payload or {}).get("script")
        if isinstance(script, str) and script.startswith("[redacted"):
            return False
    return True


def _provider_retry_policy(job: Job) -> dict | None:
    policy = (job.payload or {}).get("_provider_retry")
    return policy if isinstance(policy, dict) else None


def _automatic_retry_delay(job: Job, error_code: str) -> float | None:
    policy = _provider_retry_policy(job)
    if policy is None:
        return 0
    retryable = set(policy.get("retryable_error_codes") or [])
    if error_code not in retryable:
        return None
    base = max(0.1, float(policy.get("retry_base_seconds") or 2))
    maximum = max(base, float(policy.get("retry_max_seconds") or 300))
    return min(maximum, base * (2 ** max(0, job.attempts - 1)))


async def enqueue(
    session: AsyncSession,
    *,
    type: JobType,
    payload: dict | None = None,
    lane: Lane = Lane.CPU,
    priority: int = 0,
    project_id: uuid.UUID | None = None,
    media_file_id: uuid.UUID | None = None,
    max_attempts: int | None = None,
    internal_chain: bool = False,
) -> Job:
    resolved_payload = dict(payload or {})
    principal = request_principal()
    if principal and "requested_by" not in resolved_payload:
        resolved_payload["requested_by"] = principal
    if not internal_chain:
        quota = await processing_quotas.require_submission_allowed(
            session,
            project_id=project_id,
            settings=get_settings(),
        )
        resolved_payload["_submission"] = {
            "root": True,
            "actor": request_principal() or "system",
            "active_limit": quota.max_active_submissions,
            "daily_limit": quota.max_daily_submissions,
        }
    job = Job(
        type=type,
        lane=lane,
        priority=priority,
        payload=resolved_payload,
        project_id=project_id,
        media_file_id=media_file_id,
        max_attempts=max_attempts if max_attempts is not None else 2,
    )
    session.add(job)
    await session.flush()
    await events.emit(session, "job", **_job_event(job))
    return job


async def claim_next(session: AsyncSession, lane: Lane, worker_id: str) -> Job | None:
    """Claim the next queued job in a lane; None if the lane is empty."""
    now = datetime.now(UTC)
    stmt = (
        sa.select(Job)
        .where(
            Job.status == JobStatus.QUEUED,
            Job.lane == lane,
            Job.available_at <= now,
        )
        .order_by(Job.priority.desc(), Job.available_at.asc(), Job.queued_at.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = (await session.execute(stmt)).scalar_one_or_none()
    if job is None:
        return None
    job.status = JobStatus.RUNNING
    job.worker_id = worker_id
    job.attempts += 1
    job.started_at = now
    job.heartbeat_at = now
    job.error = None
    job.error_code = None
    job.error_remediation = None
    job.error_is_transient = None
    await events.emit(session, "job", **_job_event(job))
    await session.commit()
    return job


async def touch(session: AsyncSession, job_id: uuid.UUID) -> None:
    await session.execute(
        sa.update(Job)
        .where(Job.id == job_id, Job.status == JobStatus.RUNNING)
        .values(heartbeat_at=sa.func.now())
    )
    await session.commit()


async def update_progress(
    session: AsyncSession, job_id: uuid.UUID, progress: float, message: str = ""
) -> None:
    """Record progress; raises JobCanceled if the job was canceled externally."""
    job = await session.get(Job, job_id)
    if job is None:
        raise JobCanceled(f"job {job_id} vanished")
    if job.status == JobStatus.CANCELED:
        raise JobCanceled(str(job_id))
    job.progress = max(0.0, min(1.0, progress))
    job.progress_message = _postgres_text(message, 400)
    job.heartbeat_at = datetime.now(UTC)
    await events.emit(session, "job", **_job_event(job))
    await session.commit()


async def complete(session: AsyncSession, job_id: uuid.UUID) -> None:
    job = await session.get(Job, job_id)
    if job is None:
        return
    if job.status == JobStatus.CANCELED:
        # A handler can finish between cooperative cancellation checkpoints. Do
        # not let worker completion turn an acknowledged cancellation into success.
        raise JobCanceled(str(job_id))
    job.status = JobStatus.SUCCEEDED
    job.progress = 1.0
    job.finished_at = datetime.now(UTC)
    target_key = _target_key(job)
    if target_key is not None:
        failures = (
            (
                await session.execute(
                    sa.select(Job).where(
                        Job.id != job.id,
                        Job.type == job.type,
                        Job.status == JobStatus.FAILED,
                        Job.resolved_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        for failure in failures:
            if _target_key(failure) != target_key:
                continue
            failure.resolved_at = job.finished_at
            failure.resolution = "superseded"
            failure.resolved_by_job_id = job.id
            await events.emit(session, "job", **_job_event(failure))
    await events.emit(session, "job", **_job_event(job))
    await session.commit()


async def fail(
    session: AsyncSession,
    job_id: uuid.UUID,
    error: str,
    *,
    error_code: str = "internal_error",
    remediation: str | None = None,
    transient: bool = False,
) -> None:
    """Record a failure and retry only classified transient errors."""
    job = await session.get(Job, job_id)
    if job is None:
        return
    if job.status != JobStatus.CANCELED:
        job.error = _postgres_text(error, 2000)
        job.error_code = _postgres_text(error_code, 64)
        job.error_remediation = (
            _postgres_text(remediation, 2000) if remediation else None
        )
        job.error_is_transient = transient
        retry_delay = _automatic_retry_delay(job, error_code) if transient else None
        if (
            transient
            and retry_delay is not None
            and job.attempts < job.max_attempts
            and _can_automatically_retry(job)
        ):
            now = datetime.now(UTC)
            job.status = JobStatus.QUEUED
            job.progress = 0.0
            job.progress_message = (
                f"Retrying after {error_code.replace('_', ' ')} "
                f"in {retry_delay:g}s "
                f"(attempt {job.attempts + 1} of {job.max_attempts})"
            )[:400]
            job.worker_id = None
            job.heartbeat_at = None
            job.queued_at = now
            job.available_at = now + timedelta(seconds=retry_delay)
            job.started_at = None
        else:
            job.status = JobStatus.FAILED
            job.finished_at = datetime.now(UTC)
    await events.emit(session, "job", **_job_event(job))
    await session.commit()


async def requeue(session: AsyncSession, job_id: uuid.UUID) -> None:
    """Put a running job back in the queue without consuming an attempt outcome
    (worker shutdown path)."""
    job = await session.get(Job, job_id)
    if job is None or job.status != JobStatus.RUNNING:
        return
    job.status = JobStatus.QUEUED
    job.worker_id = None
    job.heartbeat_at = None
    job.available_at = datetime.now(UTC)
    job.attempts = max(0, job.attempts - 1)
    await events.emit(session, "job", **_job_event(job))
    await session.commit()


async def cancel(session: AsyncSession, job_id: uuid.UUID) -> Job | None:
    job = await session.get(Job, job_id)
    if job is None:
        return None
    if job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
        job.status = JobStatus.CANCELED
        job.finished_at = datetime.now(UTC)
        await events.emit(session, "job", **_job_event(job))
        await session.commit()
    return job


async def retry_failed(session: AsyncSession, job_id: uuid.UUID) -> Job | None:
    """Clone a failed job, preserving the failure as resolved history."""
    job = (
        await session.execute(sa.select(Job).where(Job.id == job_id).with_for_update())
    ).scalar_one_or_none()
    if job is None:
        return None
    unavailable_reason = _static_retry_unavailable_reason(job)
    if unavailable_reason:
        raise JobRetryUnavailable(unavailable_reason)

    quota = await processing_quotas.require_submission_allowed(
        session,
        project_id=job.project_id,
        settings=get_settings(),
    )
    now = datetime.now(UTC)
    retry_payload = dict(job.payload or {})
    retry_payload["_submission"] = {
        "root": True,
        "actor": request_principal() or "system",
        "active_limit": quota.max_active_submissions,
        "daily_limit": quota.max_daily_submissions,
    }
    retry = Job(
        type=job.type,
        lane=job.lane,
        priority=job.priority,
        payload=retry_payload,
        project_id=job.project_id,
        media_file_id=job.media_file_id,
        max_attempts=max(2, job.max_attempts),
        progress_message="Queued as a manual retry",
        retry_of_job_id=job.id,
        queued_at=now,
        available_at=now,
    )
    session.add(retry)
    await session.flush()
    job.resolved_at = now
    job.resolution = "retried"
    job.resolved_by_job_id = retry.id
    await events.emit(session, "job", **_job_event(job))
    await events.emit(session, "job", **_job_event(retry))
    await session.commit()
    return retry


async def dismiss_failure(session: AsyncSession, job_id: uuid.UUID) -> Job | None:
    job = (
        await session.execute(sa.select(Job).where(Job.id == job_id).with_for_update())
    ).scalar_one_or_none()
    if job is None:
        return None
    if job.status != JobStatus.FAILED:
        raise JobRetryUnavailable("Only failed jobs can be dismissed.")
    if job.resolved_at is None:
        job.resolved_at = datetime.now(UTC)
        job.resolution = "dismissed"
        await events.emit(session, "job", **_job_event(job))
        await session.commit()
    return job


async def requeue_stale(session: AsyncSession, stale_after_seconds: float) -> int:
    """Crash recovery: running jobs whose worker stopped heartbeating go back to queued
    (or failed once attempts are exhausted)."""
    cutoff = datetime.now(UTC) - timedelta(seconds=stale_after_seconds)
    stale_jobs = (
        (
            await session.execute(
                sa.select(Job)
                .where(Job.status == JobStatus.RUNNING, Job.heartbeat_at < cutoff)
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    for job in stale_jobs:
        retry_delay = _automatic_retry_delay(job, "worker_lost")
        if retry_delay is not None and job.attempts < job.max_attempts:
            now = datetime.now(UTC)
            job.status = JobStatus.QUEUED
            job.progress = 0.0
            job.progress_message = (
                f"Retrying after worker loss (attempt {job.attempts + 1} of {job.max_attempts})"
            )
            job.worker_id = None
            job.heartbeat_at = None
            job.queued_at = now
            job.available_at = now + timedelta(seconds=retry_delay)
            job.started_at = None
            job.error = "worker heartbeat lost"
            job.error_code = "worker_lost"
            job.error_remediation = (
                "The worker stopped responding. Studio retried the job automatically."
            )
            job.error_is_transient = True
        else:
            job.status = JobStatus.FAILED
            job.error = "worker heartbeat lost"
            job.error_code = "worker_lost"
            job.error_remediation = "Confirm the worker is healthy, then retry the job manually."
            job.error_is_transient = True
            job.finished_at = datetime.now(UTC)
        await events.emit(session, "job", **_job_event(job))
    await session.commit()
    return len(stale_jobs)
