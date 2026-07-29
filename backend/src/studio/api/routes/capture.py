"""Browser recording and meeting/podcast capture sessions."""

import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_session, require_user
from studio.db.models import (
    AuditEvent,
    CaptureKind,
    CaptureSession,
    CaptureStatus,
    Project,
)
from studio.services import capture_sessions as capture_svc

router = APIRouter(tags=["capture"], dependencies=[Depends(require_user)])


@router.post(
    "/projects/{project_id}/capture-sessions",
    response_model=schemas.CaptureSessionOut,
    status_code=201,
)
async def create_capture_session(
    project_id: uuid.UUID,
    body: schemas.CaptureSessionCreate,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_user),
):
    if await session.get(Project, project_id) is None:
        raise HTTPException(404, "project not found")
    capture = CaptureSession(
        project_id=project_id,
        title=body.title.strip(),
        kind=CaptureKind(body.kind),
        status=CaptureStatus.DRAFT,
        participants=[
            participant.model_dump(mode="json") for participant in body.participants
        ],
        sources=body.sources.model_dump(mode="json"),
        capture_settings=body.capture_settings.model_dump(mode="json"),
        client_info=body.client_info,
        stats={
            "schema": "identity-media-studio.browser-capture.v1",
            "chunk_count": 0,
            "recorded_bytes": 0,
            "duration_ms": 0,
        },
        created_by=actor.email,
    )
    session.add(capture)
    await session.flush()
    session.add(
        AuditEvent(
            actor=actor.email,
            action="capture_session_created",
            entity_type="capture_session",
            entity_id=str(capture.id),
            details={
                "project_id": str(project_id),
                "kind": capture.kind.value,
                "sources": capture.sources,
                "participant_count": len(capture.participants),
            },
        )
    )
    await events.emit(
        session,
        "capture",
        capture_session_id=str(capture.id),
        project_id=str(project_id),
        status=capture.status.value,
        version=capture.version,
    )
    await session.commit()
    await session.refresh(capture)
    return capture


@router.get(
    "/projects/{project_id}/capture-sessions",
    response_model=list[schemas.CaptureSessionOut],
)
async def list_capture_sessions(
    project_id: uuid.UUID,
    status: CaptureStatus | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
):
    if await session.get(Project, project_id) is None:
        raise HTTPException(404, "project not found")
    query = sa.select(CaptureSession).where(CaptureSession.project_id == project_id)
    if status is not None:
        query = query.where(CaptureSession.status == status)
    return list(
        (
            await session.execute(
                query.order_by(CaptureSession.created_at.desc()).limit(limit)
            )
        ).scalars()
    )


@router.get(
    "/capture-sessions/{capture_id}",
    response_model=schemas.CaptureSessionOut,
)
async def get_capture_session(
    capture_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    capture = await session.get(CaptureSession, capture_id)
    if capture is None:
        raise HTTPException(404, "capture session not found")
    return capture


@router.post(
    "/capture-sessions/{capture_id}/events",
    response_model=schemas.CaptureSessionOut,
)
async def capture_session_event(
    capture_id: uuid.UUID,
    body: schemas.CaptureSessionEventIn,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_user),
):
    capture = await session.get(CaptureSession, capture_id, with_for_update=True)
    if capture is None:
        raise HTTPException(404, "capture session not found")
    try:
        await capture_svc.apply_event(
            session,
            capture,
            event=body.event,
            expected_version=body.expected_version,
            actor=actor.email,
            values=body.model_dump(
                exclude={"event", "expected_version"},
                exclude_none=True,
            ),
        )
    except capture_svc.CaptureSessionError as exc:
        await session.rollback()
        raise HTTPException(
            409,
            {
                "code": "capture_state_conflict",
                "message": str(exc),
                "capture_session_id": str(capture_id),
            },
        ) from None
    await session.commit()
    await session.refresh(capture)
    return capture
