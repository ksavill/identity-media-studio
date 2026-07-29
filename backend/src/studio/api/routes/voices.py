"""Voice profiles and replacement renders."""

import asyncio
import shutil
import tempfile
import uuid
from pathlib import Path

import sqlalchemy as sa
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from studio.api import schemas, upload_safety
from studio.api.deps import (
    AuthenticatedUser,
    get_app_settings,
    get_registry,
    get_session,
    get_storage,
    require_user,
)
from studio.core.config import Settings
from studio.db.models import (
    AssetKind,
    AuditEvent,
    CloneRender,
    JobType,
    Lane,
    MediaFile,
    Project,
    SegmentRevision,
    Speaker,
    VoiceProfile,
    VoiceProfileStatus,
    VoiceTrainingSample,
)
from studio.engines.base import EngineTask
from studio.engines.registry import EngineRegistry
from studio.jobs import queue
from studio.media import ffmpeg
from studio.rvc_native.status import runtime_status
from studio.services import assets as assets_svc
from studio.services import identities as identities_svc
from studio.services import rvc_models, speaker_hub, voice_training
from studio.storage import Storage

router = APIRouter(tags=["voices"], dependencies=[Depends(require_user)])

MIN_REFERENCE_SECONDS = 3
MAX_REFERENCE_SECONDS = 600


@router.get("/voice-profiles", response_model=list[schemas.VoiceProfileOut])
async def list_profiles(session: AsyncSession = Depends(get_session)):
    rows = (
        await session.execute(sa.select(VoiceProfile).order_by(VoiceProfile.created_at.desc()))
    ).scalars()
    return list(rows)


@router.get("/voice-profiles/{profile_id}/export", response_class=FileResponse)
async def export_voice_profile_model(
    profile_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
):
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "voice profile not found")
    destination = storage.tmp / f"rvc-export-{uuid.uuid4().hex}.zip"
    try:
        result = await rvc_models.export_model_bundle(
            session,
            storage,
            profile=profile,
            destination=destination,
        )
        session.add(
            AuditEvent(
                actor=actor.email,
                action="rvc_model_exported",
                entity_type="voice_profile",
                entity_id=str(profile.id),
                details={
                    "schema": rvc_models.EXPORT_SCHEMA,
                    "bundle_sha256": result["bundle_sha256"],
                    "size_bytes": result["size_bytes"],
                    "has_index": bool(profile.artifacts.get("rvc_index_uri")),
                },
            )
        )
        await session.commit()
        return FileResponse(
            destination,
            media_type="application/zip",
            filename=rvc_models.export_filename(profile.name),
            headers={
                "X-Studio-RVC-Bundle-Schema": rvc_models.EXPORT_SCHEMA,
                "X-Studio-Content-SHA256": result["bundle_sha256"],
            },
            background=BackgroundTask(destination.unlink, missing_ok=True),
        )
    except rvc_models.RvcModelExportError as exc:
        destination.unlink(missing_ok=True)
        raise HTTPException(409, str(exc)) from None
    except Exception:
        destination.unlink(missing_ok=True)
        raise


@router.get("/rvc/status", response_model=schemas.RvcStatusOut)
async def rvc_status():
    runtime = await asyncio.to_thread(runtime_status)
    return schemas.RvcStatusOut(
        runtime=schemas.RvcRuntimeOut(
            installed=bool(runtime["installed"]),
            kind=str(runtime["kind"]),
            runtime_version=str(runtime["runtime_version"]),
            missing=list(runtime["missing"]),
        ),
        realtime_ready=bool(runtime["installed"]),
        offline_ready=bool(runtime["installed"]),
    )


async def _stage_upload(
    upload: UploadFile,
    storage: Storage,
    settings: Settings,
    label: str,
) -> Path:
    tmp = storage.tmp / f"rvc-upload-{uuid.uuid4().hex}"
    size = 0
    try:
        out = await asyncio.to_thread(tmp.open, "wb")
        try:
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                if size > settings.upload_max_bytes:
                    raise HTTPException(413, f"{label} upload exceeds size limit")
                await asyncio.to_thread(out.write, chunk)
        finally:
            await asyncio.to_thread(out.close)
        if size == 0:
            raise HTTPException(400, f"{label} upload is empty")
        await upload_safety.scan_staged_upload(tmp, settings)
        return tmp
    except Exception:
        await asyncio.to_thread(tmp.unlink, missing_ok=True)
        raise


