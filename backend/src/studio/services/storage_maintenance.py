"""Storage accounting, integrity verification, and recoverable orphan cleanup."""

import asyncio
import contextlib
import re
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings
from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    IntegrityStatus,
    QuarantineStatus,
    ResumableUploadSession,
    StorageQuarantine,
)
from studio.services import lifecycle as lifecycle_svc
from studio.storage import Storage

_DIGEST_RE = re.compile(r"(?:^|/)([0-9a-f]{64})(?:\.[A-Za-z0-9]{1,10})?$")


def _digest_from_uri(uri: str) -> str:
    match = _DIGEST_RE.search(uri)
    if not match:
        raise ValueError(f"storage URI has no content digest: {uri!r}")
    return match.group(1)


async def _known_uris(session: AsyncSession, backend: str) -> set[str]:
    return set(
        (
            await session.execute(sa.select(Asset.uri).where(Asset.storage_backend == backend))
        ).scalars()
    )


async def _lifecycle_assets(
    session: AsyncSession, backend: str
) -> tuple[list[lifecycle_svc.LifecycleAsset], set[str]]:
    """Load assets for lifecycle evaluation plus the set of URIs that must be kept
    because a non-regenerable (original/retained) asset references those exact bytes."""
    rows = (
        await session.execute(
            sa.select(Asset.uri, Asset.kind, Asset.created_at).where(
                Asset.storage_backend == backend
            )
        )
    ).all()
    assets = [
        lifecycle_svc.LifecycleAsset(uri=uri, kind=kind, created_at=created_at)
        for uri, kind, created_at in rows
    ]
    retained_uris = {
        asset.uri
        for asset in assets
        if lifecycle_svc.tier_for_kind(asset.kind)
        not in (lifecycle_svc.PROXY, lifecycle_svc.CACHE)
    }
    return assets, retained_uris


async def lifecycle_report(
    session: AsyncSession,
    settings: Settings,
    *,
    backend: str,
    now: datetime | None = None,
) -> dict:
    """Dry-run lifecycle evaluation: regenerable proxy/cache assets past their configured
    retention that are safe to reclaim. Never mutates anything."""
    policy = lifecycle_svc.LifecyclePolicy.from_settings(settings)
    assets, retained_uris = await _lifecycle_assets(session, backend)
    candidates = lifecycle_svc.lifecycle_candidates(
        assets, policy, referenced_uris=retained_uris, now=now
    )
    per_tier: dict[str, int] = {}
    for candidate in candidates:
        per_tier[candidate.tier] = per_tier.get(candidate.tier, 0) + 1
    return {
        "enabled": policy.enabled,
        "proxy_retention_days": policy.proxy_retention_days,
        "cache_retention_days": policy.cache_retention_days,
        "candidate_count": len(candidates),
        "candidates_by_tier": per_tier,
        "candidates": [
            {
                "uri": candidate.uri,
                "tier": candidate.tier,
                "age_days": candidate.age_days,
                "retention_days": candidate.retention_days,
            }
            for candidate in candidates
        ],
    }


async def reclaim_lifecycle(
    session: AsyncSession,
    storage: Storage,
    settings: Settings,
    *,
    actor: str,
    now: datetime | None = None,
) -> dict:
    """Delete Asset rows for past-retention proxy/cache derivatives; the object bytes are
    reclaimed by the existing reference-aware orphan cleanup. Reference-safe: an object
    still referenced by a kept asset row (e.g. a shared content-addressed original) is
    never removed. Audited and idempotent."""
    report = await lifecycle_report(session, settings, backend=storage.backend, now=now)
    reclaimed = 0
    for candidate in report["candidates"]:
        deleted = await session.execute(
            sa.delete(Asset).where(
                Asset.uri == candidate["uri"],
                Asset.storage_backend == storage.backend,
                Asset.kind.in_([AssetKind(kind) for kind in _LIFECYCLE_RECLAIMABLE_KINDS]),
            )
        )
        reclaimed += int(getattr(deleted, "rowcount", 0) or 0)
    if reclaimed:
        session.add(
            AuditEvent(
                actor=actor,
                action="storage_lifecycle_reclaimed",
                entity_type="storage",
                entity_id=storage.backend,
                details={
                    "reclaimed_asset_rows": reclaimed,
                    "candidates_by_tier": report["candidates_by_tier"],
                },
            )
        )
    return {"reclaimed_asset_rows": reclaimed, "candidates_by_tier": report["candidates_by_tier"]}


_LIFECYCLE_RECLAIMABLE_KINDS = sorted(
    kind.value
    for kind in AssetKind
    if lifecycle_svc.tier_for_kind(kind) in (lifecycle_svc.PROXY, lifecycle_svc.CACHE)
)


