"""Asset creation with provenance + params-hash caching (ADR-2)."""

import asyncio
import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.db.models import (
    Asset,
    AssetKind,
    IntegrityStatus,
    Job,
    MediaFile,
    MediaRendition,
    PrivacyMode,
    RenditionRole,
)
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
    uri, sha, size = await asyncio.to_thread(storage.put_file, src, ext, known_sha256=known_sha256)
    return await register_asset(
        session,
        storage,
        project_id=project_id,
        media_file_id=media_file_id,
        kind=kind,
        uri=uri,
        sha256=sha,
        size_bytes=size,
        ext=ext,
        job=job,
        engine=engine,
        params=params,
        parents=parents,
        meta=meta,
    )


async def register_asset(
    session: AsyncSession,
    storage: Storage,
    *,
    project_id: uuid.UUID | None,
    media_file_id: uuid.UUID | None,
    kind: AssetKind,
    uri: str,
    sha256: str,
    size_bytes: int,
    ext: str,
    job: Job | None = None,
    engine: BaseEngine | None = None,
    params: dict | None = None,
    parents: list[Asset] | None = None,
    meta: dict | None = None,
) -> Asset:
    """Register an object already durably stored and verified by its backend."""
    asset_meta = dict(meta or {})
    if job is not None:
        current_job = await session.get(Job, job.id)
        route_ids = list(
            (current_job.route_decision_ids if current_job is not None else None)
            or job.route_decision_ids
            or []
        )
        if route_ids:
            routing = dict(asset_meta.get("routing") or {})
            routing["route_decision_ids"] = [str(value) for value in route_ids]
            asset_meta["routing"] = routing
    asset = Asset(
        project_id=project_id,
        media_file_id=media_file_id,
        kind=kind,
        uri=uri,
        storage_backend=uri.split("://", 1)[0] if "://" in uri else "local",
        encrypted=bool(getattr(storage, "encrypted", False)),
        encryption_key_id=getattr(storage, "encryption_key_id", None),
        integrity_status=IntegrityStatus.VERIFIED,
        last_verified_at=datetime.now(UTC),
        sha256=sha256,
        size_bytes=size_bytes,
        params_hash=params_hash(
            engine.id if engine else None, engine.version if engine else None, params
        ),
        engine_id=engine.id if engine else None,
        engine_version=engine.version if engine else None,
        producer_job_id=job.id if job else None,
        meta=asset_meta,
    )
    if parents:
        asset.parents = list(parents)
    session.add(asset)
    await session.flush()
    if media_file_id is not None:
        media = await session.get(MediaFile, media_file_id)
        role = {
            AssetKind.SOURCE: RenditionRole.ORIGINAL,
            AssetKind.MASTER_WAV: RenditionRole.PROXY,
            AssetKind.PROXY_WAV: RenditionRole.PROXY,
            AssetKind.RESTORED_AUDIO: RenditionRole.OUTPUT,
            AssetKind.NORMALIZED_AUDIO: RenditionRole.OUTPUT,
            AssetKind.PEAKS: RenditionRole.WAVEFORM,
            AssetKind.TRANSCRIPT: RenditionRole.CAPTION,
            AssetKind.TRANSCRIPT_SAFETY_ANALYSIS: RenditionRole.ANALYSIS,
            AssetKind.REDACTED_TRANSCRIPT: RenditionRole.OUTPUT,
            AssetKind.TRANSLATED_TRANSCRIPT: RenditionRole.CAPTION,
            AssetKind.DUBBED_AUDIO: RenditionRole.OUTPUT,
            AssetKind.DUBBED_MEDIA: RenditionRole.OUTPUT,
            AssetKind.VOICE_LAB_SOURCE: RenditionRole.PROXY,
            AssetKind.VOICE_LAB_OUTPUT: RenditionRole.OUTPUT,
            AssetKind.CAPTION_SOURCE: RenditionRole.CAPTION,
            AssetKind.METADATA_SIDECAR: RenditionRole.ANALYSIS,
            AssetKind.PHOTO_PREVIEW: RenditionRole.PROXY,
            AssetKind.THUMBNAIL: RenditionRole.THUMBNAIL,
            AssetKind.IDENTITY_CROP: RenditionRole.CROP,
            AssetKind.PHOTO_ANALYSIS: RenditionRole.ANALYSIS,
            AssetKind.PHOTO_REDACTION: RenditionRole.OUTPUT,
            AssetKind.VIDEO_PROXY: RenditionRole.PROXY,
            AssetKind.HLS_PLAYLIST: RenditionRole.PROXY,
            AssetKind.HLS_SEGMENT: RenditionRole.PROXY,
            AssetKind.POSTER_FRAME: RenditionRole.THUMBNAIL,
            AssetKind.FILMSTRIP: RenditionRole.KEYFRAME,
            AssetKind.VIDEO_THUMBNAIL: RenditionRole.THUMBNAIL,
            AssetKind.KEYFRAME_INDEX: RenditionRole.ANALYSIS,
            AssetKind.SCENE_INDEX: RenditionRole.ANALYSIS,
            AssetKind.VIDEO_ANALYSIS: RenditionRole.ANALYSIS,
            AssetKind.VIDEO_REDACTION: RenditionRole.OUTPUT,
            AssetKind.APPEARANCE_REEL: RenditionRole.OUTPUT,
            AssetKind.FACE_REPLACEMENT_OUTPUT: RenditionRole.OUTPUT,
            AssetKind.FACE_REPLACEMENT_PREVIEW: RenditionRole.PROXY,
            AssetKind.REVIEW_PROXY: RenditionRole.PROXY,
            AssetKind.CLONE_MIX: RenditionRole.OUTPUT,
            AssetKind.EXPORT_BUNDLE: RenditionRole.OUTPUT,
        }.get(kind, RenditionRole.ANALYSIS)
        mime_type = asset_meta.get("content_type") or {
            "wav": "audio/wav",
            "json": "application/json",
            "zip": "application/zip",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "png": "image/png",
            "mp4": "video/mp4",
        }.get(ext.lower().lstrip("."))
        session.add(
            MediaRendition(
                media_file_id=media_file_id,
                asset_id=asset.id,
                role=role,
                mime_type=mime_type,
                width=asset_meta.get("width"),
                height=asset_meta.get("height"),
                duration_ms=media.duration_ms if media is not None else None,
                metadata_policy=(media.privacy_mode if media is not None else PrivacyMode.PRESERVE),
            )
        )
        await session.flush()
    await events.emit(
        session,
        "asset",
        asset_id=str(asset.id),
        asset_kind=asset.kind.value,
        project_id=str(project_id) if project_id else None,
        media_file_id=str(media_file_id) if media_file_id else None,
        sha256=asset.sha256,
    )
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
