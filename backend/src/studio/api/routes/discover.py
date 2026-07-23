"""Project stats + cross-project search (the V3 'comforts': overview and findability)."""

import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api.deps import get_session, require_user
from studio.db.models import (
    CloneRender,
    GlobalSpeaker,
    Job,
    JobStatus,
    MediaFile,
    MediaStatus,
    Project,
    Segment,
    SegmentRevision,
    Speaker,
    VoiceProfile,
    VoiceProfileStatus,
)

router = APIRouter(tags=["discover"], dependencies=[Depends(require_user)])


@router.get("/workspace/overview")
async def workspace_overview(session: AsyncSession = Depends(get_session)):
    """The landing page in one call: per-project stats plus what needs attention."""
    projects = (
        (await session.execute(sa.select(Project).order_by(Project.created_at.desc())))
        .scalars()
        .all()
    )

    media_rows = (
        await session.execute(
            sa.select(
                MediaFile.project_id,
                sa.func.count(MediaFile.id),
                sa.func.count(MediaFile.id).filter(MediaFile.status == MediaStatus.READY),
                sa.func.coalesce(sa.func.sum(MediaFile.duration_ms), 0),
                sa.func.max(MediaFile.created_at),
            ).group_by(MediaFile.project_id)
        )
    ).all()
    media_by_project = {r[0]: r for r in media_rows}

    speaker_rows = (
        await session.execute(
            sa.select(
                MediaFile.project_id,
                sa.func.count(sa.distinct(Speaker.id)),
                sa.func.count(sa.distinct(Speaker.id)).filter(
                    Speaker.global_speaker_id.is_(None)
                ),
            )
            .join(SegmentRevision, SegmentRevision.id == MediaFile.current_revision_id)
            .join(Segment, Segment.revision_id == SegmentRevision.id)
            .join(Speaker, Speaker.id == Segment.speaker_id)
            .where(SegmentRevision.has_diarization.is_(True))
            .group_by(MediaFile.project_id)
        )
    ).all()
    speakers_by_project = {r[0]: r for r in speaker_rows}

    job_rows = (
        await session.execute(
            sa.select(Job.status, sa.func.count(Job.id))
            .where(
                Job.status.in_([JobStatus.FAILED, JobStatus.RUNNING, JobStatus.QUEUED]),
                sa.or_(Job.status != JobStatus.FAILED, Job.resolved_at.is_(None)),
            )
            .group_by(Job.status)
        )
    ).all()
    jobs = {status.value if hasattr(status, "value") else str(status): int(n) for status, n in job_rows}

    enrolling = (
        (
            await session.execute(
                sa.select(VoiceProfile)
                .where(VoiceProfile.status == VoiceProfileStatus.ENROLLING)
                .order_by(VoiceProfile.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    ready_profiles = (
        await session.execute(
            sa.select(sa.func.count(VoiceProfile.id)).where(
                VoiceProfile.status == VoiceProfileStatus.READY
            )
        )
    ).scalar_one()
    global_speakers = (
        await session.execute(sa.select(sa.func.count(GlobalSpeaker.id)))
    ).scalar_one()

    project_items = []
    total_unmatched = 0
    for p in projects:
        media = media_by_project.get(p.id)
        speakers = speakers_by_project.get(p.id)
        unmatched = int(speakers[2]) if speakers else 0
        total_unmatched += unmatched
        project_items.append(
            {
                "id": str(p.id),
                "name": p.name,
                "description": p.description,
                "created_at": p.created_at.isoformat(),
                "media_count": int(media[1]) if media else 0,
                "ready_count": int(media[2]) if media else 0,
                "total_duration_ms": int(media[3]) if media else 0,
                "last_media_at": media[4].isoformat() if media and media[4] else None,
                "speaker_count": int(speakers[1]) if speakers else 0,
                "unmatched_speakers": unmatched,
            }
        )

    return {
        "projects": project_items,
        "attention": {
            "failed_jobs": jobs.get("failed", 0),
            "running_jobs": jobs.get("running", 0) + jobs.get("queued", 0),
            "unmatched_speakers": total_unmatched,
            "enrolling_profiles": [{"id": str(v.id), "name": v.name} for v in enrolling],
            "global_speakers": int(global_speakers),
            "ready_profiles": int(ready_profiles),
        },
    }


@router.get("/projects/{project_id}/stats")
async def project_stats(project_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")

    media_row = (
        await session.execute(
            sa.select(
                sa.func.count(MediaFile.id),
                sa.func.count(MediaFile.id).filter(MediaFile.status == MediaStatus.READY),
                sa.func.coalesce(sa.func.sum(MediaFile.duration_ms), 0),
            ).where(MediaFile.project_id == project_id)
        )
    ).one()
    segment_count = (
        await session.execute(
            sa.select(sa.func.count(Segment.id))
            .join(SegmentRevision, SegmentRevision.id == Segment.revision_id)
            .join(MediaFile, MediaFile.current_revision_id == SegmentRevision.id)
            .where(
                MediaFile.project_id == project_id,
                SegmentRevision.has_diarization.is_(True),
            )
        )
    ).scalar_one()
    speaker_count = (
        await session.execute(
            sa.select(sa.func.count(sa.distinct(Segment.speaker_id)))
            .join(SegmentRevision, SegmentRevision.id == Segment.revision_id)
            .join(MediaFile, MediaFile.current_revision_id == SegmentRevision.id)
            .where(
                MediaFile.project_id == project_id,
                SegmentRevision.has_diarization.is_(True),
            )
        )
    ).scalar_one()
    render_count = (
        await session.execute(
            sa.select(sa.func.count(CloneRender.id))
            .join(MediaFile, MediaFile.id == CloneRender.media_file_id)
            .where(MediaFile.project_id == project_id)
        )
    ).scalar_one()
    failed_jobs = (
        await session.execute(
            sa.select(sa.func.count(Job.id)).where(
                Job.project_id == project_id,
                Job.status == JobStatus.FAILED,
                Job.resolved_at.is_(None),
            )
        )
    ).scalar_one()

    return {
        "media_count": int(media_row[0]),
        "ready_count": int(media_row[1]),
        "total_duration_ms": int(media_row[2]),
        "segment_count": int(segment_count),
        "speaker_count": int(speaker_count),
        "render_count": int(render_count),
        "failed_jobs": int(failed_jobs),
    }


@router.get("/search")
async def search(
    q: str = Query(min_length=2, max_length=200),
    project_id: uuid.UUID | None = None,
    session: AsyncSession = Depends(get_session),
):
    """Search media names, transcript text, speakers, voices and projects. Up to 40 hits."""
    pattern = f"%{q}%"
    results: list[dict] = []

    if project_id is None:
        for pid, pname, pdesc in (
            await session.execute(
                sa.select(Project.id, Project.name, Project.description)
                .where(sa.or_(Project.name.ilike(pattern), Project.description.ilike(pattern)))
                .limit(5)
            )
        ).all():
            results.append(
                {"kind": "project", "project_id": str(pid), "project_name": pname, "snippet": pdesc or ""}
            )
        for gid, gname, gnotes, gsecs in (
            await session.execute(
                sa.select(
                    GlobalSpeaker.id,
                    GlobalSpeaker.name,
                    GlobalSpeaker.notes,
                    GlobalSpeaker.sample_seconds,
                )
                .where(
                    sa.or_(GlobalSpeaker.name.ilike(pattern), GlobalSpeaker.notes.ilike(pattern))
                )
                .limit(5)
            )
        ).all():
            results.append(
                {
                    "kind": "speaker",
                    "global_speaker_id": str(gid),
                    "speaker_name": gname,
                    "snippet": gnotes or f"{gsecs:.0f}s of speech evidence",
                }
            )
        for vid, vname, vstatus in (
            await session.execute(
                sa.select(VoiceProfile.id, VoiceProfile.name, VoiceProfile.status)
                .where(
                    sa.or_(
                        VoiceProfile.name.ilike(pattern), VoiceProfile.description.ilike(pattern)
                    )
                )
                .limit(5)
            )
        ).all():
            results.append(
                {
                    "kind": "voice",
                    "voice_profile_id": str(vid),
                    "voice_name": vname,
                    "snippet": f"voice profile · {vstatus}",
                }
            )
    else:
        for sid, slabel, snotes in (
            await session.execute(
                sa.select(Speaker.id, Speaker.label, Speaker.notes)
                .where(
                    Speaker.project_id == project_id,
                    sa.or_(Speaker.label.ilike(pattern), Speaker.notes.ilike(pattern)),
                )
                .limit(5)
            )
        ).all():
            results.append(
                {
                    "kind": "project_speaker",
                    "speaker_id": str(sid),
                    "project_id": str(project_id),
                    "speaker_name": slabel,
                    "snippet": snotes or "",
                }
            )

    name_stmt = (
        sa.select(MediaFile.id, MediaFile.display_name, Project.id, Project.name)
        .join(Project, Project.id == MediaFile.project_id)
        .where(MediaFile.display_name.ilike(pattern))
        .limit(10)
    )
    if project_id:
        name_stmt = name_stmt.where(MediaFile.project_id == project_id)
    for mid, mname, pid, pname in (await session.execute(name_stmt)).all():
        results.append(
            {
                "media_file_id": str(mid),
                "media_name": mname,
                "project_id": str(pid),
                "project_name": pname,
                "kind": "name",
                "snippet": mname,
                "start_ms": None,
            }
        )

    text_stmt = (
        sa.select(
            MediaFile.id,
            MediaFile.display_name,
            Project.id,
            Project.name,
            Segment.text,
            Segment.start_ms,
            Speaker.label,
        )
        .join(MediaFile, MediaFile.current_revision_id == Segment.revision_id)
        .join(Project, Project.id == MediaFile.project_id)
        .outerjoin(Speaker, Speaker.id == Segment.speaker_id)
        .where(Segment.text.ilike(pattern))
        .order_by(MediaFile.id, Segment.start_ms)
        .limit(25)
    )
    if project_id:
        text_stmt = text_stmt.where(MediaFile.project_id == project_id)
    for mid, mname, pid, pname, text, start_ms, label in (await session.execute(text_stmt)).all():
        lowered = (text or "").lower()
        idx = lowered.find(q.lower())
        snippet = (text or "")[max(0, idx - 40) : idx + len(q) + 60] if idx >= 0 else (text or "")[:100]
        results.append(
            {
                "media_file_id": str(mid),
                "media_name": mname,
                "project_id": str(pid),
                "project_name": pname,
                "kind": "text",
                "snippet": f"[{label or '?'}] …{snippet}…",
                "start_ms": start_ms,
            }
        )
    return results[:40]