@router.post("/rvc/models", response_model=schemas.VoiceProfileOut, status_code=201)
async def upload_rvc_model(
    model: UploadFile = File(...),
    name: str = Form(...),
    description: str = Form(""),
    index: UploadFile | None = File(None),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
):
    if Path(model.filename or "").suffix.lower() != ".pth":
        raise HTTPException(400, "model must be an RVC inference .pth file")
    if index is not None and Path(index.filename or "").suffix.lower() != ".index":
        raise HTTPException(400, "retrieval index must be an .index file")
    if not name.strip():
        raise HTTPException(400, "profile name is required")
    model_tmp: Path | None = None
    index_tmp: Path | None = None
    try:
        model_tmp = await _stage_upload(model, storage, settings, "model")
        if index is not None:
            index_tmp = await _stage_upload(index, storage, settings, "index")
        return await rvc_models.import_uploaded_model(
            session,
            storage,
            model_path=model_tmp,
            model_filename=model.filename or "model.pth",
            index_path=index_tmp,
            index_filename=index.filename if index is not None else None,
            profile_name=name,
            description=description,
            actor=actor.email,
        )
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from None
    except FileExistsError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except IntegrityError:
        await session.rollback()
        raise HTTPException(409, "a voice profile with that name already exists") from None
    finally:
        if model_tmp is not None:
            await asyncio.to_thread(model_tmp.unlink, missing_ok=True)
        if index_tmp is not None:
            await asyncio.to_thread(index_tmp.unlink, missing_ok=True)
        await model.close()
        if index is not None:
            await index.close()


@router.post("/voice-profiles", response_model=schemas.VoiceProfileOut, status_code=201)
async def create_profile(
    body: schemas.VoiceProfileCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    profile = VoiceProfile(
        name=body.name.strip(),
        description=body.description,
    )
    session.add(profile)
    await session.flush()
    await identities_svc.create_voice_reference(session, profile, actor=actor.email)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="voice_profile_created",
            entity_type="voice_profile",
            entity_id=str(profile.id),
            details={"name": profile.name},
        )
    )
    try:
        await session.commit()
    except IntegrityError:
        raise HTTPException(409, f"voice profile {body.name!r} already exists") from None
    return profile


class FromSpeakerIn(schemas.VoiceProfileCreate):
    global_speaker_id: uuid.UUID


