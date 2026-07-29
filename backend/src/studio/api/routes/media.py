import asyncio
import hashlib
import json
import re
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.api import schemas, upload_safety
from studio.api.deps import (
    AuthenticatedUser,
    get_app_settings,
    get_session,
    get_storage,
    require_admin,
    require_user,
)
from studio.core.config import Settings
from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    CaptureSession,
    CaptureStatus,
    CollectionKind,
    IdentityObservation,
    ImportConflictResolution,
    ImportConflictStatus,
    ImportConflictType,
    JobType,
    Lane,
    MediaCollection,
    MediaFile,
    MediaImportConflict,
    MediaKind,
    MediaRendition,
    MediaStatus,
    MediaStream,
    ObservationStatus,
    PrivacyMode,
    Project,
    ResumableUploadSession,
    Segment,
    media_collection_items,
)
from studio.jobs import queue
from studio.media import ffmpeg
from studio.services import assets as assets_svc
from studio.services import (
    capture_sessions,
    content_credentials,
    media_deduplication,
    media_import,
    storage_maintenance,
    synthetic_audio,
)
from studio.services.transcription import media_analysis_summaries
from studio.storage import Storage
from studio.storage.local import sha256_file

router = APIRouter(tags=["media"], dependencies=[Depends(require_user)])

_EXT_RE = re.compile(r"^[a-z0-9]{1,10}$")
_UPLOAD_CHUNK_SIZE = 8 * 1024 * 1024
_STREAMABLE = {
    AssetKind.PROXY_WAV: ("audio/wav", "wav"),
    AssetKind.MASTER_WAV: ("audio/wav", "wav"),
    AssetKind.RESTORED_AUDIO: ("audio/wav", "wav"),
    AssetKind.NORMALIZED_AUDIO: ("audio/wav", "wav"),
    AssetKind.VOCAL_STEM: ("audio/wav", "wav"),
    AssetKind.INSTRUMENTAL_STEM: ("audio/wav", "wav"),
    AssetKind.CLONE_MIX: ("audio/wav", "wav"),
    AssetKind.EXPORT_BUNDLE: ("application/zip", "zip"),
    AssetKind.TRANSCRIPT: ("application/json", "json"),
    AssetKind.TRANSCRIPT_SAFETY_ANALYSIS: ("application/json", "json"),
    AssetKind.REDACTED_TRANSCRIPT: ("application/json", "json"),
    AssetKind.TRANSLATED_TRANSCRIPT: ("application/json", "json"),
    AssetKind.DUBBED_AUDIO: ("audio/wav", "wav"),
    AssetKind.DUBBED_MEDIA: ("video/mp4", "mp4"),
    AssetKind.PEAKS: ("application/json", "json"),
}

_SMART_COLLECTION_QUERY_FIELDS = {
    "q",
    "media_kind",
    "status",
    "identity_id",
    "favorite",
    "tags",
    "captured_from",
    "captured_to",
}


def _safe_ext(filename: str | None) -> str:
    ext = Path(filename or "").suffix.lstrip(".").lower()
    return ext if _EXT_RE.match(ext) else "bin"


def _session_part_path(storage: Storage, upload_id: uuid.UUID) -> Path:
    return storage.tmp / f"resumable-{upload_id.hex}.part"


def _upload_owner_key(actor: AuthenticatedUser) -> str:
    if actor.service_account_id is not None:
        return f"service:{actor.service_account_id}"
    if actor.id is not None:
        return f"user:{actor.id}"
    return f"local:{actor.email}"


def _upload_out(upload: ResumableUploadSession) -> schemas.UploadSessionOut:
    return schemas.UploadSessionOut(
        id=upload.id,
        project_id=upload.project_id,
        uploaded_bytes=upload.uploaded_bytes,
        chunk_size=upload.chunk_size,
        expires_at=upload.expires_at,
        **upload.details,
    )


async def _owned_upload(
    session: AsyncSession,
    upload_id: uuid.UUID,
    actor: AuthenticatedUser,
    *,
    for_update: bool = False,
) -> ResumableUploadSession:
    statement = sa.select(ResumableUploadSession).where(
        ResumableUploadSession.id == upload_id,
        ResumableUploadSession.owner_key == _upload_owner_key(actor),
    )
    if for_update:
        statement = statement.with_for_update()
    upload = (await session.execute(statement)).scalar_one_or_none()
    if upload is None:
        raise HTTPException(404, "upload session not found")
    if upload.expires_at <= datetime.now(UTC):
        raise HTTPException(410, "upload session expired")
    return upload


async def prune_expired_upload_sessions(
    session: AsyncSession,
    storage: Storage,
) -> int:
    rows = list(
        (
            await session.execute(
                sa.select(ResumableUploadSession)
                .where(ResumableUploadSession.expires_at <= datetime.now(UTC))
                .with_for_update(skip_locked=True)
                .limit(1000)
            )
        ).scalars()
    )
    for upload in rows:
        await session.delete(upload)
    await session.commit()
    for upload in rows:
        await asyncio.to_thread(
            _session_part_path(storage, upload.id).unlink,
            missing_ok=True,
        )
    return len(rows)


def _object_upload_session_path(storage: Storage, upload_id: uuid.UUID) -> Path:
    return storage.tmp / f"object-upload-{upload_id.hex}.json"


def _read_object_upload_session(
    storage: Storage,
    upload_id: uuid.UUID,
    actor: AuthenticatedUser,
) -> schemas.ObjectUploadSessionOut:
    path = _object_upload_session_path(storage, upload_id)
    try:
        persisted = json.loads(path.read_text("utf-8"))
        if persisted.get("owner_key") != _upload_owner_key(actor):
            raise HTTPException(404, "object upload session not found")
        return schemas.ObjectUploadSessionOut.model_validate(persisted["upload"])
    except HTTPException:
        raise
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        raise HTTPException(404, "object upload session not found") from None


def _write_object_upload_session(
    storage: Storage,
    upload: schemas.ObjectUploadSessionOut,
    actor: AuthenticatedUser,
) -> None:
    path = _object_upload_session_path(storage, upload.id)
    replacement = path.with_suffix(".json.tmp")
    replacement.write_text(
        json.dumps(
            {
                "owner_key": _upload_owner_key(actor),
                "upload": upload.model_dump(mode="json"),
            },
            separators=(",", ":"),
        ),
        "utf-8",
    )
    replacement.replace(path)


