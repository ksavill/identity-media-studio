"""Engine readiness + defaults — the 'HF licensing simplified into the UI' surface."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import get_app_settings, get_registry, get_session, require_admin
from studio.core.config import Settings
from studio.engines.base import EngineTask
from studio.engines.registry import EngineRegistry
from studio.services import settings as settings_svc
from studio.services.engine_select import engines_overview

router = APIRouter(tags=["engines"], dependencies=[Depends(require_admin)])


class EngineDefaultIn(BaseModel):
    task: str
    engine_id: str


@router.get("/engines", response_model=list[schemas.EngineOut])
async def list_engines(
    session: AsyncSession = Depends(get_session),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    return await engines_overview(session, registry, settings)


@router.put("/engines/default", response_model=list[schemas.EngineOut])
async def set_default_engine(
    body: EngineDefaultIn,
    session: AsyncSession = Depends(get_session),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    try:
        task = EngineTask(body.task)
    except ValueError:
        raise HTTPException(400, f"unknown task {body.task!r}") from None
    try:
        engine = registry.get(body.engine_id)
    except KeyError:
        raise HTTPException(404, f"unknown engine {body.engine_id!r}") from None
    if engine.task != task:
        raise HTTPException(
            400, f"{body.engine_id} is a {engine.task.value} engine, not {task.value}"
        )
    await settings_svc.set_setting(session, f"engine_default.{task.value}", body.engine_id)
    await session.commit()
    return await engines_overview(session, registry, settings)
