"""Exact-input multilingual dubbing workflow."""

import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    get_app_settings,
    get_registry,
    get_session,
    get_storage,
    require_user,
)
from studio.core.config import Settings
from studio.db.models import (
    Asset,
    AuditEvent,
    DubbingRender,
    Job,
    JobType,
    Lane,
    MediaFile,
    RenderStatus,
)
from studio.engines.base import EngineTask, SpeechEngine
from studio.engines.registry import EngineRegistry
from studio.jobs import queue
from studio.services import dubbing, pronunciations, speech_controls
from studio.services.engine_select import select_engine
from studio.storage import Storage

router = APIRouter(tags=["dubbing"], dependencies=[Depends(require_user)])


def _params(body: schemas.DubbingRequestIn) -> dict:
    return {
        "background_mode": body.background_mode,
        "background_gain": body.background_gain,
        "dialogue_gain": body.dialogue_gain,
        "instructions": body.instructions,
        "speech_controls": body.speech_controls.model_dump(exclude_none=True),
        "tts_engine": body.tts_engine,
    }


def _assignments(body: schemas.DubbingRequestIn) -> list[dict]:
    return [item.model_dump(mode="json") for item in body.assignments]


def _out(
    render: DubbingRender,
    job: Job | None,
) -> schemas.DubbingRenderOut:
    result = schemas.DubbingRenderOut.model_validate(render)
    result.job = schemas.JobOut.model_validate(job) if job is not None else None
    return result


async def _load_plan(
    session: AsyncSession,
    storage: Storage,
    registry: EngineRegistry,
    settings: Settings,
    *,
    media_id: uuid.UUID,
    body: schemas.DubbingRequestIn,
    frozen_snapshot: dict | None = None,
) -> dubbing.DubbingPlan:
    media = await session.get(MediaFile, media_id)
    if media is None:
        raise HTTPException(404, "media not found")
    translation = await session.get(Asset, body.translation_asset_id)
    if translation is None:
        raise HTTPException(404, "translation asset not found")
    snapshot = (
        frozen_snapshot
        if frozen_snapshot is not None
        else await pronunciations.load_active_snapshot(session, media.project_id)
    )
    try:
        plan = await dubbing.build_plan(
            session,
            storage,
            media=media,
            translation_asset=translation,
            assignments=_assignments(body),
            params=_params(body),
            pronunciation_snapshot=snapshot,
        )
    except dubbing.DubbingPlanError as exc:
        raise HTTPException(
            409,
            {"code": "dubbing_preflight_failed", "blockers": exc.blockers},
        ) from None
    engine_blockers: list[str] = []
    for assignment in plan.plan["assignments"]:
        try:
            engine = registry.get(assignment["voice_profile_engine"])
        except KeyError:
            engine_blockers.append(
                f"voice profile {assignment['voice_profile_name']} uses an unknown engine"
            )
            continue
        if engine.task != EngineTask.VC:
            engine_blockers.append(
                f"voice profile {assignment['voice_profile_name']} does not use a "
                "voice-conversion engine"
            )
    if engine_blockers:
        raise HTTPException(
            409,
            {
                "code": "dubbing_preflight_failed",
                "blockers": engine_blockers,
            },
        )
    try:
        tts_engine, _ = await select_engine(
            session,
            registry,
            EngineTask.TTS,
            settings,
            plan.plan["params"].get("tts_engine"),
            project_id=media.project_id,
            routing_context={
                "operation": "multilingual_dubbing_preflight",
                "target_language": plan.plan["target_language"],
                "segment_count": plan.plan["translated_segment_count"],
                "identity_count": len(plan.plan["assignments"]),
            },
            request_id=f"dubbing-preflight:{plan.plan['input_hash']}",
            persist=False,
        )
    except (KeyError, RuntimeError, ValueError) as exc:
        raise HTTPException(
            409,
            {
                "code": "dubbing_preflight_failed",
                "blockers": [f"text-to-speech provider is unavailable: {exc}"],
            },
        ) from None
    if not isinstance(tts_engine, SpeechEngine):
        raise HTTPException(
            409,
            {
                "code": "dubbing_preflight_failed",
                "blockers": ["selected provider violates the TTS engine contract"],
            },
        )
    try:
        control_resolution = speech_controls.resolve(
            plan.plan["params"].get("speech_controls"),
            custom_instructions=plan.plan["params"].get("instructions", ""),
            engine=tts_engine,
        )
        speech_controls.require_supported(control_resolution)
    except speech_controls.SpeechControlError as exc:
        raise HTTPException(
            409,
            {
                "code": "dubbing_preflight_failed",
                "blockers": [str(exc)],
            },
        ) from None
    return plan


