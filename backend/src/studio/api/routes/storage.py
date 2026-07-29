"""Administrator storage accounting, integrity, and recoverable cleanup APIs."""

import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    get_app_settings,
    get_session,
    get_storage,
    require_admin,
)
from studio.core.config import Settings
from studio.db.models import Project, QuarantineStatus, StorageQuarantine
from studio.services import storage_maintenance as maintenance
from studio.storage import Storage

router = APIRouter(
    prefix="/storage",
    tags=["storage"],
    dependencies=[Depends(require_admin)],
)


@router.get("/report", response_model=schemas.StorageReportOut)
async def report(
    project_id: uuid.UUID | None = None,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
):
    result = await maintenance.storage_report(
        session,
        storage,
        project_id=project_id,
    )
    if project_id is None:
        result["quota_bytes"] = settings.storage_quota_bytes
    else:
        project = await session.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "project not found")
        result["quota_bytes"] = (project.settings or {}).get("storage_quota_bytes")
    return result


@router.get("/operations", response_model=schemas.OperationsStatusOut)
async def operational_status(
    request: Request,
    refresh: bool = False,
    settings: Settings = Depends(get_app_settings),
):
    return await request.app.state.operations_status_cache.get(
        request.app,
        settings,
        refresh=refresh,
    )


@router.get("/orphans", response_model=list[schemas.StorageObjectOut])
async def list_orphans(
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
):
    return await maintenance.orphaned_objects(session, storage)


@router.post("/integrity/verify", response_model=schemas.StorageIntegrityOut)
async def verify_integrity(
    limit: int = Query(default=500, ge=1, le=100_000),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    actor: AuthenticatedUser = Depends(require_admin),
):
    return await maintenance.verify_assets(
        session,
        storage,
        limit=limit,
        actor=actor.email,
    )


@router.get(
    "/quarantine",
    response_model=list[schemas.StorageQuarantineOut],
)
async def list_quarantine(
    status: QuarantineStatus | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    session: AsyncSession = Depends(get_session),
):
    statement = sa.select(StorageQuarantine).order_by(StorageQuarantine.quarantined_at.desc())
    if status is not None:
        statement = statement.where(StorageQuarantine.status == status)
    return list((await session.execute(statement.limit(limit))).scalars())


@router.post(
    "/quarantine",
    response_model=list[schemas.StorageQuarantineOut],
    status_code=201,
)
async def quarantine_orphans(
    body: schemas.StorageQuarantineIn,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    actor: AuthenticatedUser = Depends(require_admin),
):
    try:
        return await maintenance.quarantine_orphans(
            session,
            storage,
            uris=body.uris,
            reason=body.reason,
            actor=actor.email,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post(
    "/quarantine/{record_id}/restore",
    response_model=schemas.StorageQuarantineOut,
)
async def restore_quarantined(
    record_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    actor: AuthenticatedUser = Depends(require_admin),
):
    try:
        return await maintenance.restore_quarantined(
            session,
            storage,
            record_id=record_id,
            actor=actor.email,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post(
    "/quarantine/{record_id}/delete",
    response_model=schemas.StorageQuarantineOut,
)
async def permanently_delete_quarantined(
    record_id: uuid.UUID,
    body: schemas.StorageQuarantineDeleteIn,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    actor: AuthenticatedUser = Depends(require_admin),
):
    try:
        return await maintenance.delete_quarantined(
            session,
            storage,
            record_id=record_id,
            actor=actor.email,
            reason=body.reason,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
