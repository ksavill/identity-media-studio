"""Consistent filtered keyset pages and all-or-none bulk metadata operations."""

import uuid
from datetime import UTC, datetime
from typing import Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    get_app_settings,
    get_session,
    require_user,
)
from studio.core.config import Settings
from studio.db.models import (
    AuditEvent,
    Identity,
    IdentityExternalId,
    IdentityMatchAssertion,
    IdentityObservation,
    IdentityOperation,
    IdentityOperationStatus,
    IdentityOperationType,
    IdentityReference,
    IdentityReferenceStatus,
    IdentityScope,
    IdentityStatus,
    Job,
    JobStatus,
    JobType,
    MatchDecision,
    MatchSource,
    MediaFile,
    MediaKind,
    MediaStatus,
    ObservationModality,
    ObservationStatus,
    Project,
)
from studio.services import identities as identities_svc
from studio.services import pagination

router = APIRouter(tags=["catalog"], dependencies=[Depends(require_user)])


def _cursor_secret(settings: Settings) -> str:
    return settings.secret_key.get_secret_value()


def _direction(value: str):
    return sa.asc if value == "asc" else sa.desc


def _seek(
    statement,
    expression,
    row_id_column,
    payload: dict,
    *,
    direction: str,
    converter,
):
    try:
        boundary = converter(payload["sort_value"])
        row_id = uuid.UUID(payload["id"])
    except (ValueError, TypeError):
        raise HTTPException(400, "cursor boundary is invalid") from None
    comparison = expression > boundary if direction == "asc" else expression < boundary
    tie = row_id_column > row_id if direction == "asc" else row_id_column < row_id
    return statement.where(
        sa.or_(
            comparison,
            sa.and_(expression == boundary, tie),
        )
    )


def _decode(
    cursor: str | None,
    *,
    context: dict,
    settings: Settings,
) -> dict | None:
    if not cursor:
        return None
    try:
        return pagination.decode_cursor(
            cursor,
            context=context,
            secret=_cursor_secret(settings),
        )
    except pagination.CursorError as exc:
        raise HTTPException(400, str(exc)) from None


def _page(
    rows: list,
    *,
    limit: int,
    context: dict,
    sort: str,
    direction: Literal["asc", "desc"],
    settings: Settings,
    serialize,
    sort_value,
) -> schemas.CursorPage:
    has_more = len(rows) > limit
    selected = rows[:limit]
    next_cursor = None
    if has_more and selected:
        last = selected[-1]
        value = sort_value(last)
        if isinstance(value, datetime):
            value = value.isoformat()
        elif hasattr(value, "value"):
            value = value.value
        next_cursor = pagination.encode_cursor(
            context=context,
            sort_value=value,
            row_id=str(last.id),
            secret=_cursor_secret(settings),
        )
    return schemas.CursorPage(
        items=[serialize(row) for row in selected],
        next_cursor=next_cursor,
        count=len(selected),
        sort=sort,
        direction=direction,
    )


