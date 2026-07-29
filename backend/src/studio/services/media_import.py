"""Shared bulk-import and sidecar attachment operations."""

import hashlib
import json
import mimetypes
import uuid
from datetime import UTC, datetime
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings
from studio.db.models import (
    AssetKind,
    AuditEvent,
    ImportConflictResolution,
    ImportConflictStatus,
    ImportConflictType,
    JobType,
    Lane,
    MediaFile,
    MediaImportConflict,
    MediaStream,
    MediaStreamType,
    PrivacyMode,
    Project,
)
from studio.jobs import queue
from studio.services import assets as assets_svc
from studio.services import content_safety, media_catalog, storage_maintenance
from studio.storage import Storage

MEDIA_EXTENSIONS = {
    ".aac",
    ".aiff",
    ".avif",
    ".avi",
    ".bmp",
    ".flac",
    ".gif",
    ".heic",
    ".heif",
    ".jpeg",
    ".jpg",
    ".m4a",
    ".mkv",
    ".mov",
    ".mp3",
    ".mp4",
    ".ogg",
    ".png",
    ".tif",
    ".tiff",
    ".wav",
    ".webm",
    ".webp",
}
SIDECAR_EXTENSIONS = {".json", ".xmp", ".srt", ".vtt"}


def sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def discover_files(root: Path, *, recursive: bool = True) -> list[Path]:
    iterator = root.rglob("*") if recursive else root.glob("*")
    return sorted(
        path for path in iterator if path.is_file() and path.suffix.casefold() in MEDIA_EXTENSIONS
    )


def discover_sidecars(media_path: Path) -> list[Path]:
    return sorted(
        path
        for path in media_path.parent.glob(f"{media_path.stem}.*")
        if path != media_path and path.suffix.casefold() in SIDECAR_EXTENSIONS
    )


def source_path_digest(path: Path) -> str:
    normalized = str(path.resolve()).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _sidecar_evidence(path: Path, *, include_sidecars: bool) -> list[dict]:
    if not include_sidecars:
        return []
    return [
        {
            "filename": sidecar.name[:400],
            "sha256": sha256_path(sidecar),
            "size_bytes": sidecar.stat().st_size,
        }
        for sidecar in discover_sidecars(path)
    ]


async def _detect_import_conflict(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    path: Path,
    incoming_sha256: str,
    actor: str,
    privacy_mode: PrivacyMode,
    keep_video: bool,
    include_sidecars: bool,
) -> MediaImportConflict | None:
    existing = await session.scalar(
        sa.select(MediaFile)
        .where(
            MediaFile.project_id == project_id,
            MediaFile.sha256 == incoming_sha256,
        )
        .order_by(MediaFile.created_at.desc(), MediaFile.id.desc())
        .limit(1)
    )
    conflict_type = ImportConflictType.EXACT_DUPLICATE
    if existing is None:
        existing = await session.scalar(
            sa.select(MediaFile)
            .where(
                MediaFile.project_id == project_id,
                sa.func.lower(MediaFile.original_filename) == path.name.casefold(),
            )
            .order_by(MediaFile.created_at.desc(), MediaFile.id.desc())
            .limit(1)
        )
        conflict_type = ImportConflictType.FILENAME_COLLISION
    if existing is None:
        return None

    path_digest = source_path_digest(path)
    pending = await session.scalar(
        sa.select(MediaImportConflict)
        .where(
            MediaImportConflict.project_id == project_id,
            MediaImportConflict.source_path_digest == path_digest,
            MediaImportConflict.incoming_sha256 == incoming_sha256,
            MediaImportConflict.status == ImportConflictStatus.PENDING,
        )
        .order_by(MediaImportConflict.created_at.desc())
        .limit(1)
    )
    if pending is not None:
        return pending

    conflict = MediaImportConflict(
        project_id=project_id,
        existing_media_id=existing.id,
        type=conflict_type,
        status=ImportConflictStatus.PENDING,
        source_path=str(path.resolve()),
        source_name=path.name[:400],
        source_path_digest=path_digest,
        incoming_sha256=incoming_sha256,
        incoming_size_bytes=path.stat().st_size,
        sidecars=_sidecar_evidence(path, include_sidecars=include_sidecars),
        import_options={
            "privacy_mode": privacy_mode.value,
            "keep_video": keep_video,
            "include_sidecars": include_sidecars,
        },
        detected_by=actor,
    )
    session.add(conflict)
    await session.flush()
    session.add(
        AuditEvent(
            actor=actor,
            action="media_import_conflict_detected",
            entity_type="media_import_conflict",
            entity_id=str(conflict.id),
            details={
                "project_id": str(project_id),
                "type": conflict.type.value,
                "existing_media_id": str(existing.id),
                "sidecar_count": len(conflict.sidecars),
            },
        )
    )
    return conflict


