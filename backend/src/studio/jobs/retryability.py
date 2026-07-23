"""Live dependency checks for manual job retries."""

import uuid
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings
from studio.db.models import (
    Asset,
    AssetKind,
    CloneRender,
    GlobalSpeaker,
    Job,
    JobStatus,
    JobType,
    MediaFile,
    Project,
    Segment,
    Speaker,
    VoiceLabRender,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.base import EngineTask
from studio.engines.registry import EngineRegistry
from studio.services import settings as settings_svc
from studio.services.engine_select import select_engine
from studio.storage import Storage


@dataclass(frozen=True)
class RetryAvailability:
    can_retry: bool
    reason: str | None = None


def _unavailable(reason: str) -> RetryAvailability:
    return RetryAvailability(False, reason)


async def _latest_asset(
    session: AsyncSession,
    media_id: uuid.UUID,
    kinds: tuple[AssetKind, ...],
) -> Asset | None:
    return (
        await session.execute(
            sa.select(Asset)
            .where(Asset.media_file_id == media_id, Asset.kind.in_(kinds))
            .order_by(Asset.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


def _uri_exists(storage: Storage, uri: str | None) -> bool:
    if not uri:
        return False
    try:
        return storage.exists(uri)
    except (OSError, ValueError):
        return False


def _stored(storage: Storage, asset: Asset | None) -> bool:
    return asset is not None and _uri_exists(storage, asset.uri)


async def _engine_reason(
    session: AsyncSession,
    registry: EngineRegistry,
    settings: Settings,
    task: EngineTask,
    requested_id: str | None,
) -> str | None:
    try:
        await select_engine(session, registry, task, settings, requested_id)
    except (KeyError, RuntimeError, ValueError) as exc:
        return f"The required {task.value} engine is unavailable: {exc}"
    return None


async def retry_availability(
    job: Job,
    session: AsyncSession,
    storage: Storage,
    registry: EngineRegistry,
    settings: Settings,
) -> RetryAvailability:
    if job.status != JobStatus.FAILED:
        return _unavailable("Only failed jobs can be retried.")
    if job.resolved_at is not None:
        return _unavailable("This failure has already been resolved.")

    payload = job.payload or {}
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}

    if job.type == JobType.INGEST:
        media = (
            await session.get(MediaFile, job.media_file_id) if job.media_file_id else None
        )
        source = (
            await _latest_asset(session, media.id, (AssetKind.SOURCE,)) if media else None
        )
        if not media or not _stored(storage, source):
            return _unavailable("The uploaded source file is missing. Re-upload the media.")

    elif job.type == JobType.SEPARATE:
        master = (
            await _latest_asset(session, job.media_file_id, (AssetKind.MASTER_WAV,))
            if job.media_file_id
            else None
        )
        if not _stored(storage, master):
            return _unavailable("The ingested master audio is missing. Re-ingest the media.")
        reason = await _engine_reason(
            session, registry, settings, EngineTask.SEPARATION, params.get("engine")
        )
        if reason:
            return _unavailable(reason)

    elif job.type in {JobType.DIARIZE, JobType.DIARIZE_TRANSCRIBE, JobType.TRANSCRIBE}:
        proxy = (
            await _latest_asset(session, job.media_file_id, (AssetKind.PROXY_WAV,))
            if job.media_file_id
            else None
        )
        if not _stored(storage, proxy):
            return _unavailable("The analysis audio is missing. Re-ingest the media.")
        task = {
            JobType.DIARIZE: EngineTask.DIARIZATION,
            JobType.DIARIZE_TRANSCRIBE: EngineTask.DIARIZE_TRANSCRIBE,
            JobType.TRANSCRIBE: EngineTask.ASR,
        }[job.type]
        reason = await _engine_reason(session, registry, settings, task, params.get("engine"))
        if reason:
            return _unavailable(reason)

    elif job.type == JobType.MATCH_SPEAKERS:
        if job.project_id is None or await session.get(Project, job.project_id) is None:
            return _unavailable("The target project no longer exists.")
        reason = await _engine_reason(
            session, registry, settings, EngineTask.EMBEDDING, params.get("engine")
        )
        if reason:
            return _unavailable(reason)

    elif job.type == JobType.EXPORT_SPEAKERS:
        if job.media_file_id is not None:
            master = await _latest_asset(
                session, job.media_file_id, (AssetKind.MASTER_WAV, AssetKind.VOCAL_STEM)
            )
            if not _stored(storage, master):
                return _unavailable("The audio required for this export is missing.")
        elif payload.get("global_speaker_id"):
            try:
                global_id = uuid.UUID(str(payload["global_speaker_id"]))
            except ValueError:
                return _unavailable("The job contains an invalid global speaker reference.")
            if await session.get(GlobalSpeaker, global_id) is None:
                return _unavailable("The global speaker no longer exists.")

    elif job.type == JobType.TRAIN_VOICE:
        try:
            profile_id = uuid.UUID(str(payload.get("voice_profile_id")))
            global_id = uuid.UUID(str(payload.get("global_speaker_id")))
        except ValueError:
            return _unavailable("The training job has invalid profile or speaker references.")
        profile = await session.get(VoiceProfile, profile_id)
        global_speaker = await session.get(GlobalSpeaker, global_id)
        if profile is None or global_speaker is None:
            return _unavailable("The voice profile or training speaker no longer exists.")
        usable_ms = await session.scalar(
            sa.select(sa.func.coalesce(sa.func.sum(Segment.end_ms - Segment.start_ms), 0))
            .join(Speaker, Speaker.id == Segment.speaker_id)
            .join(MediaFile, MediaFile.current_revision_id == Segment.revision_id)
            .where(
                Speaker.global_speaker_id == global_id,
                Segment.end_ms - Segment.start_ms >= 1500,
            )
        )
        if int(usable_ms or 0) < 20_000:
            return _unavailable("This speaker has less than 20 seconds of usable current speech.")

    elif job.type == JobType.REPLACE_VOICE:
        try:
            render_id = uuid.UUID(str(payload.get("render_id")))
        except ValueError:
            return _unavailable("The job has an invalid voice-render reference.")
        render = await session.get(CloneRender, render_id)
        if render is None:
            return _unavailable("The voice render no longer exists.")
        profile = await session.get(VoiceProfile, render.voice_profile_id)
        if profile is None or profile.status != VoiceProfileStatus.READY:
            return _unavailable("The target voice profile is unavailable or not ready.")
        requested_engine = render.engine_id or (render.params or {}).get("engine") or profile.engine_id
        if not requested_engine:
            return _unavailable(
                "This legacy voice profile has no trained model. Train or import a model first."
            )
        model_uri = (profile.artifacts or {}).get("rvc_model_uri")
        if not _uri_exists(storage, str(model_uri) if model_uri else None):
            return _unavailable("The trained voice model is missing. Train or import it again.")
        reason = await _engine_reason(
            session, registry, settings, EngineTask.VC, str(requested_engine)
        )
        if reason:
            return _unavailable(reason)
        source = await _latest_asset(
            session, render.media_file_id, (AssetKind.VOCAL_STEM, AssetKind.MASTER_WAV)
        )
        if not _stored(storage, source):
            return _unavailable("The source audio for this render is missing.")

    elif job.type == JobType.VOICE_LAB:
        script = payload.get("script")
        if isinstance(script, str) and script.startswith("[redacted"):
            return _unavailable(
                "The script was removed after dispatch. Start a new script render from Voice Lab."
            )
        try:
            render_id = uuid.UUID(str(payload.get("render_id")))
        except ValueError:
            return _unavailable("The job has an invalid Voice Lab render reference.")
        render = await session.get(VoiceLabRender, render_id)
        if render is None:
            return _unavailable("The Voice Lab render no longer exists.")
        profile = await session.get(VoiceProfile, render.voice_profile_id)
        if profile is None or profile.status != VoiceProfileStatus.READY or not profile.engine_id:
            return _unavailable("The target voice profile is unavailable or lacks a trained model.")
        model_uri = (profile.artifacts or {}).get("rvc_model_uri")
        if not _uri_exists(storage, str(model_uri) if model_uri else None):
            return _unavailable("The trained voice model is missing. Train or import it again.")
        reason = await _engine_reason(
            session, registry, settings, EngineTask.VC, profile.engine_id
        )
        if reason:
            return _unavailable(reason)
        if render.source_asset_id:
            source = await session.get(Asset, render.source_asset_id)
            if not _stored(storage, source):
                return _unavailable("The Voice Lab source audio is missing.")
        if script:
            secrets = await settings_svc.resolve_secrets(session, settings)
            if not secrets.get("openai_api_key"):
                return _unavailable("Configure an OpenAI API key before retrying this script render.")

    return RetryAvailability(True)
