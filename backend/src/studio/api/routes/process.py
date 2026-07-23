"""Processing presets → jobs (PLAN.md §5.2)."""

import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import get_session, require_user
from studio.db.models import (
    Job,
    JobStatus,
    JobType,
    Lane,
    MediaFile,
    MediaStatus,
    Project,
    SegmentRevision,
)
from studio.jobs import queue
from studio.services import settings as settings_svc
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
    "export_speakers": (JobType.EXPORT_SPEAKERS, Lane.CPU, {}),
}


@router.post("/media/{media_id}/process", response_model=schemas.JobOut, status_code=201)
async def process_media(
    media_id: uuid.UUID,
    body: schemas.ProcessRequest,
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

    params = dict(body.params)
    if body.preset == PIPELINE_PRESET:
        project = await session.get(Project, media.project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        pipeline = schemas.ProjectPipelineSettings.model_validate(
            (project.settings or {}).get("pipeline", {})
        )
        if pipeline.speaker_count is None:
            params.pop("num_speakers", None)
        else:
            params["num_speakers"] = pipeline.speaker_count
        if pipeline.language is None:
            params.pop("language", None)
        else:
            params["language"] = pipeline.language

        diarization_provider = (
            await settings_svc.get_setting(session, "processing.diarization_provider") or "local"
        )
        use_fused_openai = pipeline.transcribe and diarization_provider == "openai"
        job_type = (
            JobType.SEPARATE
            if pipeline.isolate_vocals
            else JobType.DIARIZE_TRANSCRIBE if use_fused_openai else JobType.DIARIZE
        )
        lane = Lane.GPU
        extra = {}
        if pipeline.isolate_vocals:
            extra["then"] = (
                JobType.DIARIZE_TRANSCRIBE.value if use_fused_openai else JobType.DIARIZE.value
            )
            if pipeline.transcribe and not use_fused_openai:
                extra["then_after_analysis"] = JobType.TRANSCRIBE.value
        elif pipeline.transcribe and not use_fused_openai:
            extra["then"] = JobType.TRANSCRIBE.value
    else:
        job_type, lane, extra = MEDIA_PRESETS[body.preset]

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
