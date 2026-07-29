import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import (
    get_app_settings,
    get_registry,
    get_session,
    get_storage,
    require_user,
)
from studio.core.config import Settings
from studio.db.models import Job, JobStatus
from studio.engines.registry import EngineRegistry
from studio.jobs import queue
from studio.jobs.retryability import retry_availability
from studio.storage import Storage

router = APIRouter(tags=["jobs"], dependencies=[Depends(require_user)])


async def _job_out(
    job: Job,
    session: AsyncSession,
    storage: Storage,
    registry: EngineRegistry,
    settings: Settings,
) -> schemas.JobOut:
    # Job summaries are polled by every browser. Keep these checks to metadata and
    # object existence; the retry mutation performs full content verification.
    availability = await retry_availability(
        job,
        session,
        storage,
        registry,
        settings,
        verify_content=False,
    )
    return schemas.JobOut.model_validate(job).model_copy(
        update={
            "can_retry": availability.can_retry,
            "retry_unavailable_reason": availability.reason,
        }
    )


@router.get("/jobs", response_model=list[schemas.JobOut])
async def list_jobs(
    project_id: uuid.UUID | None = None,
    status: str | None = None,
    include_resolved: bool = False,
    limit: int = 100,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    stmt = sa.select(Job).order_by(Job.queued_at.desc()).limit(min(limit, 500))
    if project_id is not None:
        stmt = stmt.where(Job.project_id == project_id)
    if status is not None:
        try:
            status_value = JobStatus(status)
            stmt = stmt.where(Job.status == status_value)
            if status_value == JobStatus.FAILED and not include_resolved:
                stmt = stmt.where(Job.resolved_at.is_(None))
        except ValueError:
            raise HTTPException(400, f"unknown status {status!r}") from None
    jobs = list((await session.execute(stmt)).scalars())
    return [await _job_out(job, session, storage, registry, settings) for job in jobs]


@router.get("/jobs/{job_id}", response_model=schemas.JobOut)
async def get_job(
    job_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    job = await session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    return await _job_out(job, session, storage, registry, settings)


@router.post("/jobs/{job_id}/cancel", response_model=schemas.JobOut)
async def cancel_job(
    job_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    job = await queue.cancel(session, job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    return await _job_out(job, session, storage, registry, settings)


@router.post("/jobs/{job_id}/retry", response_model=schemas.JobOut)
async def retry_job(
    job_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    failed_job = await session.get(Job, job_id)
    if failed_job is None:
        raise HTTPException(404, "job not found")
    availability = await retry_availability(failed_job, session, storage, registry, settings)
    if not availability.can_retry:
        raise HTTPException(409, availability.reason or "This job cannot be retried.")
    try:
        job = await queue.retry_failed(session, job_id)
    except queue.JobRetryUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    if job is None:
        raise HTTPException(404, "job not found")
    return await _job_out(job, session, storage, registry, settings)


@router.post("/jobs/{job_id}/dismiss", response_model=schemas.JobOut)
async def dismiss_job(
    job_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    try:
        job = await queue.dismiss_failure(session, job_id)
    except queue.JobRetryUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    if job is None:
        raise HTTPException(404, "job not found")
    return await _job_out(job, session, storage, registry, settings)
