"""Asset creation with provenance + params-hash caching (ADR-2)."""

import asyncio
import hashlib
import json
import uuid
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import Asset, AssetKind, Job
from studio.engines.base import BaseEngine
from studio.storage import Storage


def params_hash(engine_id: str | None, engine_version: str | None, params: dict | None) -> str:
    canonical = json.dumps(
        {"engine": engine_id, "version": engine_version, "params": params or {}},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


async def add_asset(
    session: AsyncSession,
    storage: Storage,
    *,
    project_id: uuid.UUID | None,
    media_file_id: uuid.UUID | None,
    kind: AssetKind,
    src: Path,
    ext: str,
    job: Job | None = None,
    engine: BaseEngine | None = None,
    params: dict | None = None,
    parents: list[Asset] | None = None,
    meta: dict | None = None,
    known_sha256: str | None = None,
) -> Asset:
    uri, sha, size = await asyncio.to_thread(
        storage.put_file, src, ext, known_sha256=known_sha256
    )
    asset = Asset(
        project_id=project_id,
        media_file_id=media_file_id,
        kind=kind,
        uri=uri,
        sha256=sha,
        size_bytes=size,
        params_hash=params_hash(engine.id if engine else None, engine.version if engine else None, params),
        engine_id=engine.id if engine else None,
        engine_version=engine.version if engine else None,
        producer_job_id=job.id if job else None,
        meta=meta or {},
    )
    if parents:
        asset.parents = list(parents)
    session.add(asset)
    await session.flush()
    return asset


async def latest_of_kind(
    session: AsyncSession, media_file_id: uuid.UUID, kind: AssetKind
) -> Asset | None:
    stmt = (
        sa.select(Asset)
        .where(Asset.media_file_id == media_file_id, Asset.kind == kind)
        .order_by(Asset.created_at.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def find_cached(
    session: AsyncSession, media_file_id: uuid.UUID, kind: AssetKind, phash: str
) -> Asset | None:
    stmt = (
        sa.select(Asset)
        .where(
            Asset.media_file_id == media_file_id,
            Asset.kind == kind,
            Asset.params_hash == phash,
        )
        .order_by(Asset.created_at.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()
