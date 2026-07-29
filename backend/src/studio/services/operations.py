"""Cached operational status, health signals, and actionable alerts."""

from __future__ import annotations

import asyncio
import shutil
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa

from studio.core.config import Settings
from studio.db.models import (
    Asset,
    AuditEvent,
    Job,
    JobStatus,
    Setting,
)
from studio.services import settings as settings_svc
from studio.services import storage_maintenance

_BACKUP_ACTIONS = ("backup_succeeded", "backup_failed")


def _seconds_since(now: datetime, value: datetime | None) -> float | None:
    if value is None:
        return None
    return max(0.0, (now - value).total_seconds())


def _alert(
    *,
    code: str,
    severity: str,
    title: str,
    summary: str,
    detected_at: datetime,
    evidence: dict[str, Any],
    remediation: list[str],
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "title": title,
        "summary": summary,
        "detected_at": detected_at,
        "evidence": evidence,
        "remediation": remediation,
    }


async def _storage_growth(session, backend: str, now: datetime) -> dict[str, int]:
    physical = (
        sa.select(
            Asset.uri.label("uri"),
            sa.func.max(Asset.size_bytes).label("size_bytes"),
            sa.func.min(Asset.created_at).label("first_seen_at"),
        )
        .where(Asset.storage_backend == backend)
        .group_by(Asset.uri)
        .subquery()
    )
    result: dict[str, int] = {}
    for label, cutoff in (
        ("growth_24h_bytes", now - timedelta(hours=24)),
        ("growth_7d_bytes", now - timedelta(days=7)),
    ):
        result[label] = int(
            await session.scalar(
                sa.select(sa.func.coalesce(sa.func.sum(physical.c.size_bytes), 0)).where(
                    physical.c.first_seen_at >= cutoff
                )
            )
            or 0
        )
    return result


