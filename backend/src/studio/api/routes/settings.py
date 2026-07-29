from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import get_app_settings, get_registry, get_session, require_admin
from studio.core.config import Settings
from studio.db.models import AuditEvent
from studio.engines.base import EngineTask
from studio.engines.registry import EngineRegistry
from studio.services import openai_speech
from studio.services import settings as settings_svc

router = APIRouter(tags=["settings"], dependencies=[Depends(require_admin)])


@router.get("/settings")
async def get_settings_view(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    return await settings_svc.masked_settings(session, settings)


@router.put("/settings")
async def put_setting(
    body: schemas.SettingIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    try:
        await settings_svc.set_setting(
            session,
            body.key,
            body.value,
            settings=settings,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if body.key in settings_svc.SECRET_KEYS:
        session.add(
            AuditEvent(
                action="setting_changed",
                entity_type="setting",
                entity_id=body.key,
                details={"cleared": body.value in (None, "")},
            )
        )
    await session.commit()
    return await settings_svc.masked_settings(session, settings)


@router.put("/settings/processing-defaults", response_model=schemas.ProcessingDefaultsIn)
async def put_processing_defaults(
    body: schemas.ProcessingDefaultsIn,
    session: AsyncSession = Depends(get_session),
    registry: EngineRegistry = Depends(get_registry),
):
    local = body.transcription_provider == "local"
    candidates = [engine for engine in registry.for_task(EngineTask.ASR) if engine.local == local]
    if not candidates:
        raise HTTPException(
            400, f"no {body.transcription_provider} transcription engine registered"
        )
    await settings_svc.set_setting(
        session, "processing.diarization_provider", body.diarization_provider
    )
    await settings_svc.set_setting(session, "engine_default.asr", candidates[0].id)
    session.add(
        AuditEvent(
            action="processing_defaults_changed",
            entity_type="setting",
            entity_id="processing.defaults",
            details=body.model_dump(),
        )
    )
    await session.commit()
    return body


async def _openai_status(
    session: AsyncSession, settings: Settings
) -> schemas.OpenAiProviderStatusOut:
    view = await settings_svc.masked_settings(session, settings)
    entry = view.get("openai_api_key", {})
    return schemas.OpenAiProviderStatusOut(
        configured=bool(entry.get("configured")),
        source=entry.get("source"),
        model=openai_speech.DEFAULT_MODEL,
    )


@router.get("/settings/openai/status", response_model=schemas.OpenAiProviderStatusOut)
async def openai_status(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    return await _openai_status(session, settings)


@router.post("/settings/openai/test", response_model=schemas.OpenAiProviderStatusOut)
async def test_openai(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    status = await _openai_status(session, settings)
    secrets = await settings_svc.resolve_secrets(session, settings)
    api_key = secrets.get("openai_api_key")
    if not api_key:
        status.reachable = False
        status.detail = "OpenAI API key is not configured"
        return status
    await session.rollback()
    try:
        model = await openai_speech.test_connection(api_key)
    except openai_speech.OpenAiSpeechError as exc:
        status.reachable = False
        status.detail = str(exc)
    else:
        status.reachable = True
        status.detail = f"Authenticated; {model} is available"
    return status