@router.get("/projects/page", response_model=schemas.CursorPage)
async def page_projects(
    q: str | None = Query(default=None, max_length=200),
    sort: Literal["name", "created_at"] = "created_at",
    direction: Literal["asc", "desc"] = "desc",
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    query = " ".join((q or "").split())
    context = {
        "resource": "projects",
        "q": query.casefold(),
        "sort": sort,
        "direction": direction,
    }
    statement = sa.select(Project)
    if query:
        pattern = f"%{query}%"
        statement = statement.where(
            sa.or_(
                Project.name.ilike(pattern),
                Project.description.ilike(pattern),
            )
        )
    expression = sa.func.lower(Project.name) if sort == "name" else Project.created_at
    payload = _decode(cursor, context=context, settings=settings)
    if payload:
        statement = _seek(
            statement,
            expression,
            Project.id,
            payload,
            direction=direction,
            converter=(
                lambda value: str(value) if sort == "name" else datetime.fromisoformat(str(value))
            ),
        )
    rows = list(
        (
            await session.execute(
                statement.order_by(
                    _direction(direction)(expression),
                    _direction(direction)(Project.id),
                ).limit(limit + 1)
            )
        ).scalars()
    )
    return _page(
        rows,
        limit=limit,
        context=context,
        sort=sort,
        direction=direction,
        settings=settings,
        serialize=lambda row: schemas.ProjectOut.model_validate(row).model_dump(mode="json"),
        sort_value=(
            (lambda row: row.name.casefold()) if sort == "name" else (lambda row: row.created_at)
        ),
    )


@router.get("/media/page", response_model=schemas.CursorPage)
async def page_media(
    project_id: uuid.UUID | None = None,
    q: str | None = Query(default=None, max_length=400),
    kind: MediaKind | None = None,
    status: MediaStatus | None = None,
    favorite: bool | None = None,
    tag: str | None = Query(default=None, max_length=100),
    sort: Literal["display_name", "created_at", "size_bytes"] = "created_at",
    direction: Literal["asc", "desc"] = "desc",
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    query = " ".join((q or "").split())
    normalized_tag = (tag or "").strip()
    context = {
        "resource": "media",
        "project_id": str(project_id) if project_id else None,
        "q": query.casefold(),
        "kind": kind.value if kind else None,
        "status": status.value if status else None,
        "favorite": favorite,
        "tag": normalized_tag,
        "sort": sort,
        "direction": direction,
    }
    statement = sa.select(MediaFile)
    if project_id:
        statement = statement.where(MediaFile.project_id == project_id)
    if query:
        pattern = f"%{query}%"
        statement = statement.where(
            sa.or_(
                MediaFile.display_name.ilike(pattern),
                MediaFile.original_filename.ilike(pattern),
            )
        )
    if kind:
        statement = statement.where(MediaFile.kind == kind)
    if status:
        statement = statement.where(MediaFile.status == status)
    if favorite is not None:
        statement = statement.where(MediaFile.favorite.is_(favorite))
    if normalized_tag:
        statement = statement.where(MediaFile.tags.contains([normalized_tag]))
    expressions = {
        "display_name": sa.func.lower(MediaFile.display_name),
        "created_at": MediaFile.created_at,
        "size_bytes": MediaFile.size_bytes,
    }
    expression = expressions[sort]
    payload = _decode(cursor, context=context, settings=settings)
    if payload:
        converters = {
            "display_name": str,
            "created_at": lambda value: datetime.fromisoformat(str(value)),
            "size_bytes": int,
        }
        statement = _seek(
            statement,
            expression,
            MediaFile.id,
            payload,
            direction=direction,
            converter=converters[sort],
        )
    rows = list(
        (
            await session.execute(
                statement.order_by(
                    _direction(direction)(expression),
                    _direction(direction)(MediaFile.id),
                ).limit(limit + 1)
            )
        ).scalars()
    )
    sort_values = {
        "display_name": lambda row: row.display_name.casefold(),
        "created_at": lambda row: row.created_at,
        "size_bytes": lambda row: row.size_bytes,
    }
    return _page(
        rows,
        limit=limit,
        context=context,
        sort=sort,
        direction=direction,
        settings=settings,
        serialize=lambda row: schemas.MediaOut.model_validate(row).model_dump(mode="json"),
        sort_value=sort_values[sort],
    )


@router.get("/jobs/page", response_model=schemas.CursorPage)
async def page_jobs(
    project_id: uuid.UUID | None = None,
    media_file_id: uuid.UUID | None = None,
    status: JobStatus | None = None,
    type: JobType | None = None,
    include_resolved: bool = False,
    sort: Literal["queued_at", "priority"] = "queued_at",
    direction: Literal["asc", "desc"] = "desc",
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    context = {
        "resource": "jobs",
        "project_id": str(project_id) if project_id else None,
        "media_file_id": str(media_file_id) if media_file_id else None,
        "status": status.value if status else None,
        "type": type.value if type else None,
        "include_resolved": include_resolved,
        "sort": sort,
        "direction": direction,
    }
    statement = sa.select(Job)
    if project_id:
        statement = statement.where(Job.project_id == project_id)
    if media_file_id:
        statement = statement.where(Job.media_file_id == media_file_id)
    if status:
        statement = statement.where(Job.status == status)
        if status == JobStatus.FAILED and not include_resolved:
            statement = statement.where(Job.resolved_at.is_(None))
    if type:
        statement = statement.where(Job.type == type)
    expression = Job.queued_at if sort == "queued_at" else Job.priority
    payload = _decode(cursor, context=context, settings=settings)
    if payload:
        statement = _seek(
            statement,
            expression,
            Job.id,
            payload,
            direction=direction,
            converter=(
                (lambda value: datetime.fromisoformat(str(value))) if sort == "queued_at" else int
            ),
        )
    rows = list(
        (
            await session.execute(
                statement.order_by(
                    _direction(direction)(expression),
                    _direction(direction)(Job.id),
                ).limit(limit + 1)
            )
        ).scalars()
    )
    return _page(
        rows,
        limit=limit,
        context=context,
        sort=sort,
        direction=direction,
        settings=settings,
        serialize=lambda row: schemas.JobOut.model_validate(row).model_dump(mode="json"),
        sort_value=(
            (lambda row: row.queued_at) if sort == "queued_at" else (lambda row: row.priority)
        ),
    )


@router.get("/identities/page", response_model=schemas.CursorPage)
async def page_identities(
    q: str | None = Query(default=None, max_length=200),
    status: IdentityStatus | None = None,
    scope: IdentityScope | None = None,
    tag: str | None = Query(default=None, max_length=100),
    sort: Literal["display_name", "created_at"] = "created_at",
    direction: Literal["asc", "desc"] = "desc",
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    query = " ".join((q or "").split())
    normalized_tag = (tag or "").strip()
    context = {
        "resource": "identities",
        "q": query.casefold(),
        "status": status.value if status else None,
        "scope": scope.value if scope else None,
        "tag": normalized_tag,
        "sort": sort,
        "direction": direction,
    }
    statement = sa.select(Identity)
    if query:
        pattern = f"%{query}%"
        statement = statement.where(
            sa.or_(
                Identity.display_name.ilike(pattern),
                Identity.description.ilike(pattern),
                sa.exists(
                    sa.select(IdentityExternalId.id).where(
                        IdentityExternalId.identity_id == Identity.id,
                        IdentityExternalId.value.ilike(pattern),
                    )
                ),
            )
        )
    if status:
        statement = statement.where(Identity.status == status)
    if scope:
        statement = statement.where(Identity.scope == scope)
    if normalized_tag:
        statement = statement.where(Identity.tags.contains([normalized_tag]))
    expression = (
        sa.func.lower(Identity.display_name) if sort == "display_name" else Identity.created_at
    )
    payload = _decode(cursor, context=context, settings=settings)
    if payload:
        statement = _seek(
            statement,
            expression,
            Identity.id,
            payload,
            direction=direction,
            converter=(
                str if sort == "display_name" else lambda value: datetime.fromisoformat(str(value))
            ),
        )
    rows = list(
        (
            await session.execute(
                statement.order_by(
                    _direction(direction)(expression),
                    _direction(direction)(Identity.id),
                ).limit(limit + 1)
            )
        ).scalars()
    )
    items = []
    for row in rows[:limit]:
        items.append(
            {
                "id": str(row.id),
                "display_name": row.display_name,
                "description": row.description,
                "status": row.status.value,
                "scope": row.scope.value,
                "tags": row.tags,
                "quality": schemas.IdentityQualityOut.model_validate(
                    await identities_svc.identity_quality(session, row.id)
                ).model_dump(mode="json"),
                "created_at": row.created_at.isoformat(),
                "updated_at": row.updated_at.isoformat(),
            }
        )
    has_more = len(rows) > limit
    selected = rows[:limit]
    next_cursor = None
    if has_more and selected:
        last = selected[-1]
        value = (
            last.display_name.casefold() if sort == "display_name" else last.created_at.isoformat()
        )
        next_cursor = pagination.encode_cursor(
            context=context,
            sort_value=value,
            row_id=str(last.id),
            secret=_cursor_secret(settings),
        )
    return schemas.CursorPage(
        items=items,
        next_cursor=next_cursor,
        count=len(items),
        sort=sort,
        direction=direction,
    )


@router.get("/identity-observations/page", response_model=schemas.CursorPage)
async def page_observations(
    identity_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    media_file_id: uuid.UUID | None = None,
    unassigned: bool = False,
    modality: ObservationModality | None = None,
    status: ObservationStatus | None = None,
    direction: Literal["asc", "desc"] = "desc",
    cursor: str | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    context = {
        "resource": "identity_observations",
        "identity_id": str(identity_id) if identity_id else None,
        "project_id": str(project_id) if project_id else None,
        "media_file_id": str(media_file_id) if media_file_id else None,
        "unassigned": unassigned,
        "modality": modality.value if modality else None,
        "status": status.value if status else None,
        "sort": "created_at",
        "direction": direction,
    }
    statement = sa.select(IdentityObservation)
    if identity_id:
        statement = statement.where(IdentityObservation.identity_id == identity_id)
    elif unassigned:
        statement = statement.where(IdentityObservation.identity_id.is_(None))
    if project_id:
        statement = statement.where(IdentityObservation.project_id == project_id)
    if media_file_id:
        statement = statement.where(IdentityObservation.media_file_id == media_file_id)
    if modality:
        statement = statement.where(IdentityObservation.modality == modality)
    if status:
        statement = statement.where(IdentityObservation.status == status)
    payload = _decode(cursor, context=context, settings=settings)
    if payload:
        statement = _seek(
            statement,
            IdentityObservation.created_at,
            IdentityObservation.id,
            payload,
            direction=direction,
            converter=lambda value: datetime.fromisoformat(str(value)),
        )
    rows = list(
        (
            await session.execute(
                statement.order_by(
                    _direction(direction)(IdentityObservation.created_at),
                    _direction(direction)(IdentityObservation.id),
                ).limit(limit + 1)
            )
        ).scalars()
    )
    return _page(
        rows,
        limit=limit,
        context=context,
        sort="created_at",
        direction=direction,
        settings=settings,
        serialize=lambda row: schemas.IdentityObservationOut.model_validate(row).model_dump(
            mode="json"
        ),
        sort_value=lambda row: row.created_at,
    )


@router.get("/identity-references/page", response_model=schemas.CursorPage)
async def page_identity_references(
    identity_id: uuid.UUID | None = None,
    observation_id: uuid.UUID | None = None,
    modality: ObservationModality | None = None,
    status: IdentityReferenceStatus | None = None,
    confirmed_by: str | None = Query(default=None, max_length=200),
    direction: Literal["asc", "desc"] = "desc",
    cursor: str | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    context = {
        "resource": "identity_references",
        "identity_id": str(identity_id) if identity_id else None,
        "observation_id": str(observation_id) if observation_id else None,
        "modality": modality.value if modality else None,
        "status": status.value if status else None,
        "confirmed_by": confirmed_by,
        "sort": "created_at",
        "direction": direction,
    }
    statement = sa.select(IdentityReference)
    if identity_id:
        statement = statement.where(IdentityReference.identity_id == identity_id)
    if observation_id:
        statement = statement.where(IdentityReference.observation_id == observation_id)
    if modality:
        statement = statement.where(IdentityReference.modality == modality)
    if status:
        statement = statement.where(IdentityReference.status == status)
    if confirmed_by:
        statement = statement.where(IdentityReference.confirmed_by == confirmed_by)
    payload = _decode(cursor, context=context, settings=settings)
    if payload:
        statement = _seek(
            statement,
            IdentityReference.created_at,
            IdentityReference.id,
            payload,
            direction=direction,
            converter=lambda value: datetime.fromisoformat(str(value)),
        )
    rows = list(
        (
            await session.execute(
                statement.order_by(
                    _direction(direction)(IdentityReference.created_at),
                    _direction(direction)(IdentityReference.id),
                ).limit(limit + 1)
            )
        ).scalars()
    )
    return _page(
        rows,
        limit=limit,
        context=context,
        sort="created_at",
        direction=direction,
        settings=settings,
        serialize=lambda row: schemas.IdentityReferenceOut.model_validate(row).model_dump(
            mode="json"
        ),
        sort_value=lambda row: row.created_at,
    )


@router.get("/identity-match-assertions/page", response_model=schemas.CursorPage)
async def page_identity_match_assertions(
    observation_id: uuid.UUID | None = None,
    identity_id: uuid.UUID | None = None,
    decision: MatchDecision | None = None,
    source: MatchSource | None = None,
    actor: str | None = Query(default=None, max_length=200),
    direction: Literal["asc", "desc"] = "desc",
    cursor: str | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    context = {
        "resource": "identity_match_assertions",
        "observation_id": str(observation_id) if observation_id else None,
        "identity_id": str(identity_id) if identity_id else None,
        "decision": decision.value if decision else None,
        "source": source.value if source else None,
        "actor": actor,
        "sort": "created_at",
        "direction": direction,
    }
    statement = sa.select(IdentityMatchAssertion)
    if observation_id:
        statement = statement.where(IdentityMatchAssertion.observation_id == observation_id)
    if identity_id:
        statement = statement.where(
            sa.or_(
                IdentityMatchAssertion.subject_identity_id == identity_id,
                IdentityMatchAssertion.candidate_identity_id == identity_id,
            )
        )
    if decision:
        statement = statement.where(IdentityMatchAssertion.decision == decision)
    if source:
        statement = statement.where(IdentityMatchAssertion.source == source)
    if actor:
        statement = statement.where(IdentityMatchAssertion.actor == actor)
    payload = _decode(cursor, context=context, settings=settings)
    if payload:
        statement = _seek(
            statement,
            IdentityMatchAssertion.created_at,
            IdentityMatchAssertion.id,
            payload,
            direction=direction,
            converter=lambda value: datetime.fromisoformat(str(value)),
        )
    rows = list(
        (
            await session.execute(
                statement.order_by(
                    _direction(direction)(IdentityMatchAssertion.created_at),
                    _direction(direction)(IdentityMatchAssertion.id),
                ).limit(limit + 1)
            )
        ).scalars()
    )
    return _page(
        rows,
        limit=limit,
        context=context,
        sort="created_at",
        direction=direction,
        settings=settings,
        serialize=lambda row: schemas.IdentityMatchAssertionOut.model_validate(row).model_dump(
            mode="json"
        ),
        sort_value=lambda row: row.created_at,
    )


@router.get("/identity-operations/page", response_model=schemas.CursorPage)
async def page_identity_operations(
    identity_id: uuid.UUID | None = None,
    type: IdentityOperationType | None = None,
    status: IdentityOperationStatus | None = None,
    actor: str | None = Query(default=None, max_length=200),
    direction: Literal["asc", "desc"] = "desc",
    cursor: str | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    context = {
        "resource": "identity_operations",
        "identity_id": str(identity_id) if identity_id else None,
        "type": type.value if type else None,
        "status": status.value if status else None,
        "actor": actor,
        "sort": "created_at",
        "direction": direction,
    }
    statement = sa.select(IdentityOperation)
    if identity_id:
        statement = statement.where(
            sa.or_(
                IdentityOperation.source_identity_id == identity_id,
                IdentityOperation.target_identity_id == identity_id,
            )
        )
    if type:
        statement = statement.where(IdentityOperation.type == type)
    if status:
        statement = statement.where(IdentityOperation.status == status)
    if actor:
        statement = statement.where(IdentityOperation.actor == actor)
    payload = _decode(cursor, context=context, settings=settings)
    if payload:
        statement = _seek(
            statement,
            IdentityOperation.created_at,
            IdentityOperation.id,
            payload,
            direction=direction,
            converter=lambda value: datetime.fromisoformat(str(value)),
        )
    rows = list(
        (
            await session.execute(
                statement.order_by(
                    _direction(direction)(IdentityOperation.created_at),
                    _direction(direction)(IdentityOperation.id),
                ).limit(limit + 1)
            )
        ).scalars()
    )
    return _page(
        rows,
        limit=limit,
        context=context,
        sort="created_at",
        direction=direction,
        settings=settings,
        serialize=lambda row: schemas.IdentityOperationOut.model_validate(row).model_dump(
            mode="json"
        ),
        sort_value=lambda row: row.created_at,
    )


def _missing(requested: list[uuid.UUID], rows: list) -> list[uuid.UUID]:
    found = {row.id for row in rows}
    return [row_id for row_id in requested if row_id not in found]


@router.post("/media/bulk", response_model=schemas.BulkResult)
async def bulk_media(
    body: schemas.MediaBulkIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    rows = list(
        (
            await session.execute(
                sa.select(MediaFile).where(MediaFile.id.in_(body.ids)).with_for_update()
            )
        ).scalars()
    )
    missing = _missing(body.ids, rows)
    if missing and not body.dry_run:
        raise HTTPException(
            409,
            {"code": "bulk_target_missing", "missing_ids": [str(row) for row in missing]},
        )
    tags = list(dict.fromkeys(tag.strip() for tag in body.tags if tag.strip()))
    changed = 0
    for media in rows:
        before = (list(media.tags or []), media.favorite)
        if body.action == "add_tags":
            media.tags = list(dict.fromkeys([*(media.tags or []), *tags]))
        elif body.action == "remove_tags":
            media.tags = [tag for tag in (media.tags or []) if tag not in set(tags)]
        else:
            media.favorite = bool(body.favorite)
        if before != (list(media.tags or []), media.favorite):
            changed += 1
    if body.dry_run:
        await session.rollback()
    else:
        session.add(
            AuditEvent(
                actor=actor.email,
                action="media_bulk_updated",
                entity_type="media_file",
                details={
                    "ids": [str(row.id) for row in rows],
                    "action": body.action,
                    "tags": tags,
                    "favorite": body.favorite,
                },
            )
        )
        for row in rows:
            await events.emit(
                session,
                "media",
                media_file_id=str(row.id),
                action="bulk_updated",
                bulk_action=body.action,
            )
        await session.commit()
    return schemas.BulkResult(
        action=body.action,
        requested=len(body.ids),
        matched=len(rows),
        changed=changed,
        missing_ids=missing,
        dry_run=body.dry_run,
    )


@router.post("/identities/bulk", response_model=schemas.BulkResult)
async def bulk_identities(
    body: schemas.IdentityBulkIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    rows = list(
        (
            await session.execute(
                sa.select(Identity).where(Identity.id.in_(body.ids)).with_for_update()
            )
        ).scalars()
    )
    missing = _missing(body.ids, rows)
    if missing and not body.dry_run:
        raise HTTPException(
            409,
            {"code": "bulk_target_missing", "missing_ids": [str(row) for row in missing]},
        )
    if body.action in {"archive", "activate"} and any(
        row.status == IdentityStatus.MERGED for row in rows
    ):
        raise HTTPException(409, "merged identities cannot change lifecycle in bulk")
    tags = list(dict.fromkeys(tag.strip() for tag in body.tags if tag.strip()))
    changed = 0
    for identity in rows:
        before = (list(identity.tags or []), identity.status)
        if body.action == "add_tags":
            identity.tags = list(dict.fromkeys([*(identity.tags or []), *tags]))
        elif body.action == "remove_tags":
            identity.tags = [tag for tag in (identity.tags or []) if tag not in set(tags)]
        elif body.action == "archive":
            identity.status = IdentityStatus.ARCHIVED
        else:
            identity.status = IdentityStatus.ACTIVE
        if before != (list(identity.tags or []), identity.status):
            changed += 1
    if body.dry_run:
        await session.rollback()
    else:
        session.add(
            AuditEvent(
                actor=actor.email,
                action="identities_bulk_updated",
                entity_type="identity",
                details={
                    "ids": [str(row.id) for row in rows],
                    "action": body.action,
                    "tags": tags,
                },
            )
        )
        for row in rows:
            await events.emit(
                session,
                "identity",
                identity_id=str(row.id),
                action=f"bulk_{body.action}",
            )
        await session.commit()
    return schemas.BulkResult(
        action=body.action,
        requested=len(body.ids),
        matched=len(rows),
        changed=changed,
        missing_ids=missing,
        dry_run=body.dry_run,
    )


@router.post("/jobs/bulk", response_model=schemas.BulkResult)
async def bulk_jobs(
    body: schemas.JobBulkIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    rows = list(
        (
            await session.execute(sa.select(Job).where(Job.id.in_(body.ids)).with_for_update())
        ).scalars()
    )
    missing = _missing(body.ids, rows)
    if missing and not body.dry_run:
        raise HTTPException(
            409,
            {"code": "bulk_target_missing", "missing_ids": [str(row) for row in missing]},
        )
    changed_rows = [row for row in rows if row.status in {JobStatus.QUEUED, JobStatus.RUNNING}]
    if not body.dry_run:
        now = datetime.now(UTC)
        for job in changed_rows:
            job.status = JobStatus.CANCELED
            job.finished_at = now
            await events.emit(
                session,
                "job",
                job_id=str(job.id),
                type=job.type.value,
                status=job.status.value,
                progress=job.progress,
                message=job.progress_message,
                project_id=str(job.project_id) if job.project_id else None,
                media_file_id=(str(job.media_file_id) if job.media_file_id else None),
                error=job.error,
            )
        session.add(
            AuditEvent(
                actor=actor.email,
                action="jobs_bulk_canceled",
                entity_type="job",
                details={"ids": [str(row.id) for row in changed_rows]},
            )
        )
        await session.commit()
    else:
        await session.rollback()
    return schemas.BulkResult(
        action=body.action,
        requested=len(body.ids),
        matched=len(rows),
        changed=len(changed_rows),
        missing_ids=missing,
        dry_run=body.dry_run,
    )
