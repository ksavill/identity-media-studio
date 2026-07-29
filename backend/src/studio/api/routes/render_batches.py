"""Exact-input batches of ordinary voice-conversion renders."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    get_registry,
    get_session,
    require_user,
)
from studio.db.models import (
    Asset,
    AuditEvent,
    CloneRender,
    Job,
    JobStatus,
    JobType,
    Lane,
    RenderBatch,
    RenderBatchItem,
    RenderStatus,
)
from studio.engines.registry import EngineRegistry
from studio.jobs import queue
from studio.services import render_batches

router = APIRouter(
    prefix="/render-batches",
    tags=["render-batches"],
    dependencies=[Depends(require_user)],
)


async def _plan(
    session: AsyncSession,
    registry: EngineRegistry,
    body: schemas.RenderBatchRequestIn,
) -> render_batches.RenderBatchPlan:
    try:
        return await render_batches.build_plan(
            session,
            registry,
            project_id=body.project_id,
            name=body.name,
            items=[item.model_dump(mode="json") for item in body.items],
            params=body.params.model_dump(exclude_none=True),
        )
    except render_batches.RenderBatchError as exc:
        raise HTTPException(
            409,
            {"code": "render_batch_preflight_failed", "blockers": exc.blockers},
        ) from None


def _preflight_items(plan: render_batches.RenderBatchPlan) -> list[dict]:
    return [
        {
            "position": item["position"],
            "input_hash": item["input_hash"],
            "media_file_id": item["snapshot"]["media_file_id"],
            "media_name": item["snapshot"]["media_name"],
            "target_speaker_id": item["snapshot"]["target_speaker_id"],
            "speaker_label": item["snapshot"]["speaker_label"],
            "voice_profile_id": item["snapshot"]["voice_profile_id"],
            "voice_profile_name": item["snapshot"]["voice_profile_name"],
            "segment_count": item["snapshot"]["segment_count"],
            "eligible_segment_count": item["snapshot"]["eligible_segment_count"],
            "channel_index": item["snapshot"]["channel_index"],
        }
        for item in plan.plan["items"]
    ]


@router.post("/preflight", response_model=schemas.RenderBatchPreflightOut)
async def preflight_render_batch(
    body: schemas.RenderBatchRequestIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    registry: EngineRegistry = Depends(get_registry),
):
    try:
        plan = await _plan(session, registry, body)
    except HTTPException as exc:
        if (
            exc.status_code == 409
            and isinstance(exc.detail, dict)
            and exc.detail.get("code") == "render_batch_preflight_failed"
        ):
            session.add(
                AuditEvent(
                    actor=actor.email,
                    action="render_batch_preflight_blocked",
                    entity_type="project",
                    entity_id=str(body.project_id),
                    details={"blockers": list(exc.detail["blockers"])},
                )
            )
            await session.commit()
            return schemas.RenderBatchPreflightOut(
                ready=False,
                blockers=list(exc.detail["blockers"]),
                warnings=[],
            )
        raise
    warnings = []
    if plan.plan["params"]["overlap_policy"] == "convert_anyway":
        warnings.append(
            "overlap conversion can alter concurrent voices; review every output"
        )
    blockers: list[str] = []
    session.add(
        AuditEvent(
            actor=actor.email,
            action="render_batch_preflight_passed",
            entity_type="project",
            entity_id=str(body.project_id),
            details={
                "input_hash": plan.plan["input_hash"],
                "item_count": len(plan.plan["items"]),
                "warnings": warnings,
                "blockers": blockers,
            },
        )
    )
    await session.commit()
    return schemas.RenderBatchPreflightOut(
        ready=not blockers,
        blockers=blockers,
        warnings=warnings,
        input_hash=plan.plan["input_hash"] if not blockers else None,
        item_count=len(plan.plan["items"]),
        items=_preflight_items(plan),
    )


@router.post("", response_model=schemas.RenderBatchOut, status_code=201)
async def create_render_batch(
    body: schemas.RenderBatchRequestIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    registry: EngineRegistry = Depends(get_registry),
):
    plan = await _plan(session, registry, body)
    if body.expected_input_hash is None:
        raise HTTPException(
            409,
            {
                "code": "render_batch_preflight_required",
                "message": "run exact-input preflight before creating the batch",
                "current_input_hash": plan.plan["input_hash"],
            },
        )
    if body.expected_input_hash != plan.plan["input_hash"]:
        raise HTTPException(
            409,
            {
                "code": "render_batch_rebase_required",
                "message": "batch inputs changed after preflight",
                "expected_input_hash": body.expected_input_hash,
                "current_input_hash": plan.plan["input_hash"],
            },
        )
    batch_id = uuid.uuid4()
    prepared = [
        (item, uuid.uuid4(), uuid.uuid4()) for item in plan.plan["items"]
    ]
    batch = RenderBatch(
        id=batch_id,
        project_id=body.project_id,
        name=body.name.strip(),
        input_hash=plan.plan["input_hash"],
        params=plan.plan["params"],
        created_by=actor.email,
    )
    session.add(batch)
    await session.flush()
    for item, item_id, render_id in prepared:
        snapshot = item["snapshot"]
        row = RenderBatchItem(
            id=item_id,
            batch_id=batch.id,
            position=item["position"],
            media_file_id=uuid.UUID(snapshot["media_file_id"]),
            revision_id=uuid.UUID(snapshot["revision_id"]),
            target_speaker_id=uuid.UUID(snapshot["target_speaker_id"]),
            voice_profile_id=uuid.UUID(snapshot["voice_profile_id"]),
            input_hash=item["input_hash"],
            snapshot=snapshot,
        )
        session.add(row)
        await session.flush()
        render = CloneRender(
            id=render_id,
            media_file_id=row.media_file_id,
            revision_id=row.revision_id,
            target_speaker_id=row.target_speaker_id,
            voice_profile_id=row.voice_profile_id,
            engine_id=snapshot["engine_id"],
            params={
                **plan.plan["params"],
                "batch": {
                    "schema": render_batches.SCHEMA,
                    "batch_id": str(batch.id),
                    "batch_input_hash": batch.input_hash,
                    "batch_item_id": str(row.id),
                    "item_input_hash": row.input_hash,
                    "snapshot": snapshot,
                },
            },
            provenance={
                "render_batch": {
                    "batch_id": str(batch.id),
                    "batch_input_hash": batch.input_hash,
                    "batch_item_id": str(row.id),
                    "item_input_hash": row.input_hash,
                },
            },
        )
        session.add(render)
        await session.flush()
        job = await queue.enqueue(
            session,
            type=JobType.REPLACE_VOICE,
            lane=Lane.GPU,
            payload={
                "render_id": str(render.id),
                "render_batch_id": str(batch.id),
                "render_batch_item_id": str(row.id),
            },
            project_id=batch.project_id,
            media_file_id=row.media_file_id,
        )
        render.job_id = job.id
        row.render_id = render.id
    session.add(
        AuditEvent(
            actor=actor.email,
            action="render_batch_created",
            entity_type="render_batch",
            entity_id=str(batch.id),
            details={
                "input_hash": batch.input_hash,
                "item_count": len(plan.plan["items"]),
                "render_ids": [
                    str(item.render_id)
                    for item in (
                        await session.execute(
                            sa.select(RenderBatchItem).where(
                                RenderBatchItem.batch_id == batch.id
                            )
                        )
                    ).scalars()
                ],
            },
        )
    )
    await events.emit(
        session,
        "render",
        render_batch_id=str(batch.id),
        status="pending",
        item_count=len(plan.plan["items"]),
    )
    await session.commit()
    return await _batch_out(session, batch)


async def _batch_out(
    session: AsyncSession,
    batch: RenderBatch,
) -> schemas.RenderBatchOut:
    rows = (
        await session.execute(
            sa.select(RenderBatchItem, CloneRender, Job)
            .outerjoin(CloneRender, CloneRender.id == RenderBatchItem.render_id)
            .outerjoin(Job, Job.id == CloneRender.job_id)
            .where(RenderBatchItem.batch_id == batch.id)
            .order_by(RenderBatchItem.position)
        )
    ).all()
    items = []
    aggregate_rows = []
    for item, render, job in rows:
        status = render_batches.effective_item_status(
            render.status if render is not None else None,
            job.status if job is not None else None,
        )
        progress = (
            float(job.progress)
            if job is not None
            else (1.0 if status == "succeeded" else 0.0)
        )
        snapshot = dict(item.snapshot or {})
        items.append(
            schemas.RenderBatchItemOut(
                id=item.id,
                position=item.position,
                media_file_id=item.media_file_id,
                media_name=str(snapshot.get("media_name") or item.media_file_id),
                revision_id=item.revision_id,
                target_speaker_id=item.target_speaker_id,
                speaker_label=str(
                    snapshot.get("speaker_label") or item.target_speaker_id
                ),
                voice_profile_id=item.voice_profile_id,
                voice_profile_name=str(
                    snapshot.get("voice_profile_name") or item.voice_profile_id
                ),
                render_id=render.id if render is not None else None,
                job_id=job.id if job is not None else None,
                output_asset_id=(
                    render.output_asset_id if render is not None else None
                ),
                input_hash=item.input_hash,
                attempt_count=item.attempt_count,
                status=status,
                progress=progress,
                progress_message=job.progress_message if job is not None else "",
                error=(
                    (render.error if render is not None else None)
                    or (job.error if job is not None else None)
                ),
            )
        )
        aggregate_rows.append({"status": status, "progress": progress})
    return schemas.RenderBatchOut(
        id=batch.id,
        project_id=batch.project_id,
        name=batch.name,
        input_hash=batch.input_hash,
        params=batch.params,
        created_by=batch.created_by,
        created_at=batch.created_at,
        updated_at=batch.updated_at,
        aggregate=render_batches.aggregate(aggregate_rows),
        items=items,
    )


@router.get("", response_model=list[schemas.RenderBatchOut])
async def list_render_batches(
    project_id: uuid.UUID | None = None,
    limit: int = 50,
    session: AsyncSession = Depends(get_session),
):
    statement = sa.select(RenderBatch)
    if project_id is not None:
        statement = statement.where(RenderBatch.project_id == project_id)
    batches = list(
        (
            await session.execute(
                statement.order_by(RenderBatch.created_at.desc()).limit(
                    min(max(limit, 1), 100)
                )
            )
        ).scalars()
    )
    return [await _batch_out(session, batch) for batch in batches]


@router.get("/{batch_id}", response_model=schemas.RenderBatchOut)
async def get_render_batch(
    batch_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    batch = await session.get(RenderBatch, batch_id)
    if batch is None:
        raise HTTPException(404, "render batch not found")
    return await _batch_out(session, batch)


@router.post("/{batch_id}/cancel", response_model=schemas.RenderBatchOut)
async def cancel_render_batch(
    batch_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    batch = (
        await session.execute(
            sa.select(RenderBatch)
            .where(RenderBatch.id == batch_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if batch is None:
        raise HTTPException(404, "render batch not found")
    rows = (
        await session.execute(
            sa.select(RenderBatchItem, CloneRender, Job)
            .join(CloneRender, CloneRender.id == RenderBatchItem.render_id)
            .join(Job, Job.id == CloneRender.job_id)
            .where(RenderBatchItem.batch_id == batch.id)
            .with_for_update()
        )
    ).all()
    now = datetime.now(UTC)
    canceled = 0
    for _item, render, job in rows:
        if job.status not in {JobStatus.QUEUED, JobStatus.RUNNING}:
            continue
        job.status = JobStatus.CANCELED
        job.finished_at = now
        job.progress_message = "Canceled with render batch"
        render.status = RenderStatus.CANCELED
        render.error = None
        canceled += 1
        await events.emit(
            session,
            "job",
            job_id=str(job.id),
            type=job.type.value,
            status=job.status.value,
            progress=job.progress,
            message=job.progress_message,
            project_id=str(job.project_id) if job.project_id else None,
            media_file_id=str(job.media_file_id) if job.media_file_id else None,
        )
        await events.emit(
            session,
            "render",
            render_id=str(render.id),
            render_batch_id=str(batch.id),
            status="canceled",
        )
    batch.updated_at = now
    session.add(
        AuditEvent(
            actor=actor.email,
            action="render_batch_canceled",
            entity_type="render_batch",
            entity_id=str(batch.id),
            details={"canceled_jobs": canceled, "input_hash": batch.input_hash},
        )
    )
    await session.commit()
    return await _batch_out(session, batch)


@router.get("/{batch_id}/manifest")
async def render_batch_manifest(
    batch_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    batch = await session.get(RenderBatch, batch_id)
    if batch is None:
        raise HTTPException(404, "render batch not found")
    output = await _batch_out(session, batch)
    assets: dict[str, dict] = {}
    asset_ids = {
        item.output_asset_id for item in output.items if item.output_asset_id is not None
    }
    if asset_ids:
        rows = list(
            (
                await session.execute(sa.select(Asset).where(Asset.id.in_(asset_ids)))
            ).scalars()
        )
        assets = {
            str(asset.id): {
                "sha256": asset.sha256,
                "kind": asset.kind.value,
                "synthetic_audio": (asset.meta or {}).get("synthetic_audio"),
            }
            for asset in rows
        }
    return {
        "schema": render_batches.SCHEMA,
        "batch_id": str(batch.id),
        "project_id": str(batch.project_id),
        "name": batch.name,
        "input_hash": batch.input_hash,
        "params": batch.params,
        "created_by": batch.created_by,
        "created_at": batch.created_at.isoformat(),
        "aggregate": output.aggregate,
        "items": [
            {
                **item.model_dump(mode="json"),
                "output": (
                    assets.get(str(item.output_asset_id))
                    if item.output_asset_id is not None
                    else None
                ),
            }
            for item in output.items
        ],
    }