async def orphaned_objects(
    session: AsyncSession,
    storage: Storage,
) -> list[dict]:
    """Return live storage objects with no Asset row. This never mutates storage."""
    known = await _known_uris(session, storage.backend)
    actual = await asyncio.to_thread(storage.iter_uris)
    candidates = sorted(set(actual) - known)
    rows: list[dict] = []
    for uri in candidates:
        try:
            size_bytes = await asyncio.to_thread(storage.size, uri)
        except (OSError, RuntimeError, ValueError):
            size_bytes = None
        rows.append(
            {
                "uri": uri,
                "sha256": _digest_from_uri(uri),
                "size_bytes": size_bytes,
            }
        )
    return rows


async def storage_report(
    session: AsyncSession,
    storage: Storage,
    *,
    project_id: uuid.UUID | None = None,
) -> dict:
    filters = [Asset.storage_backend == storage.backend]
    if project_id is not None:
        filters.append(Asset.project_id == project_id)
    assets = list((await session.execute(sa.select(Asset).where(*filters))).scalars())
    physical = {asset.uri: asset.size_bytes for asset in assets}
    sources = [asset for asset in assets if asset.kind == AssetKind.SOURCE]
    derivatives = [asset for asset in assets if asset.kind != AssetKind.SOURCE]
    orphans = await orphaned_objects(session, storage)
    quarantined = (
        await session.scalar(
            sa.select(sa.func.count())
            .select_from(StorageQuarantine)
            .where(
                StorageQuarantine.storage_backend == storage.backend,
                StorageQuarantine.status == QuarantineStatus.QUARANTINED,
            )
        )
        or 0
    )
    return {
        "backend": storage.backend,
        "project_id": str(project_id) if project_id else None,
        "logical_asset_count": len(assets),
        "logical_bytes": sum(asset.size_bytes for asset in assets),
        "physical_referenced_object_count": len(physical),
        "physical_referenced_bytes": sum(physical.values()),
        "source_asset_count": len(sources),
        "source_bytes": sum(asset.size_bytes for asset in sources),
        "derivative_asset_count": len(derivatives),
        "derivative_bytes": sum(asset.size_bytes for asset in derivatives),
        "orphan_object_count": len(orphans),
        "orphan_bytes": sum(item["size_bytes"] or 0 for item in orphans),
        "quarantined_object_count": quarantined,
        "integrity": {
            status.value: sum(asset.integrity_status == status for asset in assets)
            for status in IntegrityStatus
        },
    }


async def quota_usage(
    session: AsyncSession,
    *,
    project_id: uuid.UUID | None = None,
) -> int:
    filters = []
    if project_id is not None:
        filters.append(Asset.project_id == project_id)
    grouped = (
        sa.select(Asset.uri, sa.func.max(Asset.size_bytes).label("size_bytes"))
        .where(*filters)
        .group_by(Asset.uri)
        .subquery()
    )
    return int(
        await session.scalar(sa.select(sa.func.coalesce(sa.func.sum(grouped.c.size_bytes), 0))) or 0
    )


async def ensure_quota(
    session: AsyncSession,
    *,
    incoming_bytes: int,
    global_quota_bytes: int | None,
    project_id: uuid.UUID | None,
    project_quota_bytes: int | None,
    exclude_upload_id: uuid.UUID | None = None,
) -> None:
    checks = (
        ("workspace", None, global_quota_bytes),
        ("project", project_id, project_quota_bytes),
    )
    for label, scope_project_id, quota in checks:
        if quota is None:
            continue
        # Serialize quota reservations at the workspace/project boundary. Without
        # this transaction-scoped lock, concurrent upload-session creation can
        # independently observe free capacity and overbook it.
        lock_scope = (
            "studio:storage-quota:workspace"
            if scope_project_id is None
            else f"studio:storage-quota:project:{scope_project_id}"
        )
        await session.execute(
            sa.text(
                "SELECT pg_advisory_xact_lock("
                "hashtextextended(CAST(:scope AS text), 0))"
            ),
            {"scope": lock_scope},
        )
        used = await quota_usage(session, project_id=scope_project_id)
        reserved_filters = [ResumableUploadSession.expires_at > datetime.now(UTC)]
        if scope_project_id is not None:
            reserved_filters.append(
                ResumableUploadSession.project_id == scope_project_id
            )
        if exclude_upload_id is not None:
            reserved_filters.append(ResumableUploadSession.id != exclude_upload_id)
        reserved = int(
            await session.scalar(
                sa.select(
                    sa.func.coalesce(sa.func.sum(ResumableUploadSession.size_bytes), 0)
                ).where(*reserved_filters)
            )
            or 0
        )
        if used + reserved + incoming_bytes > quota:
            raise ValueError(
                f"{label} storage quota exceeded: "
                f"{used + reserved + incoming_bytes} bytes requested/reserved, "
                f"{quota} bytes allowed"
            )


