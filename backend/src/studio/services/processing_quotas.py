"""Atomic workspace/project limits for root processing submissions."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings
from studio.db.models import Job, JobStatus, Project


@dataclass(frozen=True)
class ProcessingQuotaStatus:
    max_active_submissions: int
    max_daily_submissions: int
    active_submissions: int
    daily_submissions: int
    daily_reset_at: datetime


class ProcessingQuotaExceeded(RuntimeError):
    def __init__(
        self,
        *,
        dimension: str,
        limit: int,
        current: int,
        retry_after_seconds: int,
        project_id: uuid.UUID | None,
    ) -> None:
        self.dimension = dimension
        self.limit = limit
        self.current = current
        self.retry_after_seconds = max(1, retry_after_seconds)
        self.project_id = project_id
        super().__init__(
            f"processing {dimension} quota exceeded: {current} submissions against "
            f"a limit of {limit}"
        )


def quota_overrides(project: Project | None) -> tuple[int | None, int | None]:
    raw = (
        (project.settings or {}).get("processing_quota", {})
        if project is not None
        else {}
    )
    if not isinstance(raw, dict):
        raw = {}
    active = raw.get("max_active_submissions")
    daily = raw.get("max_daily_submissions")
    if (
        isinstance(active, bool)
        or not isinstance(active, int)
        or not 1 <= active <= 100_000
    ):
        active = None
    if (
        isinstance(daily, bool)
        or not isinstance(daily, int)
        or not 1 <= daily <= 1_000_000
    ):
        daily = None
    return active, daily


def quota_limits(project: Project | None, settings: Settings) -> tuple[int, int]:
    active, daily = quota_overrides(project)
    if active is None:
        active = settings.processing_max_active_submissions
    if daily is None:
        daily = settings.processing_max_daily_submissions
    return active, daily


def _advisory_key(project_id: uuid.UUID | None) -> int:
    if project_id is None:
        return 3_992_714_851
    return int.from_bytes(project_id.bytes[:8], "big", signed=True)


def _root_submission_clause():
    return Job.payload["_submission"]["root"].astext == "true"


async def status(
    session: AsyncSession,
    *,
    project_id: uuid.UUID | None,
    settings: Settings,
    now: datetime | None = None,
    lock: bool = False,
) -> ProcessingQuotaStatus:
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    if lock:
        await session.execute(
            sa.text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": _advisory_key(project_id)},
        )
    project = await session.get(Project, project_id) if project_id is not None else None
    active_limit, daily_limit = quota_limits(project, settings)
    day_start = datetime(current.year, current.month, current.day, tzinfo=UTC)
    next_day = day_start + timedelta(days=1)
    project_clause = (
        Job.project_id == project_id
        if project_id is not None
        else Job.project_id.is_(None)
    )
    active, daily = (
        await session.execute(
            sa.select(
                sa.func.count(Job.id).filter(
                    project_clause,
                    Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                    _root_submission_clause(),
                ),
                sa.func.count(Job.id).filter(
                    project_clause,
                    Job.queued_at >= day_start,
                    Job.queued_at < next_day,
                    _root_submission_clause(),
                ),
            )
        )
    ).one()
    return ProcessingQuotaStatus(
        max_active_submissions=active_limit,
        max_daily_submissions=daily_limit,
        active_submissions=int(active or 0),
        daily_submissions=int(daily or 0),
        daily_reset_at=next_day,
    )


async def require_submission_allowed(
    session: AsyncSession,
    *,
    project_id: uuid.UUID | None,
    settings: Settings,
    now: datetime | None = None,
) -> ProcessingQuotaStatus:
    current = now or datetime.now(UTC)
    result = await status(
        session,
        project_id=project_id,
        settings=settings,
        now=current,
        lock=True,
    )
    if result.active_submissions >= result.max_active_submissions:
        raise ProcessingQuotaExceeded(
            dimension="active submissions",
            limit=result.max_active_submissions,
            current=result.active_submissions,
            retry_after_seconds=30,
            project_id=project_id,
        )
    if result.daily_submissions >= result.max_daily_submissions:
        retry_after = math.ceil(
            result.daily_reset_at.timestamp() - current.timestamp()
        )
        raise ProcessingQuotaExceeded(
            dimension="daily submissions",
            limit=result.max_daily_submissions,
            current=result.daily_submissions,
            retry_after_seconds=retry_after,
            project_id=project_id,
        )
    return result
