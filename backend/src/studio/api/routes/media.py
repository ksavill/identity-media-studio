import asyncio
import hashlib
import re
import uuid
from pathlib import Path

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import get_app_settings, get_session, get_storage, require_user
from studio.core.config import Settings
from studio.db.models import Asset, AssetKind, JobType, Lane, MediaFile, Project
from studio.jobs import queue
from studio.services import assets as assets_svc
from studio.services.transcription import media_analysis_summaries
from studio.storage import LocalStorage
from studio.storage.local import sha256_file

router = APIRouter(tags=["media"], dependencies=[Depends(require_user)])

_EXT_RE = re.compile(r"^[a-z0-9]{1,10}$")
_UPLOAD_CHUNK_SIZE = 8 * 1024 * 1024
_STREAMABLE = {
    AssetKind.PROXY_WAV: ("audio/wav", "wav"),
    AssetKind.MASTER_WAV: ("audio/wav", "wav"),
    AssetKind.VOCAL_STEM: ("audio/wav", "wav"),
    AssetKind.INSTRUMENTAL_STEM: ("audio/wav", "wav"),
    AssetKind.CLONE_MIX: ("audio/wav", "wav"),
    AssetKind.EXPORT_BUNDLE: ("application/zip", "zip"),
    AssetKind.TRANSCRIPT: ("application/json", "json"),
    AssetKind.PEAKS: ("application/json", "json"),
}


def _safe_ext(filename: str | None) -> str:
    ext = Path(filename or "").suffix.lstrip(".").lower()
    return ext if _EXT_RE.match(ext) else "bin"


def _session_paths(storage: LocalStorage, upload_id: uuid.UUID) -> tuple[Path, Path]:
    stem = f"resumable-{upload_id.hex}"
    return storage.tmp / f"{stem}.json", storage.tmp / f"{stem}.part"


def _read_upload_session(storage: LocalStorage, upload_id: uuid.UUID) -> schemas.UploadSessionOut:
    metadata_path, _ = _session_paths(storage, upload_id)
    try:
        return schemas.UploadSessionOut.model_validate_json(metadata_path.read_text("utf-8"))
    except (OSError, ValueError):
        raise HTTPException(404, "upload session not found") from None


def _write_upload_session(storage: LocalStorage, upload: schemas.UploadSessionOut) -> None:
    metadata_path, _ = _session_paths(storage, upload.id)
    replacement = metadata_path.with_suffix(".json.tmp")
    replacement.write_text(upload.model_dump_json(), "utf-8")
    replacement.replace(metadata_path)


def _write_chunk_at(path: Path, offset: int, payload: bytes) -> None:
    with path.open("r+b") as out:
        out.seek(offset)
        out.write(payload)