async def verify_assets(
    session: AsyncSession,
    storage: Storage,
    *,
    limit: int = 500,
    actor: str = "system:storage-integrity",
) -> dict:
    assets = list(
        (
            await session.execute(
                sa.select(Asset)
                .where(Asset.storage_backend == storage.backend)
                .order_by(
                    Asset.last_verified_at.asc().nullsfirst(),
                    Asset.created_at.asc(),
                )
                .limit(limit)
            )
        ).scalars()
    )
    now = datetime.now(UTC)
    counts = {status.value: 0 for status in IntegrityStatus}
    for asset in assets:
        exists = await asyncio.to_thread(storage.exists, asset.uri)
        if not exists:
            status = IntegrityStatus.MISSING
        elif await asyncio.to_thread(storage.verify, asset.uri, asset.sha256):
            status = IntegrityStatus.VERIFIED
        else:
            status = IntegrityStatus.CORRUPT
        asset.integrity_status = status
        asset.last_verified_at = now
        counts[status.value] += 1
    session.add(
        AuditEvent(
            actor=actor,
            action="storage_integrity_verified",
            entity_type="storage_backend",
            entity_id=storage.backend,
            details={"checked": len(assets), "results": counts},
        )
    )
    await session.commit()
    return {"backend": storage.backend, "checked": len(assets), "results": counts}


async def quarantine_orphans(
    session: AsyncSession,
    storage: Storage,
    *,
    uris: list[str],
    reason: str,
    actor: str,
) -> list[StorageQuarantine]:
    unique_uris = list(dict.fromkeys(uris))
    current_orphans = {item["uri"]: item for item in await orphaned_objects(session, storage)}
    invalid = [uri for uri in unique_uris if uri not in current_orphans]
    if invalid:
        raise ValueError(
            "objects are referenced, missing, or outside this backend: " + ", ".join(invalid[:5])
        )

    moved: list[StorageQuarantine] = []
    try:
        for uri in unique_uris:
            record_id = uuid.uuid4()
            quarantined_uri = await asyncio.to_thread(storage.quarantine, uri, record_id.hex)
            item = current_orphans[uri]
            record = StorageQuarantine(
                id=record_id,
                original_uri=uri,
                quarantined_uri=quarantined_uri,
                storage_backend=storage.backend,
                sha256=item["sha256"],
                size_bytes=item["size_bytes"],
                reason=reason,
                actor=actor,
                status=QuarantineStatus.QUARANTINED,
            )
            session.add(record)
            moved.append(record)
        session.add(
            AuditEvent(
                actor=actor,
                action="storage_orphans_quarantined",
                entity_type="storage_backend",
                entity_id=storage.backend,
                details={
                    "count": len(moved),
                    "reason": reason,
                    "object_ids": [str(record.id) for record in moved],
                },
            )
        )
        await session.commit()
    except Exception:
        await session.rollback()
        for record in reversed(moved):
            with contextlib.suppress(Exception):
                await asyncio.to_thread(
                    storage.restore,
                    record.quarantined_uri,
                    record.original_uri,
                )
        raise
    return moved


async def restore_quarantined(
    session: AsyncSession,
    storage: Storage,
    *,
    record_id: uuid.UUID,
    actor: str,
) -> StorageQuarantine:
    record = await session.get(StorageQuarantine, record_id, with_for_update=True)
    if record is None or record.storage_backend != storage.backend:
        raise LookupError("quarantine record not found")
    if record.status != QuarantineStatus.QUARANTINED:
        raise ValueError(f"object is already {record.status.value}")
    await asyncio.to_thread(
        storage.restore,
        record.quarantined_uri,
        record.original_uri,
    )
    record.status = QuarantineStatus.RESTORED
    record.restored_at = datetime.now(UTC)
    session.add(
        AuditEvent(
            actor=actor,
            action="storage_quarantine_restored",
            entity_type="storage_quarantine",
            entity_id=str(record.id),
            details={"original_uri": record.original_uri},
        )
    )
    await session.commit()
    return record


async def delete_quarantined(
    session: AsyncSession,
    storage: Storage,
    *,
    record_id: uuid.UUID,
    actor: str,
    reason: str,
) -> StorageQuarantine:
    record = await session.get(StorageQuarantine, record_id, with_for_update=True)
    if record is None or record.storage_backend != storage.backend:
        raise LookupError("quarantine record not found")
    if record.status != QuarantineStatus.QUARANTINED:
        raise ValueError(f"object is already {record.status.value}")
    referenced = await session.scalar(
        sa.select(sa.func.count()).select_from(Asset).where(Asset.uri == record.original_uri)
    )
    if referenced:
        raise ValueError("object is now referenced and cannot be deleted")
    await asyncio.to_thread(storage.delete_quarantined, record.quarantined_uri)
    record.status = QuarantineStatus.DELETED
    record.deleted_at = datetime.now(UTC)
    session.add(
        AuditEvent(
            actor=actor,
            action="storage_quarantine_deleted",
            entity_type="storage_quarantine",
            entity_id=str(record.id),
            details={"original_uri": record.original_uri, "reason": reason},
        )
    )
    await session.commit()
    return record
