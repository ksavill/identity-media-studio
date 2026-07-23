"""Simple whole-file and script-to-RVC Voice Lab workflow."""

import asyncio
import hashlib
import re
import uuid
from pathlib import Path

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import get_app_settings, get_registry, get_session, get_storage, require_user
from studio.core.config import Settings
from studio.db.models import (
    Asset,
    AssetKind,
    Job,
    JobType,
    Lane,
    VoiceLabMode,
    VoiceLabRender,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.base import EngineTask
from studio.engines.registry import EngineRegistry
from studio.jobs import queue
from studio.rvc_native.status import is_installed
from studio.services import assets as assets_svc
from studio.services import openai_speech
from studio.services import settings as settings_svc
from studio.storage import LocalStorage

router = APIRouter(
    prefix="/voice-lab", tags=["voice-lab"], dependencies=[Depends(require_user)]
)

_EXT_RE = re.compile(r"^[a-z0-9]{1,10}$")


def _safe_ext(filename: str | None) -> str:
    ext = Path(filename or "").suffix.lstrip(".").lower()
    return ext if _EXT_RE.match(ext) else "bin"


def _render_out(render: VoiceLabRender, job: Job | None) -> schemas.VoiceLabRenderOut:
    result = schemas.VoiceLabRenderOut.model_validate(render)
    result.job = schemas.JobOut.model_validate(job) if job is not None else None
    return result


async def _ready_profile(
    session: AsyncSession, registry: EngineRegistry, profile_id: uuid.UUID
) -> VoiceProfile:
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "target voice profile not found")
    try:
        profile_engine = registry.get(profile.engine_id or "")
    except KeyError:
        profile_engine = None
    if (
        profile.status != VoiceProfileStatus.READY
        or profile_engine is None
        or profile_engine.task != EngineTask.VC
    ):
        raise HTTPException(409, "target voice profile needs a trained or imported RVC model")
    return profile