async def attach_sidecar(
    session: AsyncSession,
    storage: Storage,
    *,
    media: MediaFile,
    path: Path,
    actor: str,
    original_filename: str | None = None,
) -> dict:
    suffix = path.suffix.casefold()
    if suffix not in SIDECAR_EXTENSIONS:
        raise ValueError(f"unsupported sidecar format: {suffix}")
    display_name = Path(original_filename or path.name).name[:400]
    source = await assets_svc.latest_of_kind(session, media.id, AssetKind.SOURCE)
    kind = AssetKind.CAPTION_SOURCE if suffix in {".srt", ".vtt"} else AssetKind.METADATA_SIDECAR
    asset = await assets_svc.add_asset(
        session,
        storage,
        project_id=media.project_id,
        media_file_id=media.id,
        kind=kind,
        src=path,
        ext=suffix.lstrip("."),
        parents=[source] if source else None,
        meta={
            "content_type": mimetypes.guess_type(display_name)[0] or "application/octet-stream",
            "original_filename": display_name,
            "sidecar": True,
        },
    )
    metadata: dict = {}
    if suffix == ".json":
        raw = json.loads(path.read_text("utf-8"))
        sanitized = media_catalog.sanitize_metadata(raw, media.privacy_mode)
        metadata = sanitized if isinstance(sanitized, dict) else {"value": sanitized}
    elif suffix == ".xmp":
        metadata = {
            "xmp_sidecar_asset_id": str(asset.id),
            "xmp_filename": display_name,
        }
    if metadata:
        current = dict(media.source_metadata or {})
        sidecars = dict(current.get("sidecars") or {})
        sidecars[display_name] = metadata
        current["sidecars"] = sidecars
        media.source_metadata = current

    if kind in {AssetKind.CAPTION_SOURCE, AssetKind.METADATA_SIDECAR}:
        next_index = (
            await session.scalar(
                sa.select(sa.func.coalesce(sa.func.max(MediaStream.stream_index), 9999)).where(
                    MediaStream.media_file_id == media.id
                )
            )
            or 9999
        ) + 1
        language = None
        if kind == AssetKind.CAPTION_SOURCE:
            stem_parts = Path(display_name).stem.split(".")
            language = (
                stem_parts[-1] if len(stem_parts) > 1 and 2 <= len(stem_parts[-1]) <= 16 else None
            )
        session.add(
            MediaStream(
                media_file_id=media.id,
                asset_id=asset.id,
                stream_index=next_index,
                type=(
                    MediaStreamType.CAPTION
                    if kind == AssetKind.CAPTION_SOURCE
                    else MediaStreamType.METADATA
                ),
                codec=suffix.lstrip("."),
                language=language,
                metadata_json={"source": "sidecar", "filename": display_name},
            )
        )
    session.add(
        AuditEvent(
            actor=actor,
            action="media_sidecar_attached",
            entity_type="media_file",
            entity_id=str(media.id),
            details={
                "asset_id": str(asset.id),
                "filename": display_name,
                "kind": kind.value,
            },
        )
    )
    await session.flush()
    return {
        "asset_id": str(asset.id),
        "kind": kind.value,
        "filename": display_name,
    }


async def import_media_path(
    session: AsyncSession,
    storage: Storage,
    *,
    project_id: uuid.UUID,
    path: Path,
    actor: str,
    settings: Settings,
    privacy_mode: PrivacyMode = PrivacyMode.PRESERVE,
    keep_video: bool = True,
    include_sidecars: bool = True,
    reviewed_conflict_id: uuid.UUID | None = None,
    commit: bool = True,
) -> tuple[MediaFile | None, dict]:
    project = await session.get(Project, project_id)
    if project is None:
        raise LookupError("project not found")
    sha256 = sha256_path(path)
    if reviewed_conflict_id is None:
        conflict = await _detect_import_conflict(
            session,
            project_id=project_id,
            path=path,
            incoming_sha256=sha256,
            actor=actor,
            privacy_mode=privacy_mode,
            keep_video=keep_video,
            include_sidecars=include_sidecars,
        )
        if conflict is not None:
            await session.commit()
            return None, {
                "path": str(path),
                "status": "review_required",
                "conflict_id": str(conflict.id),
                "conflict_type": conflict.type.value,
                "existing_media_id": (
                    str(conflict.existing_media_id)
                    if conflict.existing_media_id is not None
                    else None
                ),
            }
    size_bytes = path.stat().st_size
    await storage_maintenance.ensure_quota(
        session,
        incoming_bytes=size_bytes,
        global_quota_bytes=settings.storage_quota_bytes,
        project_id=project_id,
        project_quota_bytes=(project.settings or {}).get("storage_quota_bytes"),
    )
    scan = await content_safety.scan_file(path, settings)
    media = MediaFile(
        project_id=project_id,
        display_name=path.name[:400],
        original_filename=path.name[:400],
        mime_type=mimetypes.guess_type(path.name)[0],
        privacy_mode=privacy_mode,
        sha256=sha256,
        size_bytes=size_bytes,
    )
    session.add(media)
    await session.flush()
    await assets_svc.add_asset(
        session,
        storage,
        project_id=project_id,
        media_file_id=media.id,
        kind=AssetKind.SOURCE,
        src=path,
        ext=path.suffix.lstrip(".") or "bin",
        known_sha256=sha256,
        meta={
            "content_type": media.mime_type,
            "original_filename": path.name,
            "keep_video": keep_video,
            "import_source": "filesystem",
            "malware_scan": scan,
        },
    )
    attached = []
    if include_sidecars:
        for sidecar in discover_sidecars(path):
            await content_safety.scan_file(sidecar, settings)
            attached.append(
                await attach_sidecar(
                    session,
                    storage,
                    media=media,
                    path=sidecar,
                    actor=actor,
                )
            )
    await queue.enqueue(
        session,
        type=JobType.INGEST,
        lane=Lane.CPU,
        payload={"media_file_id": str(media.id), "keep_video": keep_video},
        project_id=project_id,
        media_file_id=media.id,
    )
    session.add(
        AuditEvent(
            actor=actor,
            action="media_filesystem_imported",
            entity_type="media_file",
            entity_id=str(media.id),
            details={"path": str(path), "sidecars": attached},
        )
    )
    if commit:
        await session.commit()
    return media, {
        "path": str(path),
        "status": "imported",
        "media_id": str(media.id),
        "sidecars": attached,
    }


