"""Processing presets → jobs (PLAN.md §5.2)."""

import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_session, require_user
from studio.db.models import (
    AssetKind,
    Job,
    JobStatus,
    JobType,
    Lane,
    MediaFile,
    MediaKind,
    MediaStatus,
    Project,
    SegmentRevision,
)
from studio.jobs import queue
from studio.services import assets as assets_svc
from studio.services import pipeline as pipeline_svc
from studio.services import transcript_translation
from studio.services.transcription import job_includes_transcription

router = APIRouter(tags=["process"], dependencies=[Depends(require_user)])
PIPELINE_PRESET = "run_pipeline"
PIPELINE_JOB_TYPES = {
    JobType.SEPARATE,
    JobType.DIARIZE,
    JobType.DIARIZE_TRANSCRIBE,
    JobType.TRANSCRIBE,
}

# preset → (job type, lane, extra payload)
MEDIA_PRESETS: dict[str, tuple[JobType, Lane, dict]] = {
    "isolate": (JobType.SEPARATE, Lane.GPU, {}),
    "diarize": (JobType.DIARIZE, Lane.GPU, {}),
    "isolate_diarize": (JobType.SEPARATE, Lane.GPU, {"then": JobType.DIARIZE.value}),
    "transcribe": (JobType.TRANSCRIBE, Lane.GPU, {}),
    "diarize_transcribe": (JobType.DIARIZE_TRANSCRIBE, Lane.GPU, {}),
    "denoise_audio": (
        JobType.RESTORE_AUDIO,
        Lane.CPU,
        {"restoration_preset": "denoise"},
    ),
    "dereverb_audio": (
        JobType.RESTORE_AUDIO,
        Lane.CPU,
        {"restoration_preset": "dereverb"},
    ),
    "declip_audio": (
        JobType.RESTORE_AUDIO,
        Lane.CPU,
        {"restoration_preset": "declip"},
    ),
    "remove_audio_hum": (
        JobType.RESTORE_AUDIO,
        Lane.CPU,
        {"restoration_preset": "remove_hum"},
    ),
    "cleanup_dialogue": (
        JobType.RESTORE_AUDIO,
        Lane.CPU,
        {"restoration_preset": "dialogue_cleanup"},
    ),
    "restore_audio": (
        JobType.RESTORE_AUDIO,
        Lane.CPU,
        {"restoration_preset": "full_restoration"},
    ),
    "normalize_podcast": (
        JobType.NORMALIZE_AUDIO,
        Lane.CPU,
        {"loudness_preset": "podcast"},
    ),
    "normalize_streaming": (
        JobType.NORMALIZE_AUDIO,
        Lane.CPU,
        {"loudness_preset": "streaming"},
    ),
    "normalize_broadcast": (
        JobType.NORMALIZE_AUDIO,
        Lane.CPU,
        {"loudness_preset": "broadcast"},
    ),
    "normalize_dialogue": (
        JobType.NORMALIZE_AUDIO,
        Lane.CPU,
        {"loudness_preset": "dialogue"},
    ),
    "analyze_audio_events": (
        JobType.ANALYZE_AUDIO_EVENTS,
        Lane.GPU,
        {},
    ),
    "analyze_transcript_safety": (
        JobType.ANALYZE_TRANSCRIPT_SAFETY,
        Lane.CPU,
        {},
    ),
    "translate_transcript": (
        JobType.TRANSLATE_TRANSCRIPT,
        Lane.GPU,
        {},
    ),
    "export_speakers": (JobType.EXPORT_SPEAKERS, Lane.CPU, {}),
    "analyze_faces": (JobType.ANALYZE_PHOTO, Lane.GPU, {}),
    "analyze_video_faces": (JobType.ANALYZE_VIDEO, Lane.GPU, {}),
}