@router.post(
    "/voice-profiles/from-speaker", response_model=schemas.VoiceProfileOut, status_code=201
)
async def create_profile_from_speaker(
    body: FromSpeakerIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
):
    """One-click enrollment: the global speaker's best segments become the reference."""
    existing = (
        (
            await session.execute(
                sa.select(VoiceProfile).where(
                    VoiceProfile.global_speaker_id == body.global_speaker_id,
                    VoiceProfile.status != VoiceProfileStatus.DISABLED,
                )
            )
        )
        .scalars()
        .first()
    )
    if existing is not None:
        raise HTTPException(
            409,
            f"this speaker already has voice profile {existing.name!r} — "
            "train or manage it from the Voice library instead of enrolling twice",
        )
    work_dir = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="studio-promote-"))
    try:
        profile = await speaker_hub.promote_to_voice_profile(
            session,
            storage,
            global_id=body.global_speaker_id,
            name=body.name,
            description=body.description,
            work_dir=work_dir,
            actor=actor.email,
        )
        await session.commit()
        return profile
    except KeyError:
        raise HTTPException(404, "global speaker not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except IntegrityError:
        raise HTTPException(409, f"voice profile {body.name!r} already exists") from None
    finally:
        await asyncio.to_thread(shutil.rmtree, work_dir, ignore_errors=True)


@router.post("/voice-profiles/{profile_id}/reference", response_model=schemas.VoiceProfileOut)
async def upload_reference(
    profile_id: uuid.UUID,
    file: UploadFile,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
):
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "voice profile not found")
    await session.rollback()

    tmp = storage.tmp / f"voice-ref-{uuid.uuid4().hex}"
    try:
        size = 0
        out = await asyncio.to_thread(tmp.open, "wb")
        try:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > settings.upload_max_bytes:
                    raise HTTPException(413, "reference upload exceeds size limit")
                await asyncio.to_thread(out.write, chunk)
        finally:
            await asyncio.to_thread(out.close)
        await upload_safety.scan_staged_upload(tmp, settings)
        try:
            probe = await ffmpeg.probe(tmp)
        except ffmpeg.FfmpegError:
            raise HTTPException(400, "could not read audio from upload") from None
        if ffmpeg.audio_stream(probe) is None:
            raise HTTPException(400, "no audio stream in upload")
        duration = (ffmpeg.duration_ms(probe) or 0) / 1000
        if not (MIN_REFERENCE_SECONDS <= duration <= MAX_REFERENCE_SECONDS):
            raise HTTPException(
                400,
                f"reference must be {MIN_REFERENCE_SECONDS}–{MAX_REFERENCE_SECONDS}s of speech "
                f"(got {duration:.1f}s); 6–30s of clean speech works best",
            )
        # Normalize the reference to wav so VC engines get a predictable input.
        ref_wav = storage.tmp / f"voice-ref-{uuid.uuid4().hex}.wav"
        await ffmpeg.transcode_wav(tmp, ref_wav, 24_000, 1)
        try:
            asset = await assets_svc.add_asset(
                session,
                storage,
                project_id=None,
                media_file_id=None,
                kind=AssetKind.VOICE_REFERENCE,
                src=ref_wav,
                ext="wav",
                meta={"duration_seconds": round(duration, 2), "original_name": file.filename},
            )
        finally:
            await asyncio.to_thread(ref_wav.unlink, missing_ok=True)
        profile = await session.get(VoiceProfile, profile_id)
        if profile is None:
            raise HTTPException(404, "voice profile was removed during upload")
        profile.reference_asset_ids = [str(asset.id)]
        profile.status = VoiceProfileStatus.READY
        observation = await identities_svc.create_voice_reference(
            session, profile, actor=actor.email
        )
        observation.asset_id = asset.id
        session.add(
            AuditEvent(
                actor=actor.email,
                action="voice_profile_enrolled",
                entity_type="voice_profile",
                entity_id=str(profile.id),
                details={"reference_seconds": round(duration, 2)},
            )
        )
        await session.commit()
        return profile
    finally:
        await asyncio.to_thread(tmp.unlink, missing_ok=True)


class TrainIn(BaseModel):
    global_speaker_id: uuid.UUID | None = None
    params: dict = {}


class ScanIn(BaseModel):
    """Scoring options. `then_train` chains GPU training automatically when the
    auto-selected clips meet the training minimum — curation stays optional."""

    then_train: bool = False


def _training_sample_out(sample: VoiceTrainingSample) -> schemas.VoiceTrainingSampleOut:
    snapshot = dict(sample.snapshot or {})
    return schemas.VoiceTrainingSampleOut.model_validate(
        {
            **{
                column.name: getattr(sample, column.name)
                for column in VoiceTrainingSample.__table__.columns
            },
            "media_name": snapshot.get("media_name"),
            "speaker_label": snapshot.get("speaker_label"),
            "selected": voice_training.is_selected(sample),
        }
    )


@router.get(
    "/voice-profiles/{profile_id}/training-data",
    response_model=schemas.VoiceTrainingDataOut,
)
async def get_training_data(
    profile_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "voice profile not found")
    if profile.global_speaker_id is None:
        raise HTTPException(409, "voice profile has no linked speaker")
    samples, summary = await voice_training.list_training_data(session, profile.id)
    return schemas.VoiceTrainingDataOut(
        profile_id=profile.id,
        global_speaker_id=profile.global_speaker_id,
        summary=summary,
        samples=[_training_sample_out(sample) for sample in samples],
    )


