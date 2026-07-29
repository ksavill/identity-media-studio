"""Human-reviewed transcript safety evidence and redaction."""

import json
import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    get_session,
    get_storage,
    require_user,
)
from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    Job,
    JobStatus,
    JobType,
    Lane,
    MediaFile,
)
from studio.jobs import queue
from studio.services import assets as assets_svc
from studio.services import transcript_safety
from studio.storage import Storage

router = APIRouter(
    tags=["transcript-safety"],
    dependencies=[Depends(require_user)],
)
_MAX_ANALYSIS_BYTES = 10 * 1024 * 1024


def _read_analysis(storage: Storage, asset: Asset) -> dict:
    path = storage.path_for(asset.uri)
    if path.stat().st_size > _MAX_ANALYSIS_BYTES:
        raise HTTPException(413, "transcript safety analysis exceeds the review limit")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(409, "transcript safety analysis is unreadable") from None
    if not isinstance(value, dict) or value.get("schema") != transcript_safety.SCHEMA:
        raise HTTPException(409, "transcript safety analysis schema is invalid")
    return value


async def _current_analysis(
    session: AsyncSession,
    media: MediaFile,
    analysis_id: uuid.UUID | None = None,
) -> Asset | None:
    if analysis_id is not None:
        asset = await session.get(Asset, analysis_id)
    else:
        asset = await assets_svc.latest_of_kind(
            session,
            media.id,
            AssetKind.TRANSCRIPT_SAFETY_ANALYSIS,
        )
    if (
        asset is None
        or asset.media_file_id != media.id
        or asset.kind != AssetKind.TRANSCRIPT_SAFETY_ANALYSIS
        or str((asset.meta or {}).get("revision_id"))
        != str(media.current_revision_id)
    ):
        return None
    return asset


@router.get("/media/{media_id}/transcript-safety")
async def current_transcript_safety(
    media_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
):
    media = await session.get(MediaFile, media_id)
    if media is None:
        raise HTTPException(404, "media not found")
    asset = await _current_analysis(session, media)
    if asset is None:
        raise HTTPException(404, "no current transcript safety analysis")
    session.add(
        AuditEvent(
            actor=actor.email,
            action="transcript_safety_review_opened",
            entity_type="asset",
            entity_id=str(asset.id),
            details={
                "media_file_id": str(media.id),
                "revision_id": str(media.current_revision_id),
                "finding_count": (asset.meta or {}).get("finding_count", 0),
            },
        )
    )
    await session.commit()
    return _read_analysis(storage, asset)


@router.post(
    "/media/{media_id}/transcript-redactions",
    response_model=schemas.JobOut,
    status_code=201,
)
async def create_transcript_redaction(
    media_id: uuid.UUID,
    body: schemas.TranscriptRedactionIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
):
    media = await session.get(MediaFile, media_id)
    if media is None or media.current_revision_id is None:
        raise HTTPException(404, "media transcript not found")
    analysis_asset = await _current_analysis(
        session,
        media,
        body.analysis_asset_id,
    )
    if analysis_asset is None:
        raise HTTPException(
            409,
            "analysis is stale or does not belong to the current transcript",
        )
    analysis = _read_analysis(storage, analysis_asset)
    findings = list(analysis.get("findings") or [])
    available_ids = {str(finding.get("id")) for finding in findings}
    selected_ids = set(body.finding_ids)
    if not selected_ids <= available_ids:
        raise HTTPException(422, "selected findings are unavailable")
    remaining = available_ids - selected_ids
    if remaining and not body.allow_remaining_findings:
        raise HTTPException(
            422,
            "unselected findings remain; select all or explicitly acknowledge them",
        )
    source_id = (analysis_asset.meta or {}).get("source_asset_id")
    try:
        source = await session.get(Asset, uuid.UUID(str(source_id)))
    except (TypeError, ValueError):
        source = None
    if (
        source is None
        or source.media_file_id != media.id
        or source.sha256 != (analysis_asset.meta or {}).get("source_sha256")
    ):
        raise HTTPException(409, "analysis source evidence is unavailable")
    active = await session.scalar(
        sa.select(
            sa.exists().where(
                Job.media_file_id == media.id,
                Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                Job.type == JobType.REDACT_TRANSCRIPT,
            )
        )
    )
    if active:
        raise HTTPException(409, "a transcript redaction is already queued or running")
    job = await queue.enqueue(
        session,
        type=JobType.REDACT_TRANSCRIPT,
        lane=Lane.CPU,
        payload={
            "media_file_id": str(media.id),
            "analysis_asset_id": str(analysis_asset.id),
            "finding_ids": body.finding_ids,
            "replacement_style": body.replacement_style,
            "allow_remaining_findings": body.allow_remaining_findings,
            "redact_metadata": body.redact_metadata,
            "reviewed_by": actor.email,
            "reason": body.reason.strip(),
        },
        project_id=media.project_id,
        media_file_id=media.id,
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="transcript_redaction_review_submitted",
            entity_type="job",
            entity_id=str(job.id),
            details={
                "analysis_asset_id": str(analysis_asset.id),
                "selected_finding_count": len(body.finding_ids),
                "remaining_finding_count": len(remaining),
                "replacement_style": body.replacement_style,
            },
        )
    )
    await session.commit()
    return job