@router.get("/status", response_model=schemas.VoiceLabStatusOut)
async def voice_lab_status(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    secrets = await settings_svc.resolve_secrets(session, settings)
    ready_profiles = await session.scalar(
        sa.select(sa.func.count())
        .select_from(VoiceProfile)
        .where(
            VoiceProfile.status == VoiceProfileStatus.READY,
            VoiceProfile.engine_id.in_(("rvc-native", "rvc-applio")),
        )
    )
    await session.rollback()
    return schemas.VoiceLabStatusOut(
        openai_configured=bool(secrets.get("openai_api_key")),
        rvc_runtime_installed=await asyncio.to_thread(is_installed),
        ready_rvc_profiles=int(ready_profiles or 0),
        tts_model=openai_speech.DEFAULT_MODEL,
        tts_voices=list(openai_speech.VOICES),
    )


def _voice_preview_cache(settings: Settings) -> Path:
    return settings.data_dir / "cache" / "openai-voice-previews"


def _require_openai_voice(voice: str) -> None:
    if voice not in openai_speech.VOICES:
        raise HTTPException(404, f"OpenAI performance voice {voice!r} not found")


@router.post("/voices/{voice}/preview", response_model=schemas.VoiceLabVoicePreviewOut)
async def create_voice_preview(
    voice: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    _require_openai_voice(voice)
    secrets = await settings_svc.resolve_secrets(session, settings)
    api_key = secrets.get("openai_api_key")
    if not api_key:
        raise HTTPException(
            409, "OpenAI API key is not configured; add it in Settings or .env"
        )
    await session.rollback()
    try:
        _, cached = await openai_speech.ensure_voice_preview(
            api_key=api_key,
            voice=voice,
            cache_root=_voice_preview_cache(settings),
        )
    except openai_speech.OpenAiSpeechError as exc:
        raise HTTPException(502, str(exc)) from None
    return schemas.VoiceLabVoicePreviewOut(
        voice=voice,
        model=openai_speech.DEFAULT_MODEL,
        revision=openai_speech.VOICE_PREVIEW_REVISION,
        cached=cached,
    )


@router.get("/voices/{voice}/preview")
async def voice_preview_audio(
    voice: str,
    settings: Settings = Depends(get_app_settings),
):
    _require_openai_voice(voice)
    preview = openai_speech.voice_preview_path(_voice_preview_cache(settings), voice)
    if not await asyncio.to_thread(preview.is_file):
        raise HTTPException(404, "voice preview has not been generated yet")
    return FileResponse(
        preview,
        media_type="audio/wav",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


@router.post("/renders/upload", response_model=schemas.VoiceLabRenderOut, status_code=201)
async def create_upload_render(
    file: UploadFile,
    voice_profile_id: uuid.UUID = Form(...),
    isolate_vocals: bool = Form(False),
    pitch_shift_semitones: int = Form(0, ge=-24, le=24),
    session: AsyncSession = Depends(get_session),
    storage: LocalStorage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
    registry: EngineRegistry = Depends(get_registry),
):
    profile = await _ready_profile(session, registry, voice_profile_id)
    profile_id = profile.id
    await session.rollback()
    tmp = storage.tmp / f"voice-lab-upload-{uuid.uuid4().hex}"
    size = 0
    digest = hashlib.sha256()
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
        source = await assets_svc.add_asset(
            session,
            storage,
            project_id=None,
            media_file_id=None,
            kind=AssetKind.VOICE_LAB_SOURCE,
            src=tmp,
            ext=_safe_ext(file.filename),
            meta={
                "original_name": Path(file.filename or "upload").name[:400],
                "upload_sha256": sha,
            },
            known_sha256=sha,
        )
        render = VoiceLabRender(
            mode=VoiceLabMode.UPLOAD,
            display_name=Path(file.filename or "Voice Lab upload").name[:400],
            voice_profile_id=profile_id,
            source_asset_id=source.id,
            params={
                "isolate_vocals": isolate_vocals,
                "f0_method": "rmvpe",
                "pitch_shift_semitones": pitch_shift_semitones,
            },
        )
        session.add(render)
        await session.flush()
        job = await queue.enqueue(
            session,
            type=JobType.VOICE_LAB,
            lane=Lane.GPU,
            payload={"render_id": str(render.id)},
        )
        render.job_id = job.id
        await session.commit()
        return _render_out(render, job)
    finally:
        await asyncio.to_thread(tmp.unlink, missing_ok=True)


@router.post("/renders/script", response_model=schemas.VoiceLabRenderOut, status_code=201)
async def create_script_render(
    body: schemas.VoiceLabScriptIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
    registry: EngineRegistry = Depends(get_registry),
):
    profile = await _ready_profile(session, registry, body.voice_profile_id)
    if body.voice not in openai_speech.VOICES:
        raise HTTPException(400, f"unsupported OpenAI voice {body.voice!r}")
    secrets = await settings_svc.resolve_secrets(session, settings)
    if not secrets.get("openai_api_key"):
        raise HTTPException(
            409, "OpenAI API key is not configured; add it in Settings or .env"
        )
    text = body.text.strip()
    render = VoiceLabRender(
        mode=VoiceLabMode.SCRIPT,
        display_name=(text[:72] + ("..." if len(text) > 72 else "")),
        voice_profile_id=profile.id,
        params={
            "f0_method": "rmvpe",
            "pitch_shift_semitones": body.pitch_shift_semitones,
            "tts": {
                "model": openai_speech.DEFAULT_MODEL,
                "voice": body.voice,
                "instructions": body.instructions.strip(),
            },
            "script_length": len(text),
        },
    )
    session.add(render)
    await session.flush()
    job = await queue.enqueue(
        session,
        type=JobType.VOICE_LAB,
        lane=Lane.GPU,
        payload={"render_id": str(render.id), "script": text},
    )
    render.job_id = job.id
    await session.commit()
    return _render_out(render, job)


@router.get("/renders", response_model=list[schemas.VoiceLabRenderOut])
async def list_renders(limit: int = 50, session: AsyncSession = Depends(get_session)):
    rows = (
        await session.execute(
            sa.select(VoiceLabRender, Job)
            .outerjoin(Job, Job.id == VoiceLabRender.job_id)
            .order_by(VoiceLabRender.created_at.desc())
            .limit(min(max(limit, 1), 200))
        )
    ).all()
    return [_render_out(render, job) for render, job in rows]


@router.get("/renders/{render_id}", response_model=schemas.VoiceLabRenderOut)
async def get_render(render_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    row = (
        await session.execute(
            sa.select(VoiceLabRender, Job)
            .outerjoin(Job, Job.id == VoiceLabRender.job_id)
            .where(VoiceLabRender.id == render_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Voice Lab render not found")
    return _render_out(*row)


@router.get("/renders/{render_id}/audio")
async def render_audio(
    render_id: uuid.UUID,
    kind: str = "output",
    download: bool = False,
    session: AsyncSession = Depends(get_session),
    storage: LocalStorage = Depends(get_storage),
):
    render = await session.get(VoiceLabRender, render_id)
    if render is None:
        raise HTTPException(404, "Voice Lab render not found")
    asset_id = render.source_asset_id if kind == "source" else render.output_asset_id
    if kind not in ("source", "output"):
        raise HTTPException(400, "kind must be 'source' or 'output'")
    if asset_id is None:
        raise HTTPException(404, f"Voice Lab {kind} audio is not ready")
    asset = await session.get(Asset, asset_id)
    if asset is None:
        raise HTTPException(404, f"Voice Lab {kind} asset not found")
    ext = Path(asset.uri).suffix.lstrip(".") or "wav"
    media_type = {
        "wav": "audio/wav",
        "mp3": "audio/mpeg",
        "m4a": "audio/mp4",
        "mp4": "audio/mp4",
        "flac": "audio/flac",
        "ogg": "audio/ogg",
    }.get(ext, "application/octet-stream")
    filename = None
    if download:
        stem = Path(render.display_name).stem[:120] or "voice-lab"
        filename = f"{stem}-{kind}.{ext}"
    path = storage.path_for(asset.uri)
    await session.rollback()
    return FileResponse(path, media_type=media_type, filename=filename)