async def prune_expired_object_upload_sessions(storage: Storage) -> int:
    removed = 0
    for path in storage.tmp.glob("object-upload-*.json"):
        try:
            persisted = json.loads(await asyncio.to_thread(path.read_text, "utf-8"))
            upload = schemas.ObjectUploadSessionOut.model_validate(persisted["upload"])
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            await asyncio.to_thread(path.unlink, missing_ok=True)
            removed += 1
            continue
        if upload.expires_at > datetime.now(UTC):
            continue
        if await asyncio.to_thread(storage.exists, upload.uri):
            await asyncio.to_thread(storage.delete, upload.uri)
        await asyncio.to_thread(path.unlink, missing_ok=True)
        removed += 1
    return removed


def _write_chunk_at(path: Path, offset: int, payload: bytes) -> None:
    with path.open("r+b") as out:
        out.seek(offset)
        out.write(payload)
        out.flush()


async def _scan_upload(path: Path, settings: Settings) -> dict:
    return await upload_safety.scan_staged_upload(path, settings)


@router.post("/projects/{project_id}/media", response_model=schemas.MediaOut, status_code=201)
async def upload_media(
    project_id: uuid.UUID,
    file: UploadFile,
    keep_video: bool = Form(False),
    privacy_mode: PrivacyMode = Form(PrivacyMode.PRESERVE),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")

    tmp = storage.tmp / f"upload-{uuid.uuid4().hex}"
    digest = hashlib.sha256()
    size = 0
    try:
        out = await asyncio.to_thread(tmp.open, "wb")
        try:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > settings.upload_max_bytes:
                    raise HTTPException(413, "upload exceeds size limit")
                digest.update(chunk)
                await asyncio.to_thread(out.write, chunk)
        finally:
            await asyncio.to_thread(out.close)
        if size == 0:
            raise HTTPException(400, "empty upload")
        scan = await _scan_upload(tmp, settings)
        sha = digest.hexdigest()

        existing = (
            await session.execute(
                sa.select(MediaFile).where(
                    MediaFile.project_id == project_id, MediaFile.sha256 == sha
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(409, f"identical file already in project: {existing.display_name}")
        try:
            await storage_maintenance.ensure_quota(
                session,
                incoming_bytes=size,
                global_quota_bytes=settings.storage_quota_bytes,
                project_id=project_id,
                project_quota_bytes=(project.settings or {}).get("storage_quota_bytes"),
            )
        except ValueError as exc:
            raise HTTPException(413, str(exc)) from None

        media = MediaFile(
            project_id=project_id,
            display_name=Path(file.filename or "upload").name[:400],
            original_filename=Path(file.filename or "upload").name[:400],
            mime_type=file.content_type,
            privacy_mode=privacy_mode,
            sha256=sha,
            size_bytes=size,
        )
        session.add(media)
        await session.flush()
        await assets_svc.add_asset(
            session,
            storage,
            project_id=project_id,
            media_file_id=media.id,
            kind=AssetKind.SOURCE,
            src=tmp,
            ext=_safe_ext(file.filename),
            meta={
                "content_type": file.content_type,
                "original_filename": Path(file.filename or "upload").name[:400],
                "keep_video": keep_video,
                "malware_scan": scan,
            },
            known_sha256=sha,
        )
        await queue.enqueue(
            session,
            type=JobType.INGEST,
            lane=Lane.CPU,
            payload={"media_file_id": str(media.id), "keep_video": keep_video},
            project_id=project_id,
            media_file_id=media.id,
        )
        await session.commit()
        return media
    finally:
        await asyncio.to_thread(tmp.unlink, missing_ok=True)


@router.get("/projects/{project_id}/media", response_model=list[schemas.MediaOut])
async def list_media(project_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    rows = list(
        (
            await session.execute(
                sa.select(MediaFile)
                .where(MediaFile.project_id == project_id)
                .order_by(MediaFile.created_at.desc())
            )
        ).scalars()
    )
    summaries = await media_analysis_summaries(session, [media.id for media in rows])
    return [
        schemas.MediaOut(
            **(schemas.MediaOut.model_validate(media).model_dump() | summaries.get(media.id, {}))
        )
        for media in rows
    ]


@router.post(
    "/projects/{project_id}/media/uploads",
    response_model=schemas.UploadSessionOut,
    status_code=201,
)
async def create_upload_session(
    project_id: uuid.UUID,
    body: schemas.UploadSessionCreate,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
    actor: AuthenticatedUser = Depends(require_user),
):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    if body.size_bytes > settings.upload_max_bytes:
        limit_gib = settings.upload_max_bytes / (1024**3)
        raise HTTPException(413, f"upload exceeds the configured {limit_gib:g} GiB limit")
    upload_id = uuid.uuid4()
    expires_at = datetime.now(UTC) + timedelta(
        hours=settings.upload_session_expire_hours
    )
    upload = ResumableUploadSession(
        id=upload_id,
        project_id=project_id,
        owner_key=_upload_owner_key(actor),
        details=body.model_dump(mode="json"),
        size_bytes=body.size_bytes,
        uploaded_bytes=0,
        chunk_size=_UPLOAD_CHUNK_SIZE,
        expires_at=expires_at,
    )
    part_path = _session_part_path(storage, upload_id)
    await asyncio.to_thread(part_path.touch, exist_ok=False)
    try:
        await storage_maintenance.ensure_quota(
            session,
            incoming_bytes=body.size_bytes,
            global_quota_bytes=settings.storage_quota_bytes,
            project_id=project_id,
            project_quota_bytes=(project.settings or {}).get("storage_quota_bytes"),
        )
        session.add(upload)
        if body.capture_session_id is not None:
            capture = await session.get(
                CaptureSession,
                body.capture_session_id,
                with_for_update=True,
            )
            if capture is None or capture.project_id != project_id:
                raise HTTPException(404, "capture session not found in this project")
            await capture_sessions.apply_event(
                session,
                capture,
                event="upload_started",
                expected_version=capture.version,
                actor=actor.email,
                values={},
            )
            capture.stats = {
                **(capture.stats or {}),
                "upload_id": str(upload_id),
                "upload_filename": Path(body.filename).name[:400],
            }
        await session.commit()
    except capture_sessions.CaptureSessionError as exc:
        await session.rollback()
        await asyncio.to_thread(part_path.unlink, missing_ok=True)
        raise HTTPException(
            409,
            {
                "code": "capture_state_conflict",
                "message": str(exc),
                "capture_session_id": str(body.capture_session_id),
            },
        ) from None
    except ValueError as exc:
        await session.rollback()
        await asyncio.to_thread(part_path.unlink, missing_ok=True)
        raise HTTPException(413, str(exc)) from None
    except Exception:
        await session.rollback()
        await asyncio.to_thread(part_path.unlink, missing_ok=True)
        raise
    return _upload_out(upload)


@router.get("/media/uploads/{upload_id}", response_model=schemas.UploadSessionOut)
async def get_upload_session(
    upload_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_user),
):
    return _upload_out(await _owned_upload(session, upload_id, actor))


@router.put("/media/uploads/{upload_id}", response_model=schemas.UploadSessionOut)
async def append_upload_chunk(
    upload_id: uuid.UUID,
    request: Request,
    offset: int = Query(ge=0),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    actor: AuthenticatedUser = Depends(require_user),
):
    upload = await _owned_upload(session, upload_id, actor, for_update=True)
    if offset != upload.uploaded_bytes:
        raise HTTPException(409, f"upload offset is {upload.uploaded_bytes}, not {offset}")
    part_path = _session_part_path(storage, upload_id)
    if not part_path.exists():
        raise HTTPException(404, "upload session data not found")

    payload = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        written = len(payload) + len(chunk)
        if written > upload.chunk_size or offset + written > upload.size_bytes:
            raise HTTPException(413, "upload chunk is too large")
        payload.extend(chunk)
    written = len(payload)
    if written == 0:
        raise HTTPException(400, "empty upload chunk")
    await asyncio.to_thread(_write_chunk_at, part_path, offset, bytes(payload))

    upload.uploaded_bytes = offset + written
    await session.commit()
    return _upload_out(upload)


@router.post(
    "/media/uploads/{upload_id}/complete",
    response_model=schemas.MediaOut,
    status_code=201,
)
async def complete_upload_session(
    upload_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
    actor: AuthenticatedUser = Depends(require_user),
):
    upload_record = await _owned_upload(session, upload_id, actor, for_update=True)
    upload = _upload_out(upload_record)
    part_path = _session_part_path(storage, upload_id)
    if not part_path.exists():
        raise HTTPException(404, "upload session data not found")
    if upload.uploaded_bytes != upload.size_bytes or part_path.stat().st_size != upload.size_bytes:
        raise HTTPException(409, "upload is not complete")
    project = await session.get(Project, upload.project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    capture = None
    if upload.capture_session_id is not None:
        capture = await session.get(
            CaptureSession,
            upload.capture_session_id,
            with_for_update=True,
        )
        if capture is None or capture.project_id != upload.project_id:
            raise HTTPException(409, "capture session no longer belongs to this project")
        if capture.status != CaptureStatus.UPLOADING:
            raise HTTPException(
                409,
                f"capture cannot complete while it is {capture.status.value}",
            )
        if (capture.stats or {}).get("upload_id") != str(upload_id):
            raise HTTPException(409, "capture is linked to a newer upload session")

    sha = await asyncio.to_thread(sha256_file, part_path)
    scan = await _scan_upload(part_path, settings)
    existing = (
        await session.execute(
            sa.select(MediaFile).where(
                MediaFile.project_id == upload.project_id,
                MediaFile.sha256 == sha,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(409, f"identical file already in project: {existing.display_name}")
    try:
        await storage_maintenance.ensure_quota(
            session,
            incoming_bytes=upload.size_bytes,
            global_quota_bytes=settings.storage_quota_bytes,
            project_id=upload.project_id,
            project_quota_bytes=(project.settings or {}).get("storage_quota_bytes"),
            exclude_upload_id=upload_id,
        )
    except ValueError as exc:
        raise HTTPException(413, str(exc)) from None

    media = MediaFile(
        project_id=upload.project_id,
        display_name=Path(upload.display_name).name[:400],
        original_filename=Path(upload.filename).name[:400],
        mime_type=upload.content_type,
        privacy_mode=PrivacyMode(upload.privacy_mode),
        sha256=sha,
        size_bytes=upload.size_bytes,
        captured_at=(capture.started_at if capture is not None else None),
        source_metadata=(
            {
                "capture": {
                    "schema": "identity-media-studio.browser-capture.v1",
                    "session_id": str(capture.id),
                    "kind": capture.kind.value,
                    "sources": capture.sources,
                    "capture_settings": capture.capture_settings,
                    "participant_count": len(capture.participants),
                    "stats": capture.stats,
                }
            }
            if capture is not None
            else {}
        ),
    )
    session.add(media)
    await session.flush()
    await assets_svc.add_asset(
        session,
        storage,
        project_id=upload.project_id,
        media_file_id=media.id,
        kind=AssetKind.SOURCE,
        src=part_path,
        ext=_safe_ext(upload.filename),
        meta={
            "content_type": upload.content_type,
            "original_filename": Path(upload.display_name).name[:400],
            "uploaded_filename": Path(upload.filename).name[:400],
            "source_size_bytes": upload.source_size_bytes,
            "client_audio_extracted": upload.client_audio_extracted,
            "keep_video": upload.keep_video,
            "process_after_upload": upload.process_after_upload,
            "capture_session_id": (
                str(upload.capture_session_id)
                if upload.capture_session_id is not None
                else None
            ),
            "malware_scan": scan,
        },
        known_sha256=sha,
    )
    await queue.enqueue(
        session,
        type=JobType.INGEST,
        lane=Lane.CPU,
        payload={
            "media_file_id": str(media.id),
            "keep_video": upload.keep_video,
            "process_after_ingest": upload.process_after_upload,
        },
        project_id=upload.project_id,
        media_file_id=media.id,
    )
    if capture is not None:
        try:
            await capture_sessions.link_completed_media(
                session,
                capture,
                media,
                actor=actor.email,
                upload_id=upload_id,
            )
        except capture_sessions.CaptureSessionError as exc:
            await session.rollback()
            raise HTTPException(
                409,
                {
                    "code": "capture_state_conflict",
                    "message": str(exc),
                    "capture_session_id": str(capture.id),
                },
            ) from None
    await session.delete(upload_record)
    await session.commit()
    await asyncio.to_thread(part_path.unlink, missing_ok=True)
    return media


@router.delete("/media/uploads/{upload_id}", status_code=204)
async def cancel_upload_session(
    upload_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    actor: AuthenticatedUser = Depends(require_user),
):
    upload_record = await _owned_upload(session, upload_id, actor, for_update=True)
    upload = _upload_out(upload_record)
    part_path = _session_part_path(storage, upload_id)
    if upload.capture_session_id is not None:
        capture = await session.get(
            CaptureSession,
            upload.capture_session_id,
            with_for_update=True,
        )
        if (
            capture is not None
            and capture.status == CaptureStatus.UPLOADING
            and (capture.stats or {}).get("upload_id") == str(upload_id)
        ):
            await capture_sessions.apply_event(
                session,
                capture,
                event="upload_canceled",
                expected_version=capture.version,
                actor=actor.email,
                values={},
            )
    await session.delete(upload_record)
    await session.commit()
    await asyncio.to_thread(part_path.unlink, missing_ok=True)


@router.post(
    "/projects/{project_id}/media/object-uploads",
    response_model=schemas.ObjectUploadSessionOut,
    status_code=201,
)
async def create_object_upload_session(
    project_id: uuid.UUID,
    body: schemas.ObjectUploadSessionCreate,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
    actor: AuthenticatedUser = Depends(require_user),
):
    presign = getattr(storage, "presigned_upload", None)
    if not callable(presign):
        raise HTTPException(
            409,
            "direct object upload is unavailable for the configured storage backend",
        )
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    if body.size_bytes > settings.upload_max_bytes:
        raise HTTPException(413, "upload exceeds size limit")
    existing = await session.scalar(
        sa.select(MediaFile).where(
            MediaFile.project_id == project_id,
            MediaFile.sha256 == body.sha256,
        )
    )
    if existing is not None:
        raise HTTPException(
            409,
            f"identical file already in project: {existing.display_name}",
        )
    try:
        await storage_maintenance.ensure_quota(
            session,
            incoming_bytes=body.size_bytes,
            global_quota_bytes=settings.storage_quota_bytes,
            project_id=project_id,
            project_quota_bytes=(project.settings or {}).get("storage_quota_bytes"),
        )
    except ValueError as exc:
        raise HTTPException(413, str(exc)) from None

    upload_id = uuid.uuid4()
    result = await asyncio.to_thread(
        presign,
        digest=body.sha256,
        ext=_safe_ext(body.filename),
        size_bytes=body.size_bytes,
        content_type=body.content_type,
        upload_id=upload_id.hex,
        expires_seconds=900,
    )
    upload = schemas.ObjectUploadSessionOut(
        **body.model_dump(),
        id=upload_id,
        project_id=project_id,
        uri=result["uri"],
        upload_url=result["url"],
        upload_fields=result["fields"],
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    await asyncio.to_thread(_write_object_upload_session, storage, upload, actor)
    return upload


@router.post(
    "/media/object-uploads/{upload_id}/complete",
    response_model=schemas.MediaOut,
    status_code=201,
)
async def complete_object_upload_session(
    upload_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
    actor: AuthenticatedUser = Depends(require_user),
):
    upload = await asyncio.to_thread(
        _read_object_upload_session,
        storage,
        upload_id,
        actor,
    )
    session_path = _object_upload_session_path(storage, upload_id)
    if upload.expires_at < datetime.now(UTC):
        raise HTTPException(410, "object upload session expired")
    if not await asyncio.to_thread(storage.exists, upload.uri):
        raise HTTPException(409, "uploaded object is not available")
    actual_size = await asyncio.to_thread(storage.size, upload.uri)
    if actual_size != upload.size_bytes:
        await asyncio.to_thread(storage.delete, upload.uri)
        raise HTTPException(422, "uploaded object size does not match the request")
    if not await asyncio.to_thread(storage.verify, upload.uri, upload.sha256):
        await asyncio.to_thread(storage.delete, upload.uri)
        raise HTTPException(422, "uploaded object digest does not match the request")
    scan_path = await asyncio.to_thread(storage.path_for, upload.uri)
    scan = await _scan_upload(scan_path, settings)
    project = await session.get(Project, upload.project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    existing = await session.scalar(
        sa.select(MediaFile).where(
            MediaFile.project_id == upload.project_id,
            MediaFile.sha256 == upload.sha256,
        )
    )
    if existing is not None:
        raise HTTPException(
            409,
            f"identical file already in project: {existing.display_name}",
        )
    finalize = getattr(storage, "finalize_presigned_upload", None)
    if not callable(finalize):
        raise HTTPException(409, "object upload finalization is unavailable")
    final_uri = await asyncio.to_thread(finalize, upload.uri)
    media = MediaFile(
        project_id=upload.project_id,
        display_name=Path(upload.display_name).name[:400],
        original_filename=Path(upload.filename).name[:400],
        mime_type=upload.content_type,
        privacy_mode=PrivacyMode(upload.privacy_mode),
        sha256=upload.sha256,
        size_bytes=upload.size_bytes,
    )
    session.add(media)
    await session.flush()
    await assets_svc.register_asset(
        session,
        storage,
        project_id=upload.project_id,
        media_file_id=media.id,
        kind=AssetKind.SOURCE,
        uri=final_uri,
        sha256=upload.sha256,
        size_bytes=upload.size_bytes,
        ext=_safe_ext(upload.filename),
        meta={
            "content_type": upload.content_type,
            "original_filename": Path(upload.filename).name[:400],
            "keep_video": upload.keep_video,
            "process_after_upload": upload.process_after_upload,
            "direct_object_upload": True,
            "malware_scan": scan,
        },
    )
    await queue.enqueue(
        session,
        type=JobType.INGEST,
        lane=Lane.CPU,
        payload={
            "media_file_id": str(media.id),
            "keep_video": upload.keep_video,
            "process_after_ingest": upload.process_after_upload,
        },
        project_id=upload.project_id,
        media_file_id=media.id,
    )
    await session.commit()
    await asyncio.to_thread(session_path.unlink, missing_ok=True)
    return media


@router.post(
    "/media/{media_id}/sidecars",
    response_model=schemas.SidecarImportOut,
    status_code=201,
)
async def upload_sidecar(
    media_id: uuid.UUID,
    file: UploadFile,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
    actor: AuthenticatedUser = Depends(require_user),
):
    media = await session.get(MediaFile, media_id)
    if media is None:
        raise HTTPException(404, "media not found")
    extension = Path(file.filename or "").suffix.casefold()
    if extension not in media_import.SIDECAR_EXTENSIONS:
        raise HTTPException(
            422,
            f"supported sidecars: {sorted(media_import.SIDECAR_EXTENSIONS)}",
        )
    temp_path = storage.tmp / f"sidecar-{uuid.uuid4().hex}{extension}"
    size = 0
    try:
        output = await asyncio.to_thread(temp_path.open, "wb")
        try:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > settings.upload_max_bytes:
                    raise HTTPException(413, "sidecar exceeds size limit")
                await asyncio.to_thread(output.write, chunk)
        finally:
            await asyncio.to_thread(output.close)
        if size == 0:
            raise HTTPException(400, "empty sidecar")
        await _scan_upload(temp_path, settings)
        try:
            result = await media_import.attach_sidecar(
                session,
                storage,
                media=media,
                path=temp_path,
                actor=actor.email,
                original_filename=file.filename,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            await session.rollback()
            raise HTTPException(422, f"invalid sidecar: {exc}") from None
        await session.commit()
        return result
    finally:
        await asyncio.to_thread(temp_path.unlink, missing_ok=True)


async def _import_conflict_out(
    session: AsyncSession,
    conflict: MediaImportConflict,
) -> schemas.MediaImportConflictOut:
    existing_name = (
        await session.scalar(
            sa.select(MediaFile.display_name).where(
                MediaFile.id == conflict.existing_media_id
            )
        )
        if conflict.existing_media_id is not None
        else None
    )
    if conflict.status == ImportConflictStatus.RESOLVED:
        allowed: list[str] = []
    elif conflict.type == ImportConflictType.EXACT_DUPLICATE:
        allowed = [ImportConflictResolution.KEEP_EXISTING.value]
        if conflict.sidecars:
            allowed.append(ImportConflictResolution.ATTACH_SIDECARS.value)
    else:
        allowed = [
            ImportConflictResolution.KEEP_EXISTING.value,
            ImportConflictResolution.IMPORT_NEW.value,
        ]
    return schemas.MediaImportConflictOut(
        id=conflict.id,
        project_id=conflict.project_id,
        existing_media_id=conflict.existing_media_id,
        existing_media_name=existing_name,
        result_media_id=conflict.result_media_id,
        type=conflict.type.value,
        status=conflict.status.value,
        source_name=conflict.source_name,
        source_path_digest=conflict.source_path_digest,
        incoming_sha256=conflict.incoming_sha256,
        incoming_size_bytes=conflict.incoming_size_bytes,
        sidecars=list(conflict.sidecars or []),
        import_options=dict(conflict.import_options or {}),
        detected_by=conflict.detected_by,
        resolution=(conflict.resolution.value if conflict.resolution else None),
        resolution_note=conflict.resolution_note,
        resolved_by=conflict.resolved_by,
        resolved_at=conflict.resolved_at,
        allowed_resolutions=allowed,
        created_at=conflict.created_at,
        updated_at=conflict.updated_at,
    )


@router.get(
    "/media-import-conflicts",
    response_model=list[schemas.MediaImportConflictOut],
)
async def list_media_import_conflicts(
    project_id: uuid.UUID | None = None,
    status: Literal["pending", "resolved"] = Query(default="pending"),
    conflict_type: Literal["exact_duplicate", "filename_collision"] | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    _actor: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    statement = sa.select(MediaImportConflict).where(
        MediaImportConflict.status == ImportConflictStatus(status)
    )
    if project_id is not None:
        statement = statement.where(MediaImportConflict.project_id == project_id)
    if conflict_type is not None:
        statement = statement.where(
            MediaImportConflict.type == ImportConflictType(conflict_type)
        )
    conflicts = list(
        (
            await session.execute(
                statement.order_by(
                    MediaImportConflict.created_at.desc(),
                    MediaImportConflict.id.desc(),
                ).limit(limit)
            )
        ).scalars()
    )
    return [
        await _import_conflict_out(session, conflict) for conflict in conflicts
    ]


@router.post(
    "/media-import-conflicts/{conflict_id}/resolve",
    response_model=schemas.MediaImportConflictOut,
)
async def resolve_media_import_conflict(
    conflict_id: uuid.UUID,
    body: schemas.MediaImportConflictResolveIn,
    actor: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
):
    conflict = await session.get(MediaImportConflict, conflict_id)
    if conflict is None:
        raise HTTPException(404, "media import conflict not found")
    try:
        await media_import.resolve_import_conflict(
            session,
            storage,
            conflict=conflict,
            resolution=ImportConflictResolution(body.resolution),
            actor=actor.email,
            note=body.note,
            settings=settings,
        )
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(409, str(exc)) from None
    await session.refresh(conflict)
    return await _import_conflict_out(session, conflict)


@router.get("/media/{media_id}", response_model=schemas.MediaDetailOut)
async def media_detail(media_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    media = await session.get(MediaFile, media_id)
    if media is None:
        raise HTTPException(404, "media not found")
    assets = (
        (
            await session.execute(
                sa.select(Asset)
                .where(Asset.media_file_id == media_id)
                .order_by(Asset.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    streams = list(
        (
            await session.execute(
                sa.select(MediaStream)
                .where(MediaStream.media_file_id == media_id)
                .order_by(MediaStream.stream_index, MediaStream.id)
            )
        ).scalars()
    )
    renditions = list(
        (
            await session.execute(
                sa.select(MediaRendition)
                .where(MediaRendition.media_file_id == media_id)
                .order_by(MediaRendition.created_at, MediaRendition.id)
            )
        ).scalars()
    )
    summary = (await media_analysis_summaries(session, [media.id])).get(media.id, {})
    return schemas.MediaDetailOut(
        **(schemas.MediaOut.model_validate(media).model_dump() | summary),
        assets=[schemas.AssetOut.model_validate(a) for a in assets],
        streams=[schemas.MediaStreamOut.model_validate(stream) for stream in streams],
        renditions=[
            schemas.MediaRenditionOut.model_validate(rendition) for rendition in renditions
        ],
    )


@router.patch("/media/{media_id}", response_model=schemas.MediaOut)
async def patch_media(
    media_id: uuid.UUID,
    body: schemas.MediaPatch,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    media = await session.get(MediaFile, media_id)
    if media is None:
        raise HTTPException(404, "media not found")
    changes = body.model_dump(exclude_unset=True)
    if body.display_name is not None:
        media.display_name = Path(body.display_name.strip()).name[:400]
    if body.tags is not None:
        media.tags = list(dict.fromkeys(tag.strip() for tag in body.tags if tag.strip()))
    if body.favorite is not None:
        media.favorite = body.favorite
    if body.external_ids is not None:
        media.external_ids = body.external_ids
    if body.privacy_mode is not None:
        from studio.services import media_catalog

        media.privacy_mode = PrivacyMode(body.privacy_mode)
        media.probe = media_catalog.sanitize_probe(media.probe or {}, media.privacy_mode)
        media.source_metadata = media_catalog.extracted_metadata(
            media.probe or {}, media.privacy_mode
        )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="media_metadata_updated",
            entity_type="media_file",
            entity_id=str(media.id),
            details={"fields": sorted(changes)},
        )
    )
    await session.commit()
    await session.refresh(media)
    return media


@router.get(
    "/media/{media_id}/duplicates",
    response_model=list[schemas.MediaDuplicateOut],
)
async def media_duplicates(
    media_id: uuid.UUID,
    scope: Literal["project", "workspace"] = Query(default="workspace"),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    media = await session.get(MediaFile, media_id)
    if media is None:
        raise HTTPException(404, "media not found")
    rows, filtered_count = (
        await media_deduplication.visible_exact_duplicates(
            session,
            media,
            actor=actor.email,
            actor_role=actor.role,
            scope=scope,
        )
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="media_duplicates_viewed",
            entity_type="media_file",
            entity_id=str(media.id),
            details={
                "project_id": str(media.project_id),
                "scope": scope,
                "visible_count": len(rows),
                "filtered_count": filtered_count,
            },
        )
    )
    await session.commit()
    return rows


@router.delete("/media/{media_id}", status_code=204)
async def delete_media(media_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    media = await session.get(MediaFile, media_id)
    if media is None:
        raise HTTPException(404, "media not found")
    await session.delete(media)
    await session.commit()


def _smart_collection_statement(collection: MediaCollection):
    query = collection.query or {}
    unknown = set(query) - _SMART_COLLECTION_QUERY_FIELDS
    if unknown:
        raise HTTPException(
            422,
            f"unsupported smart collection fields: {', '.join(sorted(unknown))}",
        )
    statement = sa.select(MediaFile)
    if collection.project_id is not None:
        statement = statement.where(MediaFile.project_id == collection.project_id)
    text_query = str(query.get("q") or "").strip()
    if text_query:
        if len(text_query) < 2:
            raise HTTPException(422, "smart collection q must contain at least two characters")
        pattern = f"%{text_query}%"
        vector = sa.func.to_tsvector("simple", sa.func.coalesce(Segment.text, ""))
        tsquery = sa.func.websearch_to_tsquery("simple", text_query)
        transcript_match = sa.exists(
            sa.select(Segment.id).where(
                Segment.revision_id == MediaFile.current_revision_id,
                sa.or_(vector.op("@@")(tsquery), Segment.text.ilike(pattern)),
            )
        )
        statement = statement.where(
            sa.or_(
                MediaFile.display_name.ilike(pattern),
                MediaFile.original_filename.ilike(pattern),
                sa.cast(MediaFile.tags, sa.Text).ilike(pattern),
                sa.cast(MediaFile.external_ids, sa.Text).ilike(pattern),
                transcript_match,
            )
        )
    if query.get("media_kind"):
        try:
            statement = statement.where(MediaFile.kind == MediaKind(query["media_kind"]))
        except ValueError:
            raise HTTPException(422, "invalid smart collection media_kind") from None
    if query.get("status"):
        try:
            statement = statement.where(MediaFile.status == MediaStatus(query["status"]))
        except ValueError:
            raise HTTPException(422, "invalid smart collection status") from None
    if query.get("identity_id"):
        try:
            selected_identity_id = uuid.UUID(str(query["identity_id"]))
        except ValueError:
            raise HTTPException(422, "invalid smart collection identity_id") from None
        statement = statement.where(
            sa.exists(
                sa.select(IdentityObservation.id).where(
                    IdentityObservation.media_file_id == MediaFile.id,
                    IdentityObservation.identity_id == selected_identity_id,
                    IdentityObservation.status == ObservationStatus.ACTIVE,
                )
            )
        )
    if query.get("favorite") is not None:
        if not isinstance(query["favorite"], bool):
            raise HTTPException(422, "smart collection favorite must be boolean")
        statement = statement.where(MediaFile.favorite.is_(query["favorite"]))
    tags = query.get("tags") or []
    if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
        raise HTTPException(422, "smart collection tags must be a list of strings")
    for tag in tags:
        statement = statement.where(MediaFile.tags.contains([tag]))
    for field in ("captured_from", "captured_to"):
        if query.get(field):
            try:
                captured = datetime.fromisoformat(str(query[field]).replace("Z", "+00:00"))
            except ValueError:
                raise HTTPException(422, f"invalid smart collection {field}") from None
            statement = statement.where(
                MediaFile.captured_at >= captured
                if field == "captured_from"
                else MediaFile.captured_at <= captured
            )
    return statement.order_by(MediaFile.created_at.desc(), MediaFile.id.desc())


@router.get("/media-collections", response_model=list[schemas.MediaCollectionOut])
async def list_media_collections(
    project_id: uuid.UUID | None = None,
    session: AsyncSession = Depends(get_session),
):
    stmt = sa.select(MediaCollection).order_by(MediaCollection.name, MediaCollection.id)
    if project_id is not None:
        stmt = stmt.where(MediaCollection.project_id == project_id)
    collections = list((await session.execute(stmt)).scalars())
    output = []
    for collection in collections:
        if collection.kind == CollectionKind.SMART:
            count_statement = sa.select(sa.func.count()).select_from(
                _smart_collection_statement(collection).order_by(None).subquery()
            )
        else:
            count_statement = sa.select(
                sa.func.count(media_collection_items.c.media_file_id)
            ).where(media_collection_items.c.collection_id == collection.id)
        item_count = int((await session.execute(count_statement)).scalar_one())
        output.append(
            schemas.MediaCollectionOut(
                **schemas.MediaCollectionOut.model_validate(collection).model_dump(
                    exclude={"item_count"}
                ),
                item_count=item_count,
            )
        )
    return output


@router.post(
    "/media-collections",
    response_model=schemas.MediaCollectionOut,
    status_code=201,
)
async def create_media_collection(
    body: schemas.MediaCollectionCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    if body.project_id is not None and await session.get(Project, body.project_id) is None:
        raise HTTPException(404, "project not found")
    collection = MediaCollection(
        project_id=body.project_id,
        name=body.name.strip(),
        description=body.description,
        kind=CollectionKind(body.kind),
        query=body.query,
        created_by=actor.email,
    )
    if collection.kind == CollectionKind.SMART:
        _smart_collection_statement(collection)
    session.add(collection)
    try:
        await session.flush()
    except Exception:
        await session.rollback()
        raise HTTPException(
            409, "a collection with this name already exists in the scope"
        ) from None
    session.add(
        AuditEvent(
            actor=actor.email,
            action="media_collection_created",
            entity_type="media_collection",
            entity_id=str(collection.id),
            details={"kind": collection.kind.value},
        )
    )
    await session.commit()
    item_count = 0
    if collection.kind == CollectionKind.SMART:
        item_count = int(
            (
                await session.execute(
                    sa.select(sa.func.count()).select_from(
                        _smart_collection_statement(collection).order_by(None).subquery()
                    )
                )
            ).scalar_one()
        )
    return schemas.MediaCollectionOut(
        **schemas.MediaCollectionOut.model_validate(collection).model_dump(exclude={"item_count"}),
        item_count=item_count,
    )


async def _collection_or_404(session: AsyncSession, collection_id: uuid.UUID) -> MediaCollection:
    collection = await session.get(MediaCollection, collection_id)
    if collection is None:
        raise HTTPException(404, "media collection not found")
    return collection


@router.get(
    "/media-collections/{collection_id}/items",
    response_model=list[schemas.MediaOut],
)
async def media_collection_items_list(
    collection_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    collection = await _collection_or_404(session, collection_id)
    if collection.kind == CollectionKind.SMART:
        return list((await session.execute(_smart_collection_statement(collection))).scalars())
    return list(
        (
            await session.execute(
                sa.select(MediaFile)
                .join(
                    media_collection_items,
                    media_collection_items.c.media_file_id == MediaFile.id,
                )
                .where(media_collection_items.c.collection_id == collection_id)
                .order_by(media_collection_items.c.added_at.desc(), MediaFile.id)
            )
        ).scalars()
    )


@router.get(
    "/media-collections/{collection_id}/contact-sheet",
    response_model=schemas.MediaContactSheetOut,
)
async def media_collection_contact_sheet(
    collection_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    collection = await _collection_or_404(session, collection_id)
    if collection.kind == CollectionKind.SMART:
        items = list((await session.execute(_smart_collection_statement(collection))).scalars())
    else:
        items = list(
            (
                await session.execute(
                    sa.select(MediaFile)
                    .join(
                        media_collection_items,
                        media_collection_items.c.media_file_id == MediaFile.id,
                    )
                    .where(media_collection_items.c.collection_id == collection_id)
                    .order_by(media_collection_items.c.added_at.desc(), MediaFile.id)
                )
            ).scalars()
        )
    media_ids = [item.id for item in items]
    preview_kinds = {
        AssetKind.THUMBNAIL: 0,
        AssetKind.PHOTO_PREVIEW: 1,
        AssetKind.POSTER_FRAME: 2,
        AssetKind.FILMSTRIP: 3,
    }
    previews: dict[uuid.UUID, tuple[int, Asset]] = {}
    if media_ids:
        assets = list(
            (
                await session.execute(
                    sa.select(Asset).where(
                        Asset.media_file_id.in_(media_ids),
                        Asset.kind.in_(preview_kinds),
                    )
                )
            ).scalars()
        )
        for asset in assets:
            if asset.media_file_id is None:
                continue
            priority = preview_kinds[asset.kind]
            current = previews.get(asset.media_file_id)
            if (
                current is None
                or priority < current[0]
                or (priority == current[0] and asset.created_at > current[1].created_at)
            ):
                previews[asset.media_file_id] = (priority, asset)
    collection_out = schemas.MediaCollectionOut(
        **schemas.MediaCollectionOut.model_validate(collection).model_dump(exclude={"item_count"}),
        item_count=len(items),
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="media_collection_contact_sheet_viewed",
            entity_type="media_collection",
            entity_id=str(collection.id),
            details={
                "project_id": (str(collection.project_id) if collection.project_id else None),
                "item_count": len(items),
            },
        )
    )
    await session.commit()
    return schemas.MediaContactSheetOut(
        collection=collection_out,
        items=[
            schemas.MediaContactSheetItemOut(
                media=schemas.MediaOut.model_validate(item),
                preview_asset_id=(previews[item.id][1].id if item.id in previews else None),
            )
            for item in items
        ],
    )


@router.post(
    "/media-collections/{collection_id}/items",
    response_model=schemas.MediaCollectionOut,
)
async def add_media_collection_item(
    collection_id: uuid.UUID,
    body: schemas.MediaCollectionItemIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    collection = await _collection_or_404(session, collection_id)
    if collection.kind != CollectionKind.MANUAL:
        raise HTTPException(409, "smart collection membership is query-driven")
    media = await session.get(MediaFile, body.media_file_id)
    if media is None:
        raise HTTPException(404, "media not found")
    if collection.project_id is not None and media.project_id != collection.project_id:
        raise HTTPException(409, "media is outside this project collection")
    await session.execute(
        postgresql_insert(media_collection_items)
        .values(
            collection_id=collection.id,
            media_file_id=media.id,
        )
        .on_conflict_do_nothing()
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="media_collection_item_added",
            entity_type="media_collection",
            entity_id=str(collection.id),
            details={"media_file_id": str(media.id)},
        )
    )
    await session.commit()
    count = int(
        (
            await session.execute(
                sa.select(sa.func.count(media_collection_items.c.media_file_id)).where(
                    media_collection_items.c.collection_id == collection.id
                )
            )
        ).scalar_one()
    )
    return schemas.MediaCollectionOut(
        **schemas.MediaCollectionOut.model_validate(collection).model_dump(exclude={"item_count"}),
        item_count=count,
    )


@router.delete("/media-collections/{collection_id}/items/{media_id}", status_code=204)
async def remove_media_collection_item(
    collection_id: uuid.UUID,
    media_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    collection = await _collection_or_404(session, collection_id)
    if collection.kind != CollectionKind.MANUAL:
        raise HTTPException(409, "smart collection membership is query-driven")
    await session.execute(
        sa.delete(media_collection_items).where(
            media_collection_items.c.collection_id == collection_id,
            media_collection_items.c.media_file_id == media_id,
        )
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="media_collection_item_removed",
            entity_type="media_collection",
            entity_id=str(collection.id),
            details={"media_file_id": str(media_id)},
        )
    )
    await session.commit()


@router.get("/assets/{asset_id}/download")
async def download_asset(
    asset_id: uuid.UUID,
    inline: bool = False,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
):
    """Generic asset download by id (e.g. hub exports that belong to no media file)."""
    asset = await session.get(Asset, asset_id)
    if asset is None:
        raise HTTPException(404, "asset not found")
    ext = Path(asset.uri).suffix.lstrip(".") or "bin"
    recorded_content_type = (asset.meta or {}).get("content_type")
    media_type = (
        str(recorded_content_type)
        if isinstance(recorded_content_type, str) and "/" in recorded_content_type
        else {
            "wav": "audio/wav",
            "zip": "application/zip",
            "json": "application/json",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "png": "image/png",
            "webp": "image/webp",
            "mp4": "video/mp4",
            "webm": "video/webm",
            "m3u8": "application/vnd.apple.mpegurl",
            "ts": "video/mp2t",
        }.get(ext, "application/octet-stream")
    )
    path = storage.path_for(asset.uri)
    watermark_claim = (asset.meta or {}).get("synthetic_audio")
    synthetic_declared = isinstance(watermark_claim, dict)
    filename = (
        f"{'synthetic-' if synthetic_declared else ''}"
        f"{asset.kind.value}-{str(asset.id)[:8]}.{ext}"
    )
    if not inline:
        session.add(
            AuditEvent(
                actor=actor.email,
                action="asset_downloaded",
                entity_type="asset",
                entity_id=str(asset.id),
                details={"kind": asset.kind.value, "sha256": asset.sha256},
            )
        )
        await events.emit(
            session,
            "delivery",
            action="asset_downloaded",
            asset_id=str(asset.id),
            asset_kind=asset.kind.value,
            project_id=str(asset.project_id) if asset.project_id else None,
            sha256=asset.sha256,
        )
        await session.commit()
    else:
        await session.rollback()
    return FileResponse(
        path,
        media_type=media_type,
        filename=None if inline else filename,
        headers=(
            {
                "X-Studio-Synthetic-Audio": "true",
                "X-Studio-Synthetic-Disclosure": "required",
                "X-Studio-Watermark-ID": str(watermark_claim.get("watermark_id") or ""),
            }
            if synthetic_declared
            else None
        ),
    )


@router.post("/assets/{asset_id}/verify-content-credentials")
async def verify_asset_content_credentials(
    asset_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
):
    asset = await session.get(Asset, asset_id)
    if asset is None:
        raise HTTPException(404, "asset not found")
    try:
        report = await content_credentials.verify_file(
            storage.path_for(asset.uri),
            settings=settings,
        )
    except content_credentials.ContentCredentialError as exc:
        raise HTTPException(
            422,
            {
                "code": "content_credential_invalid",
                "message": str(exc),
            },
        ) from None
    if report["output_sha256"] != asset.sha256:
        raise HTTPException(
            409,
            {
                "code": "stored_asset_digest_mismatch",
                "expected": asset.sha256,
                "actual": report["output_sha256"],
            },
        )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="content_credentials_verified",
            entity_type="asset",
            entity_id=str(asset.id),
            details={
                "active_manifest": report["active_manifest"],
                "trusted": report["trust_anchors_configured"],
                "output_sha256": report["output_sha256"],
            },
        )
    )
    await session.commit()
    return report


@router.get(
    "/assets/{asset_id}/detect-synthetic-audio",
    response_model=schemas.SyntheticAudioDetectionOut,
)
async def detect_synthetic_audio(
    asset_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
):
    """Detect Studio's in-band marker and verify its separately signed disclosure claim."""
    asset = await session.get(Asset, asset_id)
    if asset is None:
        raise HTTPException(404, "asset not found")
    source = storage.path_for(asset.uri)
    if not source.is_file():
        raise HTTPException(409, "stored asset bytes are unavailable")
    actual_sha256 = await asyncio.to_thread(sha256_file, source)
    if actual_sha256 != asset.sha256:
        raise HTTPException(
            409,
            {
                "code": "stored_asset_digest_mismatch",
                "expected": asset.sha256,
                "actual": actual_sha256,
            },
        )
    claim = (asset.meta or {}).get("synthetic_audio")
    try:
        if source.suffix.lower() == ".wav":
            report = await asyncio.to_thread(
                synthetic_audio.detect,
                source,
                secret=settings.secret_key.get_secret_value(),
                claim=claim if isinstance(claim, dict) else None,
            )
        else:
            with tempfile.TemporaryDirectory(prefix="studio-synthetic-audio-") as temporary:
                analysis_path = Path(temporary) / "analysis.wav"
                await ffmpeg.transcode_wav(source, analysis_path, 48_000, 1)
                report = await asyncio.to_thread(
                    synthetic_audio.detect,
                    analysis_path,
                    secret=settings.secret_key.get_secret_value(),
                    claim=claim if isinstance(claim, dict) else None,
                )
    except (synthetic_audio.SyntheticAudioError, RuntimeError) as exc:
        raise HTTPException(
            422,
            {
                "code": "synthetic_audio_detection_failed",
                "message": str(exc),
            },
        ) from None
    report.update(
        {
            "asset_id": asset.id,
            "asset_sha256": asset.sha256,
            "integrity_verified": True,
        }
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="synthetic_audio_detected",
            entity_type="asset",
            entity_id=str(asset.id),
            details={
                "status": report["status"],
                "signal_detected": report["signal_detected"],
                "claim_valid": report["claim_valid"],
                "watermark_id": report["watermark_id"],
                "asset_sha256": asset.sha256,
            },
        )
    )
    await session.commit()
    return report


@router.get("/media/{media_id}/audio")
async def stream_asset(
    media_id: uuid.UUID,
    kind: str = "proxy_wav",
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
):
    try:
        asset_kind = AssetKind(kind)
    except ValueError:
        raise HTTPException(400, f"unknown asset kind {kind!r}") from None
    if asset_kind not in _STREAMABLE:
        raise HTTPException(400, f"kind {kind!r} is not streamable")
    asset = await assets_svc.latest_of_kind(session, media_id, asset_kind)
    if asset is None:
        raise HTTPException(404, f"no {kind} asset for this media")
    media = await session.get(MediaFile, media_id)
    media_type, ext = _STREAMABLE[asset_kind]
    stem = Path(media.display_name).stem if media else "audio"
    path = storage.path_for(asset.uri)
    watermark_claim = (asset.meta or {}).get("synthetic_audio")
    synthetic_declared = isinstance(watermark_claim, dict)
    await session.rollback()
    return FileResponse(
        path,
        media_type=media_type,
        filename=f"{stem}.{'synthetic.' if synthetic_declared else ''}{kind}.{ext}",
        headers=(
            {
                "X-Studio-Synthetic-Audio": "true",
                "X-Studio-Synthetic-Disclosure": "required",
                "X-Studio-Watermark-ID": str(watermark_claim.get("watermark_id") or ""),
            }
            if synthetic_declared
            else None
        ),
    )