async def resolve_import_conflict(
    session: AsyncSession,
    storage: Storage,
    *,
    conflict: MediaImportConflict,
    resolution: ImportConflictResolution,
    actor: str,
    note: str,
    settings: Settings,
) -> uuid.UUID | None:
    if conflict.status != ImportConflictStatus.PENDING:
        raise ValueError("import conflict is already resolved")
    if (
        conflict.type == ImportConflictType.EXACT_DUPLICATE
        and resolution == ImportConflictResolution.IMPORT_NEW
    ):
        raise ValueError("an exact duplicate cannot create a second project media row")
    if (
        conflict.type == ImportConflictType.FILENAME_COLLISION
        and resolution == ImportConflictResolution.ATTACH_SIDECARS
    ):
        raise ValueError("sidecars can only be attached to an exact duplicate")
    source_path = Path(conflict.source_path)
    if resolution != ImportConflictResolution.KEEP_EXISTING:
        if not source_path.is_file():
            raise ValueError("the reviewed import source is no longer available")
        if source_path_digest(source_path) != conflict.source_path_digest:
            raise ValueError("the reviewed import source path changed")
        if sha256_path(source_path) != conflict.incoming_sha256:
            raise ValueError("the reviewed import source content changed")

    conflict.status = ImportConflictStatus.RESOLVED
    conflict.resolution = resolution
    conflict.resolution_note = note.strip()
    conflict.resolved_by = actor
    conflict.resolved_at = datetime.now(UTC)
    result_media_id: uuid.UUID | None = conflict.existing_media_id
    attached: list[dict] = []
    if resolution == ImportConflictResolution.IMPORT_NEW:
        options = conflict.import_options or {}
        media, result = await import_media_path(
            session,
            storage,
            project_id=conflict.project_id,
            path=source_path,
            actor=actor,
            settings=settings,
            privacy_mode=PrivacyMode(
                str(options.get("privacy_mode") or PrivacyMode.PRESERVE.value)
            ),
            keep_video=bool(options.get("keep_video", True)),
            include_sidecars=bool(options.get("include_sidecars", True)),
            reviewed_conflict_id=conflict.id,
            commit=False,
        )
        if media is None or result["status"] != "imported":
            raise RuntimeError("reviewed media import did not create a media record")
        result_media_id = media.id
    elif resolution == ImportConflictResolution.ATTACH_SIDECARS:
        media = (
            await session.get(MediaFile, conflict.existing_media_id)
            if conflict.existing_media_id is not None
            else None
        )
        if media is None:
            raise ValueError("the existing duplicate media is no longer available")
        sidecars = discover_sidecars(source_path)
        if not sidecars:
            raise ValueError("the reviewed import has no sidecars to attach")
        for sidecar in sidecars:
            if sha256_path(sidecar) not in {
                str(item.get("sha256")) for item in (conflict.sidecars or [])
            }:
                raise ValueError("a reviewed sidecar changed after conflict detection")
            await content_safety.scan_file(sidecar, settings)
            attached.append(
                await attach_sidecar(
                    session,
                    storage,
                    media=media,
                    path=sidecar,
                    actor=actor,
                )
            )

    session.add(
        AuditEvent(
            actor=actor,
            action="media_import_conflict_resolved",
            entity_type="media_import_conflict",
            entity_id=str(conflict.id),
            details={
                "project_id": str(conflict.project_id),
                "type": conflict.type.value,
                "resolution": resolution.value,
                "existing_media_id": (
                    str(conflict.existing_media_id)
                    if conflict.existing_media_id is not None
                    else None
                ),
                "result_media_id": (
                    str(result_media_id) if result_media_id is not None else None
                ),
                "attached_sidecar_count": len(attached),
            },
        )
    )
    conflict.result_media_id = result_media_id
    await session.commit()
    return result_media_id