@router.post(
    "/voice-profiles/{profile_id}/training-data/scan",
    response_model=schemas.JobOut,
    status_code=201,
)
async def scan_training_data(
    profile_id: uuid.UUID,
    body: ScanIn | None = None,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "voice profile not found")
    if profile.global_speaker_id is None:
        raise HTTPException(409, "voice profile has no linked speaker")
    then_train = bool(body and body.then_train)
    job = await queue.enqueue(
        session,
        type=JobType.ANALYZE_VOICE_TRAINING_DATA,
        lane=Lane.CPU,
        payload={
            "voice_profile_id": str(profile.id),
            "global_speaker_id": str(profile.global_speaker_id),
            "scorer_version": voice_training.SCORER_VERSION,
            "then_train": then_train,
            "requested_by": actor.email,
        },
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="voice_training_data_scan_requested",
            entity_type="voice_profile",
            entity_id=str(profile.id),
            details={
                "job_id": str(job.id),
                "global_speaker_id": str(profile.global_speaker_id),
                "scorer_version": voice_training.SCORER_VERSION,
                "then_train": then_train,
            },
        )
    )
    await session.commit()
    return job


@router.patch(
    "/voice-profiles/{profile_id}/training-data/{sample_id}",
    response_model=schemas.VoiceTrainingSampleOut,
)
async def curate_training_sample(
    profile_id: uuid.UUID,
    sample_id: uuid.UUID,
    body: schemas.VoiceTrainingCurationIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    sample = await session.get(VoiceTrainingSample, sample_id)
    if sample is None or sample.voice_profile_id != profile_id:
        raise HTTPException(404, "voice training sample not found")
    try:
        await voice_training.curate_sample(
            session,
            sample,
            selection=body.selection,
            note=body.note,
            actor=actor.email,
        )
    except voice_training.VoiceTrainingError as exc:
        raise HTTPException(409, str(exc)) from None
    await session.commit()
    await session.refresh(sample)
    return _training_sample_out(sample)


@router.post(
    "/voice-profiles/{profile_id}/training-data/reference",
    response_model=schemas.JobOut,
    status_code=201,
)
async def build_curated_reference(
    profile_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "voice profile not found")
    try:
        plan = await voice_training.build_plan(session, profile.id, purpose="reference")
    except voice_training.VoiceTrainingError as exc:
        raise HTTPException(409, str(exc)) from None
    job = await queue.enqueue(
        session,
        type=JobType.BUILD_VOICE_REFERENCE,
        lane=Lane.CPU,
        payload={
            "voice_profile_id": str(profile.id),
            "global_speaker_id": str(profile.global_speaker_id),
            "training_plan": plan,
        },
    )
    await session.commit()
    return job


@router.post("/voice-profiles/{profile_id}/train", response_model=schemas.JobOut, status_code=201)
async def train_profile(
    profile_id: uuid.UUID,
    body: TrainIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    """Train a per-voice RVC model from a global speaker's segments (GPU job).
    The training source defaults to the profile's linked speaker."""
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "voice profile not found")
    global_speaker_id = body.global_speaker_id or profile.global_speaker_id
    if global_speaker_id is None:
        raise HTTPException(
            400,
            "no training source: pass global_speaker_id or enroll this profile from a speaker",
        )
    if profile.global_speaker_id != global_speaker_id:
        raise HTTPException(
            409,
            "training source differs from the profile's curated speaker; create or relink the "
            "profile before training",
        )
    try:
        training_plan = await voice_training.build_plan(
            session,
            profile.id,
            purpose="training",
        )
    except voice_training.VoiceTrainingError as exc:
        raise HTTPException(409, str(exc)) from None
    job = await queue.enqueue(
        session,
        type=JobType.TRAIN_VOICE,
        lane=Lane.GPU,
        payload={
            "voice_profile_id": str(profile_id),
            "global_speaker_id": str(global_speaker_id),
            "params": body.params,
            "training_plan": training_plan,
        },
    )
    await session.commit()
    return job


@router.post("/voice-profiles/{profile_id}/enable", response_model=schemas.VoiceProfileOut)
async def enable_profile(
    profile_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    """Bring a disabled profile back: ready if it has a reference or model, else enrolling."""
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "voice profile not found")
    if profile.status != VoiceProfileStatus.DISABLED:
        return profile
    has_material = bool(profile.reference_asset_ids) or bool(profile.artifacts)
    profile.status = VoiceProfileStatus.READY if has_material else VoiceProfileStatus.ENROLLING
    session.add(
        AuditEvent(
            actor=actor.email,
            action="voice_profile_enabled",
            entity_type="voice_profile",
            entity_id=str(profile.id),
            details={"status": profile.status.value},
        )
    )
    await session.commit()
    return profile


@router.get(
    "/voice-profiles/{profile_id}/renders",
    response_model=list[schemas.RenderWithContextOut],
)
async def profile_renders(profile_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    """Every clone render that used this voice, with media/project context."""
    if await session.get(VoiceProfile, profile_id) is None:
        raise HTTPException(404, "voice profile not found")
    rows = (
        await session.execute(
            sa.select(CloneRender, MediaFile.display_name, Project.id, Project.name)
            .join(MediaFile, MediaFile.id == CloneRender.media_file_id)
            .join(Project, Project.id == MediaFile.project_id)
            .where(CloneRender.voice_profile_id == profile_id)
            .order_by(CloneRender.created_at.desc())
            .limit(50)
        )
    ).all()
    out = []
    for render, media_name, project_id, project_name in rows:
        item = schemas.RenderWithContextOut.model_validate(render)
        item.media_name = media_name
        item.project_id = project_id
        item.project_name = project_name
        out.append(item)
    return out


@router.delete("/voice-profiles/{profile_id}", response_model=schemas.VoiceProfileOut)
async def disable_profile(
    profile_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "voice profile not found")
    profile.status = VoiceProfileStatus.DISABLED
    session.add(
        AuditEvent(
            actor=actor.email,
            action="voice_profile_disabled",
            entity_type="voice_profile",
            entity_id=str(profile.id),
            details={},
        )
    )
    await session.commit()
    return profile


@router.post("/media/{media_id}/replace", response_model=schemas.RenderOut, status_code=201)
async def replace_voice(
    media_id: uuid.UUID,
    body: schemas.ReplaceRequest,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    registry: EngineRegistry = Depends(get_registry),
):
    media = await session.get(MediaFile, media_id)
    if media is None:
        raise HTTPException(404, "media not found")
    revision = (
        await session.get(SegmentRevision, media.current_revision_id)
        if media.current_revision_id is not None
        else None
    )
    if revision is None or not revision.has_diarization:
        raise HTTPException(409, "no segments — run diarization (and review) first")
    speaker = await session.get(Speaker, body.target_speaker_id)
    if speaker is None or speaker.project_id != media.project_id:
        raise HTTPException(404, "target speaker not found in this project")
    profile = await session.get(VoiceProfile, body.voice_profile_id)
    if profile is None:
        raise HTTPException(404, "voice profile not found")
    try:
        profile_engine = registry.get(profile.engine_id or "")
    except KeyError:
        profile_engine = None
    if (
        profile.status != VoiceProfileStatus.READY
        or profile_engine is None
        or profile_engine.task != EngineTask.VC
    ):
        raise HTTPException(
            409,
            "voice profile needs a trained or imported RVC model before it can be used",
        )

    render_id = uuid.uuid4()
    render = CloneRender(
        id=render_id,
        media_file_id=media.id,
        revision_id=media.current_revision_id,
        target_speaker_id=speaker.id,
        voice_profile_id=profile.id,
        params=body.params,
    )
    session.add(render)
    await session.flush()
    job = await queue.enqueue(
        session,
        type=JobType.REPLACE_VOICE,
        lane=Lane.GPU,
        payload={"render_id": str(render.id)},
        project_id=media.project_id,
        media_file_id=media.id,
    )
    render.job_id = job.id
    await session.commit()
    return render


@router.get("/media/{media_id}/renders", response_model=list[schemas.RenderOut])
async def media_renders(media_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    rows = (
        await session.execute(
            sa.select(CloneRender)
            .where(CloneRender.media_file_id == media_id)
            .order_by(CloneRender.created_at.desc())
        )
    ).scalars()
    return list(rows)


@router.get("/renders/{render_id}", response_model=schemas.RenderOut)
async def get_render(render_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    render = await session.get(CloneRender, render_id)
    if render is None:
        raise HTTPException(404, "render not found")
    return render
