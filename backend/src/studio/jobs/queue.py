"""Postgres-backed job queue (ADR-1): SELECT ... FOR UPDATE SKIP LOCKED.

The jobs table is the source of truth; every transition emits a NOTIFY event.
"""

import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.db.models import Job, JobStatus, JobType, Lane


class JobCanceled(Exception):
    """Raised inside a handler when the job was canceled externally."""


class JobRetryUnavailable(ValueError):
    """Raised when a terminal job cannot be manually retried."""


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
    }


def _target_key(job: Job) -> tuple[str, str] | None:
    if job.media_file_id is not None:
        return ("media", str(job.media_file_id))
    if job.project_id is not None:
        return ("project", str(job.project_id))
    payload = job.payload or {}
    for key in ("render_id", "voice_profile_id", "global_speaker_id", "project_id", "media_file_id"):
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
) -> Job:
    job = Job(
        type=type,
        lane=lane,
        priority=priority,
        payload=payload or {},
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
    stmt = (
        sa.select(Job)
        .where(Job.status == JobStatus.QUEUED, Job.lane == lane)
        .order_by(Job.priority.desc(), Job.queued_at.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = (await session.execute(stmt)).scalar_one_or_none()
    if job is None:
        return None
    now = datetime.now(UTC)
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
    job.progress_message = message[:400]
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
        job.error = error[:2000]
        job.error_code = error_code[:64]
        job.error_remediation = remediation[:2000] if remediation else None
        job.error_is_transient = transient
        if transient and job.attempts < job.max_attempts and _can_automatically_retry(job):
            job.status = JobStatus.QUEUED
            job.progress = 0.0
            job.progress_message = (
                f"Retrying after {error_code.replace('_', ' ')} "
                f"(attempt {job.attempts + 1} of {job.max_attempts})"
            )[:400]
            job.worker_id = None
            job.heartbeat_at = None
            job.queued_at = datetime.now(UTC)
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
        await session.execute(
            sa.select(Job).where(Job.id == job_id).with_for_update()
        )
    ).scalar_one_or_none()
    if job is None:
        return None
    unavailable_reason = _static_retry_unavailable_reason(job)
    if unavailable_reason:
        raise JobRetryUnavailable(unavailable_reason)

    now = datetime.now(UTC)
    retry = Job(
        type=job.type,
        lane=job.lane,
        priority=job.priority,
        payload=dict(job.payload or {}),
        project_id=job.project_id,
        media_file_id=job.media_file_id,
        max_attempts=max(2, job.max_attempts),
        progress_message="Queued as a manual retry",
        retry_of_job_id=job.id,
        queued_at=now,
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
        if job.attempts < job.max_attempts:
            job.status = JobStatus.QUEUED
            job.progress = 0.0
            job.progress_message = (
                f"Retrying after worker loss (attempt {job.attempts + 1} of {job.max_attempts})"
            )
            job.worker_id = None
            job.heartbeat_at = None
            job.queued_at = datetime.now(UTC)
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
            job.error_remediation = (
                "Confirm the worker is healthy, then retry the job manually."
            )
            job.error_is_transient = True
            job.finished_at = datetime.now(UTC)
        await events.emit(session, "job", **_job_event(job))
    await session.commit()
    return len(stale_jobs)
