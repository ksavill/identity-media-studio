"""Ephemeral, content-free project editor and reviewer presence."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import (
    EditProject,
    EditSequence,
    PresenceLease,
    Project,
    ReviewThread,
    User,
)

SURFACES = ("editor", "review")
STATES = ("viewing", "editing", "reviewing")
LEASE_SECONDS = 60
MAX_ACTIVE_LEASES_PER_SESSION = 20

_ALLOWED_STATES = {
    "editor": frozenset({"viewing", "editing"}),
    "review": frozenset({"viewing", "reviewing"}),
}


class PresenceError(ValueError):
    pass


@dataclass(frozen=True)
class Participant:
    user_id: uuid.UUID
    email: str
    surface: str
    context_id: uuid.UUID | None
    state: str
    tab_count: int
    started_at: datetime
    last_seen_at: datetime
    expires_at: datetime


def validate_surface_state(surface: str, state: str) -> tuple[str, str]:
    selected_surface = surface.strip().casefold()
    selected_state = state.strip().casefold()
    if selected_surface not in SURFACES:
        raise PresenceError("presence surface must be editor or review")
    if selected_state not in _ALLOWED_STATES[selected_surface]:
        allowed = " or ".join(sorted(_ALLOWED_STATES[selected_surface]))
        raise PresenceError(
            f"{selected_surface} presence state must be {allowed}"
        )
    return selected_surface, selected_state


async def validate_scope(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    surface: str,
    context_id: uuid.UUID | None,
) -> None:
    if await session.get(Project, project_id) is None:
        raise PresenceError("project not found")
    if context_id is None:
        return
    if surface == "editor":
        valid = await session.scalar(
            sa.select(EditSequence.id)
            .join(EditProject, EditProject.id == EditSequence.edit_project_id)
            .where(
                EditSequence.id == context_id,
                EditProject.project_id == project_id,
            )
        )
        if valid is None:
            raise PresenceError("editor presence context must belong to the project")
    else:
        valid = await session.scalar(
            sa.select(ReviewThread.id).where(
                ReviewThread.id == context_id,
                ReviewThread.project_id == project_id,
            )
        )
        if valid is None:
            raise PresenceError("review presence context must belong to the project")


async def _notify(session: AsyncSession, project_id: uuid.UUID) -> None:
    payload = json.dumps(
        {
            "kind": "presence",
            "project_id": str(project_id),
        }
    )
    await session.execute(sa.select(sa.func.pg_notify("studio_events", payload)))


async def prune_expired(
    session: AsyncSession,
    *,
    now: datetime | None = None,
) -> int:
    instant = now or datetime.now(UTC)
    result = await session.execute(
        sa.delete(PresenceLease).where(PresenceLease.expires_at <= instant)
    )
    return int(result.rowcount or 0)


async def heartbeat(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    client_id: uuid.UUID,
    project_id: uuid.UUID,
    surface: str,
    context_id: uuid.UUID | None,
    state: str,
    now: datetime | None = None,
) -> None:
    selected_surface, selected_state = validate_surface_state(surface, state)
    await validate_scope(
        session,
        project_id=project_id,
        surface=selected_surface,
        context_id=context_id,
    )
    instant = now or datetime.now(UTC)
    await prune_expired(session, now=instant)
    await session.execute(
        sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtext(str(session_id))))
    )
    existing = await session.scalar(
        sa.select(PresenceLease).where(
            PresenceLease.session_id == session_id,
            PresenceLease.client_id == client_id,
        )
    )
    if existing is None:
        active = int(
            await session.scalar(
                sa.select(sa.func.count(PresenceLease.id)).where(
                    PresenceLease.session_id == session_id,
                    PresenceLease.expires_at > instant,
                )
            )
            or 0
        )
        if active >= MAX_ACTIVE_LEASES_PER_SESSION:
            raise PresenceError("too many active presence tabs for this session")
    expires_at = instant + timedelta(seconds=LEASE_SECONDS)
    changed = (
        existing is None
        or existing.project_id != project_id
        or existing.surface != selected_surface
        or existing.context_id != context_id
        or existing.state != selected_state
    )
    previous_project_id = existing.project_id if existing is not None else None
    await session.execute(
        postgresql_insert(PresenceLease)
        .values(
            id=uuid.uuid4(),
            user_id=user_id,
            session_id=session_id,
            client_id=client_id,
            project_id=project_id,
            surface=selected_surface,
            context_id=context_id,
            state=selected_state,
            last_seen_at=instant,
            expires_at=expires_at,
        )
        .on_conflict_do_update(
            constraint="uq_presence_lease_session_client",
            set_={
                "project_id": project_id,
                "surface": selected_surface,
                "context_id": context_id,
                "state": selected_state,
                "last_seen_at": instant,
                "expires_at": expires_at,
            },
        )
    )
    if previous_project_id is not None and previous_project_id != project_id:
        await _notify(session, previous_project_id)
    if changed:
        await _notify(session, project_id)


async def leave(
    session: AsyncSession,
    *,
    session_id: uuid.UUID,
    client_id: uuid.UUID,
    project_id: uuid.UUID,
) -> bool:
    result = await session.execute(
        sa.delete(PresenceLease).where(
            PresenceLease.session_id == session_id,
            PresenceLease.client_id == client_id,
            PresenceLease.project_id == project_id,
        )
    )
    removed = bool(result.rowcount)
    if removed:
        await _notify(session, project_id)
    return removed


async def list_active(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    surface: str | None = None,
    context_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> list[Participant]:
    instant = now or datetime.now(UTC)
    await prune_expired(session, now=instant)
    if await session.get(Project, project_id) is None:
        raise PresenceError("project not found")
    statement = (
        sa.select(PresenceLease, User.email)
        .join(User, User.id == PresenceLease.user_id)
        .where(
            PresenceLease.project_id == project_id,
            PresenceLease.expires_at > instant,
            User.is_active.is_(True),
        )
    )
    if surface is not None:
        selected_surface = surface.strip().casefold()
        if selected_surface not in SURFACES:
            raise PresenceError("presence surface must be editor or review")
        statement = statement.where(PresenceLease.surface == selected_surface)
    if context_id is not None:
        statement = statement.where(PresenceLease.context_id == context_id)
    rows = (
        await session.execute(
            statement.order_by(
                PresenceLease.last_seen_at.desc(),
                PresenceLease.id,
            )
        )
    ).all()
    grouped: dict[
        tuple[uuid.UUID, str, uuid.UUID | None, str],
        Participant,
    ] = {}
    for lease, email in rows:
        key = (lease.user_id, lease.surface, lease.context_id, lease.state)
        current = grouped.get(key)
        if current is None:
            grouped[key] = Participant(
                user_id=lease.user_id,
                email=email,
                surface=lease.surface,
                context_id=lease.context_id,
                state=lease.state,
                tab_count=1,
                started_at=lease.started_at,
                last_seen_at=lease.last_seen_at,
                expires_at=lease.expires_at,
            )
        else:
            grouped[key] = Participant(
                user_id=current.user_id,
                email=current.email,
                surface=current.surface,
                context_id=current.context_id,
                state=current.state,
                tab_count=current.tab_count + 1,
                started_at=min(current.started_at, lease.started_at),
                last_seen_at=max(current.last_seen_at, lease.last_seen_at),
                expires_at=max(current.expires_at, lease.expires_at),
            )
    return list(grouped.values())
