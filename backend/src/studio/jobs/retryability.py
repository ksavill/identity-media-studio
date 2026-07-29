"""Live dependency checks for manual job retries."""

import asyncio
import uuid
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings
from studio.db.models import (
    Asset,
    AssetKind,
    CloneRender,
    DubbingRender,
    FaceReplacementRequest,
    GlobalSpeaker,
    IdentityObservation,
    IdentityReference,
    Job,
    JobStatus,
    JobType,
    MediaFile,
    Project,
    VoiceLabRender,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.base import EngineTask
from studio.engines.registry import EngineRegistry
from studio.services import settings as settings_svc
from studio.services import voice_model_evaluations as voice_evaluation_svc
from studio.services import voice_training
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


async def _uri_exists(storage: Storage, uri: str | None) -> bool:
    if not uri:
        return False
    try:
        return await asyncio.to_thread(storage.exists, uri)
    except (OSError, ValueError):
        return False


async def _stored(storage: Storage, asset: Asset | None) -> bool:
    return asset is not None and await _uri_exists(storage, asset.uri)


async def _engine_reason(
    session: AsyncSession,
    registry: EngineRegistry,
    settings: Settings,
    task: EngineTask,
    requested_id: str | None,
) -> str | None:
    try:
        await select_engine(session, registry, task, settings, requested_id, persist=False)
    except (KeyError, RuntimeError, ValueError) as exc:
        return f"The required {task.value} engine is unavailable: {exc}"
    return None


async def retry_availability(
    job: Job,
    session: AsyncSession,
    storage: Storage,
    registry: EngineRegistry,
    settings: Settings,
    *,
    verify_content: bool = True,
) -> RetryAvailability:
    if job.status != JobStatus.FAILED:
        return _unavailable("Only failed jobs can be retried.")
    if job.resolved_at is not None:
        return _unavailable("This failure has already been resolved.")

    payload = job.payload or {}
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}

    if job.type == JobType.INGEST:
        media = await session.get(MediaFile, job.media_file_id) if job.media_file_id else None
        source = await _latest_asset(session, media.id, (AssetKind.SOURCE,)) if media else None
        if not media or not await _stored(storage, source):
            return _unavailable("The uploaded source file is missing. Re-upload the media.")

    elif job.type == JobType.ANALYZE_PHOTO:
        source = (
            await _latest_asset(
                session,
                job.media_file_id,
                (AssetKind.PHOTO_PREVIEW, AssetKind.SOURCE),
            )
            if job.media_file_id
            else None
        )
        if not await _stored(storage, source):
            return _unavailable("The photo source or preview is missing. Re-ingest the photo.")
        reason = await _engine_reason(
            session,
            registry,
            settings,
            EngineTask.DETECTION,
            params.get("engine"),
        )
        if reason:
            return _unavailable(reason)

    elif job.type == JobType.REDACT_PHOTO:
        source = (
            await _latest_asset(session, job.media_file_id, (AssetKind.SOURCE,))
            if job.media_file_id
            else None
        )
        if not await _stored(storage, source):
            return _unavailable("The original photo is missing. Re-ingest the photo.")
        observation_ids = [uuid.UUID(str(value)) for value in payload.get("observation_ids") or []]
        if not observation_ids:
            return _unavailable("The redaction has no selected face observations.")

    elif job.type == JobType.ANALYZE_VIDEO:
        source = (
            await _latest_asset(
                session,
                job.media_file_id,
                (AssetKind.VIDEO_PROXY, AssetKind.SOURCE),
            )
            if job.media_file_id
            else None
        )
        if not await _stored(storage, source):
            return _unavailable("The video source or proxy is missing. Re-ingest the video.")
        reason = await _engine_reason(
            session,
            registry,
            settings,
            EngineTask.TRACKING,
            params.get("engine"),
        )
        if reason:
            return _unavailable(reason)

    elif job.type == JobType.RENDER_SEQUENCE:
        asset_ids = [
            uuid.UUID(str(value)) for value in (payload.get("resolved_assets") or {}).values()
        ]
        if not asset_ids:
            return _unavailable("The timeline revision has no resolved source assets.")
        assets = list(
            (await session.execute(sa.select(Asset).where(Asset.id.in_(asset_ids)))).scalars()
        )
        stored_assets = await asyncio.gather(*(_stored(storage, asset) for asset in assets))
        if len(assets) != len(set(asset_ids)) or not all(stored_assets):
            return _unavailable("One or more timeline source assets are missing.")

    elif job.type == JobType.FACE_REPLACEMENT:
        request_id = payload.get("face_replacement_request_id")
        request = (
            await session.get(FaceReplacementRequest, uuid.UUID(str(request_id)))
            if request_id
            else None
        )
        reference = (
            await session.get(IdentityReference, request.target_reference_id) if request else None
        )
        target_observation = (
            await session.get(IdentityObservation, reference.observation_id) if reference else None
        )
        source = await session.get(Asset, request.source_asset_id) if request else None
        target = (
            await session.get(Asset, target_observation.asset_id)
            if target_observation and target_observation.asset_id
            else None
        )
        if (
            not request
            or not await _stored(storage, source)
            or not await _stored(storage, target)
        ):
            return _unavailable("Face replacement source or target evidence is missing.")
        reason = await _engine_reason(
            session,
            registry,
            settings,
            EngineTask.REPLACEMENT,
            payload.get("engine"),
        )
        if reason:
            return _unavailable(reason)

    elif job.type == JobType.REDACT_VIDEO:
        source = (
            await _latest_asset(
                session,
                job.media_file_id,
                (AssetKind.VIDEO_PROXY, AssetKind.SOURCE),
            )
            if job.media_file_id
            else None
        )
        if not await _stored(storage, source):
            return _unavailable("The video source or proxy is missing.")
        if not payload.get("observation_ids"):
            return _unavailable("The redaction has no selected face tracks.")

    elif job.type == JobType.SEPARATE:
        master = (
            await _latest_asset(session, job.media_file_id, (AssetKind.MASTER_WAV,))
            if job.media_file_id
            else None
        )
        if not await _stored(storage, master):
            return _unavailable("The ingested master audio is missing. Re-ingest the media.")
        reason = await _engine_reason(
            session, registry, settings, EngineTask.SEPARATION, params.get("engine")
        )
        if reason:
            return _unavailable(reason)

    elif job.type == JobType.RESTORE_AUDIO:
        requested_input = params.get("input_asset_id")
        if requested_input:
            try:
                source = await session.get(Asset, uuid.UUID(str(requested_input)))
            except ValueError:
                source = None
            if source is not None and (
                source.media_file_id != job.media_file_id
                or source.kind not in {AssetKind.MASTER_WAV, AssetKind.RESTORED_AUDIO}
            ):
                source = None
        else:
            source = (
                await _latest_asset(
                    session,
                    job.media_file_id,
                    (AssetKind.MASTER_WAV,),
                )
                if job.media_file_id
                else None
            )
        if not await _stored(storage, source):
            return _unavailable(
                "The restoration input is missing. Re-ingest or choose a stored input."
            )
        reason = await _engine_reason(
            session,
            registry,
            settings,
            EngineTask.RESTORATION,
            params.get("engine"),
        )
        if reason:
            return _unavailable(reason)

    elif job.type == JobType.ANALYZE_AUDIO_EVENTS:
        source = (
            await _latest_asset(
                session,
                job.media_file_id,
                (AssetKind.PROXY_WAV,),
            )
            if job.media_file_id
            else None
        )
        if not await _stored(storage, source):
            return _unavailable("The analysis proxy is missing. Re-ingest the media.")
        reason = await _engine_reason(
            session,
            registry,
            settings,
            EngineTask.AUDIO_EVENTS,
            params.get("engine"),
        )
        if reason:
            return _unavailable(reason)

    elif job.type == JobType.NORMALIZE_AUDIO:
        requested_input = params.get("input_asset_id")
        if requested_input:
            try:
                source = await session.get(Asset, uuid.UUID(str(requested_input)))
            except ValueError:
                source = None
            if source is not None and (
                source.media_file_id != job.media_file_id
                or source.kind
                not in {
                    AssetKind.MASTER_WAV,
                    AssetKind.RESTORED_AUDIO,
                    AssetKind.NORMALIZED_AUDIO,
                }
            ):
                source = None
        else:
            source = (
                await _latest_asset(
                    session,
                    job.media_file_id,
                    (AssetKind.MASTER_WAV,),
                )
                if job.media_file_id
                else None
            )
        if not await _stored(storage, source):
            return _unavailable(
                "The loudness input is missing. Re-ingest or choose a stored input."
            )

    elif job.type == JobType.ANALYZE_TRANSCRIPT_SAFETY:
        media = await session.get(MediaFile, job.media_file_id) if job.media_file_id else None
        if media is None or media.current_revision_id is None:
            return _unavailable("The current transcript is missing.")
        source = await _latest_asset(
            session,
            media.id,
            (AssetKind.TRANSCRIPT, AssetKind.MASTER_WAV),
        )
        if not await _stored(storage, source):
            return _unavailable("The transcript safety source is missing.")
        reason = await _engine_reason(
            session,
            registry,
            settings,
            EngineTask.TRANSCRIPT_SAFETY,
            params.get("engine"),
        )
        if reason:
            return _unavailable(reason)

    elif job.type == JobType.REDACT_TRANSCRIPT:
        try:
            analysis_id = uuid.UUID(str(payload.get("analysis_asset_id")))
        except ValueError:
            analysis_id = None
        analysis = await session.get(Asset, analysis_id) if analysis_id else None
        if (
            analysis is None
            or analysis.media_file_id != job.media_file_id
            or analysis.kind != AssetKind.TRANSCRIPT_SAFETY_ANALYSIS
            or not await _stored(storage, analysis)
        ):
            return _unavailable("The reviewed transcript safety analysis is missing.")
        if not payload.get("finding_ids") or not str(payload.get("reason") or "").strip():
            return _unavailable("The attributed redaction review is incomplete.")

    elif job.type == JobType.TRANSLATE_TRANSCRIPT:
        media = await session.get(MediaFile, job.media_file_id) if job.media_file_id else None
        if media is None or media.current_revision_id is None:
            return _unavailable("The current transcript is missing.")
        source = await _latest_asset(
            session,
            media.id,
            (AssetKind.TRANSCRIPT, AssetKind.MASTER_WAV),
        )
        if not await _stored(storage, source):
            return _unavailable("The transcript translation source is missing.")
        reason = await _engine_reason(
            session,
            registry,
            settings,
            EngineTask.TRANSLATION,
            params.get("engine"),
        )
        if reason:
            return _unavailable(reason)

    elif job.type in {JobType.DIARIZE, JobType.DIARIZE_TRANSCRIBE, JobType.TRANSCRIBE}:
        proxy = (
            await _latest_asset(session, job.media_file_id, (AssetKind.PROXY_WAV,))
            if job.media_file_id
            else None
        )
        if not await _stored(storage, proxy):
            return _unavailable("The analysis audio is missing. Re-ingest the media.")
        task = {
            JobType.DIARIZE: EngineTask.DIARIZATION,
            JobType.DIARIZE_TRANSCRIBE: EngineTask.DIARIZE_TRANSCRIBE,
            JobType.TRANSCRIBE: EngineTask.ASR,
        }[job.type]
        reason = await _engine_reason(session, registry, settings, task, params.get("engine"))
        if reason:
            return _unavailable(reason)
        if (
            job.type in {JobType.DIARIZE_TRANSCRIBE, JobType.TRANSCRIBE}
            and params.get("force_alignment") is True
        ):
            reason = await _engine_reason(
                session,
                registry,
                settings,
                EngineTask.ALIGNMENT,
                params.get("alignment_engine"),
            )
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

    elif job.type == JobType.INDEX_SEMANTIC_SEARCH:
        project = await session.get(Project, job.project_id) if job.project_id else None
        if project is None:
            return _unavailable("The semantic-index project no longer exists.")
        reason = await _engine_reason(
            session,
            registry,
            settings,
            EngineTask.SEMANTIC_EMBEDDING,
            params.get("engine"),
        )
        if reason:
            return _unavailable(reason)

    elif job.type == JobType.EXPORT_SPEAKERS:
        if job.media_file_id is not None:
            master = await _latest_asset(
                session, job.media_file_id, (AssetKind.MASTER_WAV, AssetKind.VOCAL_STEM)
            )
            if not await _stored(storage, master):
                return _unavailable("The audio required for this export is missing.")
        elif payload.get("global_speaker_id"):
            try:
                global_id = uuid.UUID(str(payload["global_speaker_id"]))
            except ValueError:
                return _unavailable("The job contains an invalid global speaker reference.")
            if await session.get(GlobalSpeaker, global_id) is None:
                return _unavailable("The global speaker no longer exists.")

    elif job.type == JobType.ANALYZE_VOICE_TRAINING_DATA:
        try:
            profile_id = uuid.UUID(str(payload.get("voice_profile_id")))
            global_id = uuid.UUID(str(payload.get("global_speaker_id")))
        except ValueError:
            return _unavailable("The scoring job has invalid profile or speaker references.")
        profile = await session.get(VoiceProfile, profile_id)
        global_speaker = await session.get(GlobalSpeaker, global_id)
        if (
            profile is None
            or global_speaker is None
            or profile.global_speaker_id != global_speaker.id
        ):
            return _unavailable("The voice profile or linked training speaker changed.")

    elif job.type in {JobType.TRAIN_VOICE, JobType.BUILD_VOICE_REFERENCE}:
        try:
            profile_id = uuid.UUID(str(payload.get("voice_profile_id")))
            global_id = uuid.UUID(str(payload.get("global_speaker_id")))
        except ValueError:
            return _unavailable("The training job has invalid profile or speaker references.")
        profile = await session.get(VoiceProfile, profile_id)
        global_speaker = await session.get(GlobalSpeaker, global_id)
        if (
            profile is None
            or global_speaker is None
            or profile.global_speaker_id != global_speaker.id
        ):
            return _unavailable("The voice profile or training speaker no longer exists.")
        plan = payload.get("training_plan")
        if not isinstance(plan, dict):
            return _unavailable("This legacy training job has no frozen curation plan.")
        try:
            await voice_training.validate_plan(
                session,
                storage,
                plan,
                purpose="training" if job.type == JobType.TRAIN_VOICE else "reference",
                verify_content=verify_content,
                resolve_paths=verify_content,
            )
        except voice_training.VoiceTrainingError as exc:
            return _unavailable(str(exc))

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
        requested_engine = (
            render.engine_id or (render.params or {}).get("engine") or profile.engine_id
        )
        if not requested_engine:
            return _unavailable(
                "This legacy voice profile has no trained model. Train or import a model first."
            )
        model_uri = (profile.artifacts or {}).get("rvc_model_uri")
        if not await _uri_exists(storage, str(model_uri) if model_uri else None):
            return _unavailable("The trained voice model is missing. Train or import it again.")
        reason = await _engine_reason(
            session, registry, settings, EngineTask.VC, str(requested_engine)
        )
        if reason:
            return _unavailable(reason)
        source = await _latest_asset(
            session, render.media_file_id, (AssetKind.VOCAL_STEM, AssetKind.MASTER_WAV)
        )
        if not await _stored(storage, source):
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
        evaluation = dict((render.params or {}).get("voice_model_evaluation") or {})
        if evaluation:
            reference_text = payload.get("evaluation_reference_text")
            quality_context = dict(evaluation.get("quality_context") or {})
            if quality_context.get("reference_text_sha256") and (
                not isinstance(reference_text, str) or reference_text.startswith("[redacted")
            ):
                return _unavailable(
                    "The reference transcript was removed after dispatch. "
                    "Start a new voice-model evaluation."
                )
            try:
                evaluation_engine = registry.get(profile.engine_id)
                await voice_evaluation_svc.validate_model_snapshot(
                    session,
                    profile,
                    dict(evaluation.get("model_snapshot") or {}),
                    engine_version=evaluation_engine.version,
                )
            except (KeyError, voice_evaluation_svc.VoiceModelEvaluationError) as exc:
                return _unavailable(str(exc))
        model_uri = (profile.artifacts or {}).get("rvc_model_uri")
        if not await _uri_exists(storage, str(model_uri) if model_uri else None):
            return _unavailable("The trained voice model is missing. Train or import it again.")
        reason = await _engine_reason(session, registry, settings, EngineTask.VC, profile.engine_id)
        if reason:
            return _unavailable(reason)
        if render.source_asset_id:
            source = await session.get(Asset, render.source_asset_id)
            if not await _stored(storage, source):
                return _unavailable("The Voice Lab source audio is missing.")
        if script:
            secrets = await settings_svc.resolve_secrets(session, settings)
            if not secrets.get("openai_api_key"):
                return _unavailable(
                    "Configure an OpenAI API key before retrying this script render."
                )

    elif job.type == JobType.DUB_MEDIA:
        try:
            render_id = uuid.UUID(str(payload.get("dubbing_render_id")))
        except ValueError:
            return _unavailable("The job has an invalid dubbing-render reference.")
        render = await session.get(DubbingRender, render_id)
        if render is None:
            return _unavailable("The dubbing render no longer exists.")
        translation = await session.get(Asset, render.translation_asset_id)
        if not await _stored(storage, translation):
            return _unavailable("The aligned translation is missing.")
        for assignment in render.voice_assignments:
            try:
                profile_id = uuid.UUID(str(assignment["voice_profile_id"]))
            except (KeyError, ValueError):
                return _unavailable("The dubbing render has an invalid voice assignment.")
            profile = await session.get(VoiceProfile, profile_id)
            if (
                profile is None
                or profile.status != VoiceProfileStatus.READY
                or not profile.engine_id
            ):
                return _unavailable("A voice profile is unavailable or not ready.")
            reason = await _engine_reason(
                session,
                registry,
                settings,
                EngineTask.VC,
                profile.engine_id,
            )
            if reason:
                return _unavailable(reason)
        reason = await _engine_reason(
            session,
            registry,
            settings,
            EngineTask.TTS,
            (render.params or {}).get("tts_engine"),
        )
        if reason:
            return _unavailable(reason)

    return RetryAvailability(True)
