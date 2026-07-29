"""Short-lived project editor and reviewer presence."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_session, require_user
from studio.services import presence

router = APIRouter(tags=["presence"], dependencies=[Depends(require_user)])


def _human_session(actor: AuthenticatedUser) -> tuple[uuid.UUID, uuid.UUID]:
    if (
        actor.id is None
        or actor.session_id is None
        or actor.api_token_id is not None
        or actor.service_account_id is not None
    ):
        raise HTTPException(403, "live presence requires a human browser session")
    return actor.id, actor.session_id


def _presence_error(exc: presence.PresenceError) -> HTTPException:
    status = 404 if str(exc) == "project not found" else 422
    return HTTPException(status, str(exc))


@router.get(
    "/projects/{project_id}/presence",
    response_model=schemas.PresenceListOut,
)
async def list_project_presence(
    project_id: uuid.UUID,
    surface: schemas.PresenceSurface | None = None,
    context_id: uuid.UUID | None = Query(default=None),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    user_id, _ = _human_session(actor)
    try:
        rows = await presence.list_active(
            session,
            project_id=project_id,
            surface=surface,
            context_id=context_id,
        )
    except presence.PresenceError as exc:
        raise _presence_error(exc) from None
    await session.commit()
    return schemas.PresenceListOut(
        items=[
            schemas.PresenceParticipantOut(
                user_id=row.user_id,
                email=row.email,
                surface=row.surface,
                context_id=row.context_id,
                state=row.state,
                tab_count=row.tab_count,
                current=row.user_id == user_id,
                started_at=row.started_at,
                last_seen_at=row.last_seen_at,
                expires_at=row.expires_at,
            )
            for row in rows
        ],
        lease_seconds=presence.LEASE_SECONDS,
    )


@router.put(
    "/projects/{project_id}/presence/{client_id}",
    status_code=204,
)
async def heartbeat_project_presence(
    project_id: uuid.UUID,
    client_id: uuid.UUID,
    body: schemas.PresenceHeartbeatIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    user_id, session_id = _human_session(actor)
    try:
        await presence.heartbeat(
            session,
            user_id=user_id,
            session_id=session_id,
            client_id=client_id,
            project_id=project_id,
            surface=body.surface,
            context_id=body.context_id,
            state=body.state,
        )
    except presence.PresenceError as exc:
        raise _presence_error(exc) from None
    await session.commit()


@router.delete(
    "/projects/{project_id}/presence/{client_id}",
    status_code=204,
)
async def leave_project_presence(
    project_id: uuid.UUID,
    client_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    _, session_id = _human_session(actor)
    await presence.leave(
        session,
        session_id=session_id,
        client_id=client_id,
        project_id=project_id,
    )
    await session.commit()