@router.post(
    "/projects/{project_id}/media", response_model=schemas.MediaOut, status_code=201
)
async def upload_media(
    project_id: uuid.UUID,
    file: UploadFile,
    keep_video: bool = Form(False),
    session: AsyncSession = Depends(get_session),
    storage: LocalStorage = Depends(get_storage),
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

        media = MediaFile(
            project_id=project_id,
            display_name=Path(file.filename or "upload").name[:400],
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
    rows = list((
        await session.execute(
            sa.select(MediaFile)
            .where(MediaFile.project_id == project_id)
            .order_by(MediaFile.created_at.desc())
        )
    ).scalars())
    summaries = await media_analysis_summaries(session, [media.id for media in rows])
    return [
        schemas.MediaOut(
            **(
                schemas.MediaOut.model_validate(media).model_dump()
                | summaries.get(media.id, {})
            )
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
    storage: LocalStorage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
):
    if await session.get(Project, project_id) is None:
        raise HTTPException(404, "project not found")
    if body.size_bytes > settings.upload_max_bytes:
        limit_gib = settings.upload_max_bytes / (1024**3)
        raise HTTPException(413, f"upload exceeds the configured {limit_gib:g} GiB limit")
    upload_id = uuid.uuid4()
    upload = schemas.UploadSessionOut(
        id=upload_id,
        project_id=project_id,
        uploaded_bytes=0,
        chunk_size=_UPLOAD_CHUNK_SIZE,
        **body.model_dump(),
    )
    metadata_path, part_path = _session_paths(storage, upload_id)
    await asyncio.to_thread(part_path.touch, exist_ok=False)
    try:
        await asyncio.to_thread(_write_upload_session, storage, upload)
    except Exception:
        await asyncio.to_thread(part_path.unlink, missing_ok=True)
        await asyncio.to_thread(metadata_path.unlink, missing_ok=True)
        raise
    return upload


@router.get("/media/uploads/{upload_id}", response_model=schemas.UploadSessionOut)
async def get_upload_session(
    upload_id: uuid.UUID,
    storage: LocalStorage = Depends(get_storage),
):
    return await asyncio.to_thread(_read_upload_session, storage, upload_id)


@router.put("/media/uploads/{upload_id}", response_model=schemas.UploadSessionOut)
async def append_upload_chunk(
    upload_id: uuid.UUID,
    request: Request,
    offset: int = Query(ge=0),
    storage: LocalStorage = Depends(get_storage),
):
    upload = await asyncio.to_thread(_read_upload_session, storage, upload_id)
    if offset != upload.uploaded_bytes:
        raise HTTPException(409, f"upload offset is {upload.uploaded_bytes}, not {offset}")
    _, part_path = _session_paths(storage, upload_id)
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
    await asyncio.to_thread(_write_upload_session, storage, upload)
    return upload


@router.post(
    "/media/uploads/{upload_id}/complete",
    response_model=schemas.MediaOut,
    status_code=201,
)
async def complete_upload_session(
    upload_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: LocalStorage = Depends(get_storage),
):
    upload = await asyncio.to_thread(_read_upload_session, storage, upload_id)
    metadata_path, part_path = _session_paths(storage, upload_id)
    if upload.uploaded_bytes != upload.size_bytes or part_path.stat().st_size != upload.size_bytes:
        raise HTTPException(409, "upload is not complete")
    if await session.get(Project, upload.project_id) is None:
        raise HTTPException(404, "project not found")
    await session.rollback()

    sha = await asyncio.to_thread(sha256_file, part_path)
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

    media = MediaFile(
        project_id=upload.project_id,
        display_name=Path(upload.display_name).name[:400],
        sha256=sha,
        size_bytes=upload.size_bytes,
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
        },
        known_sha256=sha,
    )
    await queue.enqueue(
        session,
        type=JobType.INGEST,
        lane=Lane.CPU,
        payload={"media_file_id": str(media.id), "keep_video": upload.keep_video},
        project_id=upload.project_id,
        media_file_id=media.id,
    )
    await session.commit()
    await asyncio.to_thread(metadata_path.unlink, missing_ok=True)
    await asyncio.to_thread(part_path.unlink, missing_ok=True)
    return media


@router.delete("/media/uploads/{upload_id}", status_code=204)
async def cancel_upload_session(
    upload_id: uuid.UUID,
    storage: LocalStorage = Depends(get_storage),
):
    metadata_path, part_path = _session_paths(storage, upload_id)
    if not metadata_path.exists():
        raise HTTPException(404, "upload session not found")
    await asyncio.to_thread(metadata_path.unlink, missing_ok=True)
    await asyncio.to_thread(part_path.unlink, missing_ok=True)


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
    summary = (await media_analysis_summaries(session, [media.id])).get(media.id, {})
    return schemas.MediaDetailOut(
        **(schemas.MediaOut.model_validate(media).model_dump() | summary),
        assets=[schemas.AssetOut.model_validate(a) for a in assets],
    )


@router.delete("/media/{media_id}", status_code=204)
async def delete_media(media_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    media = await session.get(MediaFile, media_id)
    if media is None:
        raise HTTPException(404, "media not found")
    await session.delete(media)
    await session.commit()


@router.get("/assets/{asset_id}/download")
async def download_asset(
    asset_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: LocalStorage = Depends(get_storage),
):
    """Generic asset download by id (e.g. hub exports that belong to no media file)."""
    asset = await session.get(Asset, asset_id)
    if asset is None:
        raise HTTPException(404, "asset not found")
    ext = Path(asset.uri).suffix.lstrip(".") or "bin"
    media_type = {
        "wav": "audio/wav",
        "zip": "application/zip",
        "json": "application/json",
    }.get(ext, "application/octet-stream")
    path = storage.path_for(asset.uri)
    filename = f"{asset.kind.value}-{str(asset.id)[:8]}.{ext}"
    await session.rollback()
    return FileResponse(
        path,
        media_type=media_type,
        filename=filename,
    )


@router.get("/media/{media_id}/audio")
async def stream_asset(
    media_id: uuid.UUID,
    kind: str = "proxy_wav",
    session: AsyncSession = Depends(get_session),
    storage: LocalStorage = Depends(get_storage),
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
    await session.rollback()
    return FileResponse(
        path,
        media_type=media_type,
        filename=f"{stem}.{kind}.{ext}",
    )