async def collect_operational_status(application, settings: Settings) -> dict[str, Any]:
    """Collect one internally consistent operational snapshot for API and metrics."""
    now = datetime.now(UTC)
    stale_before = now - timedelta(seconds=settings.job_stale_seconds)

    async with application.state.session_factory() as session:
        storage = await storage_maintenance.storage_report(
            session,
            application.state.storage,
        )
        storage.update(
            await _storage_growth(
                session,
                application.state.storage.backend,
                now,
            )
        )
        latest_backup = await session.scalar(
            sa.select(AuditEvent)
            .where(AuditEvent.action.in_(_BACKUP_ACTIONS))
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(1)
        )
        latest_success = await session.scalar(
            sa.select(AuditEvent)
            .where(AuditEvent.action == "backup_succeeded")
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(1)
        )
        stale_started = sa.func.coalesce(
            Job.heartbeat_at,
            Job.started_at,
            Job.queued_at,
        )
        stuck_jobs, oldest_stuck_at = (
            await session.execute(
                sa.select(
                    sa.func.count(Job.id),
                    sa.func.min(stale_started),
                ).where(
                    Job.status == JobStatus.RUNNING,
                    stale_started < stale_before,
                )
            )
        ).one()
        default_rows = (
            await session.execute(
                sa.select(Setting.key, Setting.value).where(
                    Setting.key.like("engine_default.%")
                )
            )
        ).all()
        secrets = await settings_svc.resolve_secrets(session, settings)

    quota = settings.storage_quota_bytes
    storage["quota_bytes"] = quota
    storage["quota_utilization"] = (
        storage["physical_referenced_bytes"] / quota if quota else None
    )
    try:
        disk = await asyncio.to_thread(shutil.disk_usage, application.state.storage.tmp)
        storage["filesystem_total_bytes"] = disk.total
        storage["filesystem_free_bytes"] = disk.free
        storage["filesystem_free_ratio"] = disk.free / disk.total if disk.total else None
    except OSError:
        storage["filesystem_total_bytes"] = None
        storage["filesystem_free_bytes"] = None
        storage["filesystem_free_ratio"] = None

    backup_details = dict(latest_backup.details or {}) if latest_backup is not None else {}
    success_at = latest_success.created_at if latest_success is not None else None
    backup = {
        "latest_attempt_status": (
            latest_backup.action.removeprefix("backup_") if latest_backup is not None else "never"
        ),
        "latest_attempt_at": latest_backup.created_at if latest_backup is not None else None,
        "latest_success_at": success_at,
        "latest_success_age_seconds": _seconds_since(now, success_at),
        "destination_name": backup_details.get("destination_name"),
        "encrypted": backup_details.get("encrypted"),
        "archive_bytes": backup_details.get("archive_bytes"),
        "object_count": backup_details.get("object_count"),
        "error": backup_details.get("error") if latest_backup else None,
    }

    defaults = {
        key.removeprefix("engine_default."): value
        for key, value in default_rows
    }

    def inspect_engines() -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for engine in application.state.engines.all():
            try:
                status = engine.status(secrets)
                available = bool(status.available)
                reason = status.reason
                guidance = list(status.guidance)
            except Exception as exc:
                available = False
                reason = f"status check failed: {type(exc).__name__}"
                guidance = []
            rows.append(
                {
                    "id": engine.id,
                    "task": engine.task.value,
                    "status": "ready" if available else "unavailable",
                    "default": defaults.get(engine.task.value) == engine.id,
                    "reason": reason,
                    "guidance": guidance,
                }
            )
        return rows

    engines = await asyncio.to_thread(inspect_engines)
    by_task: dict[str, list[dict[str, Any]]] = {}
    for engine in engines:
        by_task.setdefault(engine["task"], []).append(engine)
    unavailable_tasks: list[str] = []
    unavailable_defaults: list[str] = []
    for task, candidates in by_task.items():
        configured = defaults.get(task)
        if configured:
            selected = next((row for row in candidates if row["id"] == configured), None)
            if selected is None or selected["status"] != "ready":
                unavailable_defaults.append(task)
        elif not any(row["status"] == "ready" for row in candidates):
            unavailable_tasks.append(task)

    alerts: list[dict[str, Any]] = []
    if stuck_jobs:
        alerts.append(
            _alert(
                code="stuck_jobs",
                severity="critical",
                title="Jobs have stale worker heartbeats",
                summary=f"{int(stuck_jobs)} running job(s) have exceeded the heartbeat limit.",
                detected_at=now,
                evidence={
                    "count": int(stuck_jobs),
                    "oldest_age_seconds": _seconds_since(now, oldest_stuck_at),
                    "stale_after_seconds": settings.job_stale_seconds,
                },
                remediation=[
                    "Inspect worker availability and the affected job remediation.",
                    "Let stale-job recovery requeue eligible work before manually retrying.",
                ],
            )
        )
    if unavailable_tasks or unavailable_defaults:
        alerts.append(
            _alert(
                code="unavailable_engines",
                severity="critical" if unavailable_defaults else "warning",
                title="Required engine capabilities are unavailable",
                summary="One or more capabilities have no usable engine or an unavailable default.",
                detected_at=now,
                evidence={
                    "unavailable_capabilities": sorted(unavailable_tasks),
                    "unavailable_defaults": sorted(unavailable_defaults),
                },
                remediation=[
                    "Open engine administration and follow the reported setup guidance.",
                    "Install or configure an alternative, then change the capability default.",
                ],
            )
        )
    quota_utilization = storage["quota_utilization"]
    filesystem_free_ratio = storage["filesystem_free_ratio"]
    low_quota = (
        quota_utilization is not None
        and quota_utilization >= settings.operations_storage_warning_ratio
    )
    low_filesystem = (
        filesystem_free_ratio is not None
        and filesystem_free_ratio <= settings.operations_filesystem_free_warning_ratio
    )
    if low_quota or low_filesystem:
        alerts.append(
            _alert(
                code="low_storage",
                severity="critical",
                title="Storage headroom is low",
                summary="Configured quota or local cache filesystem headroom crossed its threshold.",
                detected_at=now,
                evidence={
                    "quota_utilization": quota_utilization,
                    "quota_warning_ratio": settings.operations_storage_warning_ratio,
                    "filesystem_free_ratio": filesystem_free_ratio,
                    "filesystem_free_warning_ratio": (
                        settings.operations_filesystem_free_warning_ratio
                    ),
                },
                remediation=[
                    "Review growth, derivatives, and orphan estimates before adding capacity.",
                    "Quarantine only verified orphan objects and preserve required originals.",
                ],
            )
        )
    integrity_failures = {
        status: int(storage["integrity"].get(status, 0))
        for status in ("missing", "corrupt")
    }
    if sum(integrity_failures.values()):
        alerts.append(
            _alert(
                code="integrity_failures",
                severity="critical",
                title="Stored assets failed integrity checks",
                summary="One or more referenced assets are missing or corrupt.",
                detected_at=now,
                evidence=integrity_failures,
                remediation=[
                    "Stop dependent renders and inspect the affected asset records.",
                    "Restore the matching content-addressed objects from a verified backup.",
                ],
            )
        )
    if backup["latest_attempt_status"] == "failed":
        alerts.append(
            _alert(
                code="failed_backup",
                severity="critical",
                title="The latest coordinated backup failed",
                summary="The most recent database-and-assets backup attempt did not complete.",
                detected_at=now,
                evidence={
                    "latest_attempt_at": backup["latest_attempt_at"],
                    "destination_name": backup["destination_name"],
                },
                remediation=[
                    "Correct the recorded failure and rerun the coordinated backup.",
                    "Verify the resulting archive before treating the incident as resolved.",
                ],
            )
        )
    maximum_backup_age = settings.operations_backup_max_age_hours * 60 * 60
    if success_at is None:
        alerts.append(
            _alert(
                code="backup_missing",
                severity="warning",
                title="No successful coordinated backup is recorded",
                summary="The audit ledger has no successful database-and-assets backup.",
                detected_at=now,
                evidence={"maximum_age_hours": settings.operations_backup_max_age_hours},
                remediation=[
                    "Create an encrypted coordinated backup and verify the archive.",
                    "Schedule recurring backup creation and off-host retention.",
                ],
            )
        )
    elif (backup["latest_success_age_seconds"] or 0) > maximum_backup_age:
        alerts.append(
            _alert(
                code="backup_stale",
                severity="warning",
                title="The latest successful backup is stale",
                summary="Backup age exceeded the configured recovery threshold.",
                detected_at=now,
                evidence={
                    "latest_success_age_seconds": backup["latest_success_age_seconds"],
                    "maximum_age_hours": settings.operations_backup_max_age_hours,
                },
                remediation=[
                    "Create and verify a fresh coordinated backup.",
                    "Inspect the scheduler or external backup automation for missed runs.",
                ],
            )
        )

    return {
        "generated_at": now,
        "storage": storage,
        "backup": backup,
        "stuck_job_count": int(stuck_jobs),
        "engines": engines,
        "alerts": alerts,
    }


class OperationsStatusCache:
    """Short-lived per-process cache that avoids an object-store scan per scrape."""

    def __init__(self, ttl_seconds: float = 60.0):
        self.ttl_seconds = ttl_seconds
        self._expires_at = 0.0
        self._value: dict[str, Any] | None = None
        self._lock = asyncio.Lock()

    async def get(
        self,
        application,
        settings: Settings,
        *,
        refresh: bool = False,
    ) -> dict[str, Any]:
        if not refresh and self._value is not None and time.monotonic() < self._expires_at:
            return self._value
        async with self._lock:
            if not refresh and self._value is not None and time.monotonic() < self._expires_at:
                return self._value
            self._value = await collect_operational_status(application, settings)
            self._expires_at = time.monotonic() + self.ttl_seconds
            return self._value