def _body_from_render(render: DubbingRender) -> schemas.DubbingRequestIn:
    return schemas.DubbingRequestIn(
        translation_asset_id=render.translation_asset_id,
        assignments=[
            schemas.DubbingAssignmentIn(
                speaker_id=item["speaker_id"],
                voice_profile_id=item["voice_profile_id"],
                carrier_voice=item["carrier_voice"],
            )
            for item in render.voice_assignments
        ],
        background_mode=render.params["background_mode"],
        background_gain=render.params["background_gain"],
        dialogue_gain=render.params["dialogue_gain"],
        instructions=render.params.get("instructions", ""),
        speech_controls=schemas.SpeechControlsIn.model_validate(
            render.params.get("speech_controls") or {}
        ),
        tts_engine=render.params.get("tts_engine"),
    )


@router.post(
    "/media/{media_id}/dubbing/preflight",
    response_model=schemas.DubbingPreflightOut,
)
async def preflight_dubbing(
    media_id: uuid.UUID,
    body: schemas.DubbingRequestIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    try:
        plan = await _load_plan(
            session,
            storage,
            registry,
            settings,
            media_id=media_id,
            body=body,
        )
    except HTTPException as exc:
        if (
            exc.status_code == 409
            and isinstance(exc.detail, dict)
            and exc.detail.get("code") == "dubbing_preflight_failed"
        ):
            session.add(
                AuditEvent(
                    actor=actor.email,
                    action="dubbing_preflight_blocked",
                    entity_type="media_file",
                    entity_id=str(media_id),
                    details={
                        "translation_asset_id": str(body.translation_asset_id),
                        "blockers": list(exc.detail["blockers"]),
                    },
                )
            )
            await session.commit()
            return schemas.DubbingPreflightOut(
                ready=False,
                blockers=list(exc.detail["blockers"]),
                warnings=[],
            )
        raise
    snapshot = plan.plan["pronunciation_snapshot"]
    warnings = []
    if not snapshot["entries"]:
        warnings.append("the project pronunciation dictionary has no active entries")
    session.add(
        AuditEvent(
            actor=actor.email,
            action="dubbing_preflight_passed",
            entity_type="media_file",
            entity_id=str(media_id),
            details={
                "input_hash": plan.plan["input_hash"],
                "translation_asset_id": plan.plan["translation_asset_id"],
                "target_language": plan.plan["target_language"],
                "translated_segment_count": plan.plan[
                    "translated_segment_count"
                ],
                "identity_ids": [
                    item["identity_id"] for item in plan.plan["assignments"]
                ],
                "voice_profile_ids": [
                    item["voice_profile_id"] for item in plan.plan["assignments"]
                ],
                "warnings": warnings,
            },
        )
    )
    await session.commit()
    return schemas.DubbingPreflightOut(
        ready=True,
        blockers=[],
        warnings=warnings,
        input_hash=plan.plan["input_hash"],
        source_revision_id=plan.plan["source_revision_id"],
        target_language=plan.plan["target_language"],
        translated_segment_count=plan.plan["translated_segment_count"],
        assignments=plan.plan["assignments"],
        pronunciation_revision=snapshot["revision"],
        pronunciation_fingerprint=snapshot["fingerprint"],
    )


@router.post(
    "/media/{media_id}/dubbing-renders",
    response_model=schemas.DubbingRenderOut,
    status_code=201,
)
async def request_dubbing(
    media_id: uuid.UUID,
    body: schemas.DubbingRequestIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    plan = await _load_plan(
        session,
        storage,
        registry,
        settings,
        media_id=media_id,
        body=body,
    )
    existing = await session.scalar(
        sa.select(DubbingRender)
        .where(
            DubbingRender.input_hash == plan.plan["input_hash"],
            DubbingRender.status.in_(
                [RenderStatus.PENDING, RenderStatus.RUNNING, RenderStatus.SUCCEEDED]
            ),
        )
        .order_by(DubbingRender.created_at.desc())
        .limit(1)
    )
    if existing is not None:
        raise HTTPException(
            409,
            {
                "code": "dubbing_request_exists",
                "render_id": str(existing.id),
            },
        )
    render = DubbingRender(
        project_id=plan.plan["project_id"],
        media_file_id=plan.plan["media_file_id"],
        translation_asset_id=plan.plan["translation_asset_id"],
        source_revision_id=plan.plan["source_revision_id"],
        target_language=plan.plan["target_language"],
        voice_assignments=plan.plan["assignments"],
        params={
            **plan.plan["params"],
            "pronunciation_snapshot": plan.plan["pronunciation_snapshot"],
        },
        input_hash=plan.plan["input_hash"],
        provenance={
            "schema": dubbing.SCHEMA,
            "input_hash": plan.plan["input_hash"],
        },
    )
    session.add(render)
    await session.flush()
    session.add(
        AuditEvent(
            actor=actor.email,
            action="dubbing_render_created",
            entity_type="dubbing_render",
            entity_id=str(render.id),
            details={
                "input_hash": render.input_hash,
                "identity_ids": [item["identity_id"] for item in render.voice_assignments],
                "voice_profile_ids": [
                    item["voice_profile_id"] for item in render.voice_assignments
                ],
                "target_language": render.target_language,
            },
        )
    )
    await session.commit()
    return _out(render, None)


@router.get(
    "/media/{media_id}/dubbing-renders",
    response_model=list[schemas.DubbingRenderOut],
)
async def list_dubbing_renders(
    media_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    rows = (
        await session.execute(
            sa.select(DubbingRender, Job)
            .outerjoin(Job, Job.id == DubbingRender.job_id)
            .where(DubbingRender.media_file_id == media_id)
            .order_by(DubbingRender.created_at.desc())
        )
    ).all()
    return [_out(*row) for row in rows]


@router.get(
    "/dubbing-renders/{render_id}",
    response_model=schemas.DubbingRenderOut,
)
async def get_dubbing_render(
    render_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    row = (
        await session.execute(
            sa.select(DubbingRender, Job)
            .outerjoin(Job, Job.id == DubbingRender.job_id)
            .where(DubbingRender.id == render_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "dubbing render not found")
    return _out(*row)


@router.post(
    "/dubbing-renders/{render_id}/execute",
    response_model=schemas.DubbingRenderOut,
    status_code=201,
)
async def execute_dubbing(
    render_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    render = await session.get(DubbingRender, render_id, with_for_update=True)
    if render is None:
        raise HTTPException(404, "dubbing render not found")
    if render.status not in {RenderStatus.PENDING, RenderStatus.FAILED}:
        raise HTTPException(409, f"dubbing render is {render.status.value}")
    body = _body_from_render(render)
    plan = await _load_plan(
        session,
        storage,
        registry,
        settings,
        media_id=render.media_file_id,
        body=body,
        frozen_snapshot=dict(render.params["pronunciation_snapshot"]),
    )
    if plan.plan["input_hash"] != render.input_hash:
        raise HTTPException(
            409,
            {
                "code": "dubbing_rebase_required",
                "message": "translation, transcript, media, voice profile, or plan changed",
                "render_input_hash": render.input_hash,
                "current_input_hash": plan.plan["input_hash"],
            },
        )
    job = await queue.enqueue(
        session,
        type=JobType.DUB_MEDIA,
        lane=Lane.GPU,
        payload={"dubbing_render_id": str(render.id)},
        project_id=render.project_id,
        media_file_id=render.media_file_id,
    )
    render.job_id = job.id
    render.status = RenderStatus.PENDING
    render.error = None
    session.add(
        AuditEvent(
            actor=actor.email,
            action="dubbing_render_queued",
            entity_type="dubbing_render",
            entity_id=str(render.id),
            details={
                "job_id": str(job.id),
                "input_hash": render.input_hash,
            },
        )
    )
    await events.emit(
        session,
        "render",
        render_id=str(render.id),
        render_type="dubbing",
        status="queued",
        job_id=str(job.id),
    )
    await session.commit()
    return _out(render, job)
