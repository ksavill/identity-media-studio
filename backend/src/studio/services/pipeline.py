"""Resolve the first queued job for a project's media-processing pipeline."""

from collections.abc import Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.pipeline import ProjectPipelineSettings
from studio.db.models import JobType, Lane, Project
from studio.services import settings as settings_svc


async def resolve_pipeline_job(
    session: AsyncSession,
    project: Project,
    requested_params: Mapping[str, Any] | None = None,
) -> tuple[JobType, Lane, dict, dict]:
    """Apply current project/provider defaults and return the pipeline's first job."""
    params = dict(requested_params or {})
    pipeline = ProjectPipelineSettings.model_validate(
        (project.settings or {}).get("pipeline", {})
    )
    if pipeline.speaker_count is None:
        params.pop("num_speakers", None)
    else:
        params["num_speakers"] = pipeline.speaker_count
    params["detect_overlaps"] = pipeline.detect_overlaps
    params["channel_mode"] = pipeline.channel_mode
    if pipeline.language is None:
        params.pop("language", None)
    else:
        params["language"] = pipeline.language
    if pipeline.force_alignment:
        params["force_alignment"] = True
    else:
        params.pop("force_alignment", None)

    diarization_provider = (
        await settings_svc.get_setting(session, "processing.diarization_provider") or "local"
    )
    use_fused_openai = pipeline.transcribe and diarization_provider == "openai"
    job_type = (
        JobType.SEPARATE
        if pipeline.isolate_vocals
        else JobType.DIARIZE_TRANSCRIBE
        if use_fused_openai
        else JobType.DIARIZE
    )
    extra = {}
    if pipeline.isolate_vocals:
        extra["then"] = (
            JobType.DIARIZE_TRANSCRIBE.value if use_fused_openai else JobType.DIARIZE.value
        )
        if pipeline.transcribe and not use_fused_openai:
            extra["then_after_analysis"] = JobType.TRANSCRIBE.value
    elif pipeline.transcribe and not use_fused_openai:
        extra["then"] = JobType.TRANSCRIBE.value
    return job_type, Lane.GPU, extra, params