@router.post("/media/{media_id}/process", response_model=schemas.JobOut, status_code=201)
async def process_media(
    media_id: uuid.UUID,
    body: schemas.ProcessRequest,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    if body.preset != PIPELINE_PRESET and body.preset not in MEDIA_PRESETS:
        available = sorted([*MEDIA_PRESETS, PIPELINE_PRESET])
        raise HTTPException(400, f"unknown preset {body.preset!r}; media presets: {available}")
    media = await session.get(MediaFile, media_id)
    if media is None:
        raise HTTPException(404, "media not found")
    if media.status != MediaStatus.READY:
        raise HTTPException(409, f"media is {media.status.value}, not ready")
    if body.preset in {"analyze_faces", "analyze_video_faces"}:
        photo_analysis = body.preset == "analyze_faces"
        allowed_kinds = (
            {MediaKind.IMAGE} if photo_analysis else {MediaKind.VIDEO, MediaKind.COMPOUND}
        )
        if media.kind not in allowed_kinds:
            raise HTTPException(
                409,
                "face analysis requires ready photo media"
                if photo_analysis
                else "face tracking requires ready video media",
            )
        source = (
            await assets_svc.latest_of_kind(
                session,
                media.id,
                AssetKind.VIDEO_PROXY,
            )
            if not photo_analysis
            else None
        ) or await assets_svc.latest_of_kind(session, media.id, AssetKind.SOURCE)
        if source is None:
            raise HTTPException(409, "visual source or proxy is unavailable")
    if body.preset == "analyze_transcript_safety":
        revision = (
            await session.get(SegmentRevision, media.current_revision_id)
            if media.current_revision_id is not None
            else None
        )
        if revision is None or not revision.has_transcription:
            raise HTTPException(
                409,
                "transcript safety analysis requires a current transcript",
            )
        source = await assets_svc.latest_of_kind(
            session,
            media.id,
            AssetKind.TRANSCRIPT,
        )
        if (
            source is None
            or str((source.meta or {}).get("revision_id"))
            != str(revision.id)
        ):
            source = await assets_svc.latest_of_kind(
                session,
                media.id,
                AssetKind.MASTER_WAV,
            )
        if source is None:
            raise HTTPException(409, "transcript safety source is unavailable")
    if body.preset == "translate_transcript":
        try:
            transcript_translation.normalize_params(
                {
                    key: value
                    for key, value in body.params.items()
                    if key in {"source_language", "target_language"}
                }
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        revision = (
            await session.get(SegmentRevision, media.current_revision_id)
            if media.current_revision_id is not None
            else None
        )
        if revision is None or not revision.has_transcription:
            raise HTTPException(409, "translation requires a current transcript")
        source = await assets_svc.latest_of_kind(
            session,
            media.id,
            AssetKind.TRANSCRIPT,
        )
        if (
            source is None
            or str((source.meta or {}).get("revision_id"))
            != str(revision.id)
        ):
            source = await assets_svc.latest_of_kind(
                session,
                media.id,
                AssetKind.MASTER_WAV,
            )
        if source is None:
            raise HTTPException(409, "translation source is unavailable")
    if body.preset == "export_speakers":
        active_pipeline = await session.scalar(
            sa.select(
                sa.exists().where(
                    Job.media_file_id == media_id,
                    Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                    Job.type.in_(PIPELINE_JOB_TYPES),
                )
            )
        )
        revision = (
            await session.get(SegmentRevision, media.current_revision_id)
            if media.current_revision_id is not None
            else None
        )
        if revision is None or not revision.has_diarization or active_pipeline:
            raise HTTPException(
                409, "the diarization pipeline must complete before exporting speakers"
            )
    if MEDIA_PRESETS.get(body.preset, (None, None, None))[0] == JobType.RESTORE_AUDIO:
        if media.kind not in {
            MediaKind.AUDIO,
            MediaKind.VIDEO,
            MediaKind.COMPOUND,
        }:
            raise HTTPException(409, "audio restoration requires media with an audio stream")
        master = await assets_svc.latest_of_kind(
            session,
            media.id,
            AssetKind.MASTER_WAV,
        )
        if master is None:
            raise HTTPException(409, "audio restoration requires an ingested audio master")
        active_restoration = await session.scalar(
            sa.select(
                sa.exists().where(
                    Job.media_file_id == media.id,
                    Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                    Job.type == JobType.RESTORE_AUDIO,
                )
            )
        )
        if active_restoration:
            raise HTTPException(409, "audio restoration is already queued or running")
    if MEDIA_PRESETS.get(body.preset, (None, None, None))[0] == (
        JobType.ANALYZE_AUDIO_EVENTS
    ):
        if media.kind not in {
            MediaKind.AUDIO,
            MediaKind.VIDEO,
            MediaKind.COMPOUND,
        }:
            raise HTTPException(409, "audio event analysis requires media with audio")
        proxy = await assets_svc.latest_of_kind(
            session,
            media.id,
            AssetKind.PROXY_WAV,
        )
        if proxy is None:
            raise HTTPException(409, "audio event analysis requires an ingested proxy")
        active_event_analysis = await session.scalar(
            sa.select(
                sa.exists().where(
                    Job.media_file_id == media.id,
                    Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                    Job.type == JobType.ANALYZE_AUDIO_EVENTS,
                )
            )
        )
        if active_event_analysis:
            raise HTTPException(409, "audio event analysis is already queued or running")
    if MEDIA_PRESETS.get(body.preset, (None, None, None))[0] == JobType.NORMALIZE_AUDIO:
        if media.kind not in {
            MediaKind.AUDIO,
            MediaKind.VIDEO,
            MediaKind.COMPOUND,
        }:
            raise HTTPException(409, "loudness normalization requires media with audio")
        master = await assets_svc.latest_of_kind(
            session,
            media.id,
            AssetKind.MASTER_WAV,
        )
        if master is None:
            raise HTTPException(
                409,
                "loudness normalization requires an ingested audio master",
            )
        active_normalization = await session.scalar(
            sa.select(
                sa.exists().where(
                    Job.media_file_id == media.id,
                    Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                    Job.type == JobType.NORMALIZE_AUDIO,
                )
            )
        )
        if active_normalization:
            raise HTTPException(
                409,
                "loudness normalization is already queued or running",
            )
    if MEDIA_PRESETS.get(body.preset, (None, None, None))[0] == (
        JobType.ANALYZE_TRANSCRIPT_SAFETY
    ):
        active_safety_analysis = await session.scalar(
            sa.select(
                sa.exists().where(
                    Job.media_file_id == media.id,
                    Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                    Job.type == JobType.ANALYZE_TRANSCRIPT_SAFETY,
                )
            )
        )
        if active_safety_analysis:
            raise HTTPException(
                409,
                "transcript safety analysis is already queued or running",
            )
    if MEDIA_PRESETS.get(body.preset, (None, None, None))[0] == (
        JobType.TRANSLATE_TRANSCRIPT
    ):
        active_translation = await session.scalar(
            sa.select(
                sa.exists().where(
                    Job.media_file_id == media.id,
                    Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                    Job.type == JobType.TRANSLATE_TRANSCRIPT,
                )
            )
        )
        if active_translation:
            raise HTTPException(
                409,
                "a transcript translation is already queued or running",
            )

    params = dict(body.params)
    if body.preset == PIPELINE_PRESET:
        project = await session.get(Project, media.project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        job_type, lane, extra, params = await pipeline_svc.resolve_pipeline_job(
            session,
            project,
            params,
        )
    else:
        job_type, lane, extra = MEDIA_PRESETS[body.preset]

    if job_type in {JobType.ANALYZE_PHOTO, JobType.ANALYZE_VIDEO}:
        active_photo_job = await session.scalar(
            sa.select(
                sa.exists().where(
                    Job.media_file_id == media_id,
                    Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                    Job.type == job_type,
                )
            )
        )
        if active_photo_job:
            raise HTTPException(409, "visual face analysis is already queued or running")

    requested_transcription = (
        job_type in {JobType.TRANSCRIBE, JobType.DIARIZE_TRANSCRIBE}
        or extra.get("then") in {JobType.TRANSCRIBE.value, JobType.DIARIZE_TRANSCRIBE.value}
        or extra.get("then_after_analysis") == JobType.TRANSCRIBE.value
    )
    if requested_transcription:
        active_jobs = (
            (
                await session.execute(
                    sa.select(Job).where(
                        Job.media_file_id == media_id,
                        Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                        Job.type.in_(PIPELINE_JOB_TYPES),
                    )
                )
            )
            .scalars()
            .all()
        )
        if any(job_includes_transcription(job) for job in active_jobs):
            raise HTTPException(409, "transcription is already queued or running for this media")

    job = await queue.enqueue(
        session,
        type=job_type,
        lane=lane,
        payload={"media_file_id": str(media_id), "params": params, **extra},
        project_id=media.project_id,
        media_file_id=media_id,
    )
    await session.commit()
    return job


@router.post("/projects/{project_id}/process", response_model=schemas.JobOut, status_code=201)
async def process_project(
    project_id: uuid.UUID,
    body: schemas.ProcessRequest,
    session: AsyncSession = Depends(get_session),
):
    if body.preset != "match_speakers":
        raise HTTPException(400, "project presets: ['match_speakers']")
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    job = await queue.enqueue(
        session,
        type=JobType.MATCH_SPEAKERS,
        lane=Lane.GPU,
        payload={"project_id": str(project_id), "params": body.params},
        project_id=project_id,
    )
    await session.commit()
    return job
