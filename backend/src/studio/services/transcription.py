"""Current-revision transcription availability for media list/detail surfaces."""

import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import Job, JobStatus, JobType, MediaFile, Segment, SegmentRevision

_JOB_TYPES = {
    JobType.SEPARATE,
    JobType.DIARIZE,
    JobType.DIARIZE_TRANSCRIBE,
    JobType.TRANSCRIBE,
}


def job_includes_transcription(job: Job) -> bool:
    if job.type in {JobType.TRANSCRIBE, JobType.DIARIZE_TRANSCRIBE}:
        return True
    if job.type == JobType.DIARIZE:
        return job.payload.get("then") == JobType.TRANSCRIBE.value
    if job.type == JobType.SEPARATE:
        return (
            job.payload.get("then") == JobType.DIARIZE_TRANSCRIBE.value
            or job.payload.get("then_after_analysis") == JobType.TRANSCRIBE.value
        )
    return False


async def media_analysis_summaries(
    session: AsyncSession, media_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict]:
    if not media_ids:
        return {}

    revision_rows = (
        await session.execute(
            sa.select(
                MediaFile.id.label("media_id"),
                SegmentRevision.id.label("revision_id"),
                SegmentRevision.has_diarization,
                SegmentRevision.transcription_mode,
                sa.func.count(Segment.id).label("segment_count"),
                sa.func.count(Segment.id)
                .filter(sa.func.nullif(sa.func.btrim(Segment.text), "").is_not(None))
                .label("text_segment_count"),
            )
            .outerjoin(SegmentRevision, SegmentRevision.id == MediaFile.current_revision_id)
            .outerjoin(Segment, Segment.revision_id == SegmentRevision.id)
            .where(MediaFile.id.in_(media_ids))
            .group_by(
                MediaFile.id,
                SegmentRevision.id,
                SegmentRevision.has_diarization,
                SegmentRevision.transcription_mode,
            )
        )
    ).all()

    jobs = (
        (
            await session.execute(
                sa.select(Job)
                .where(Job.media_file_id.in_(media_ids), Job.type.in_(_JOB_TYPES))
                .order_by(Job.queued_at.desc())
            )
        )
        .scalars()
        .all()
    )
    latest_jobs: dict[uuid.UUID, Job] = {}
    for job in jobs:
        if (
            job.media_file_id is not None
            and job.media_file_id not in latest_jobs
            and job_includes_transcription(job)
        ):
            latest_jobs[job.media_file_id] = job

    summaries: dict[uuid.UUID, dict] = {}
    for row in revision_rows:
        segment_count = int(row.segment_count or 0)
        text_count = int(row.text_segment_count or 0)
        if text_count == 0:
            status = "none"
        elif text_count < segment_count:
            status = "partial"
        else:
            status = "complete"

        latest = latest_jobs.get(row.media_id)
        error = None
        if latest is not None and latest.status in {JobStatus.QUEUED, JobStatus.RUNNING}:
            status = latest.status.value
        elif latest is not None and latest.status == JobStatus.FAILED:
            error = latest.error
            if text_count == 0:
                status = "failed"

        summaries[row.media_id] = {
            "has_diarization": bool(row.has_diarization),
            "transcription": {
                "status": status,
                "mode": row.transcription_mode if text_count else None,
                "segment_count": segment_count,
                "text_segment_count": text_count,
                "revision_id": row.revision_id,
                "latest_job_id": latest.id if latest else None,
                "error": error,
            },
        }
    return summaries
