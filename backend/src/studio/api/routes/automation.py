"""Reusable workflow recipes, cron schedules, and durable run controls."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_session, require_user
from studio.db.models import (
    AuditEvent,
    Project,
    WorkflowRecipe,
    WorkflowRun,
    WorkflowRunStep,
    WorkflowSchedule,
)
from studio.services import workflows

router = APIRouter(
    prefix="/automation",
    tags=["automation"],
    dependencies=[Depends(require_user)],
)


def _steps_payload(steps: list[schemas.WorkflowStepDefinition]) -> list[dict]:
    return [step.model_dump(mode="json") for step in steps]


async def _run_out(
    session: AsyncSession,
    run: WorkflowRun,
) -> schemas.WorkflowRunOut:
    steps = list(
        (
            await session.execute(
                sa.select(WorkflowRunStep)
                .where(WorkflowRunStep.run_id == run.id)
                .order_by(WorkflowRunStep.step_order.asc())
            )
        ).scalars()
    )
    public = schemas.WorkflowRunOut.model_validate(run)
    return public.model_copy(
        update={"steps": [schemas.WorkflowRunStepOut.model_validate(step) for step in steps]}
    )


def _workflow_error(exc: ValueError) -> HTTPException:
    return HTTPException(422, str(exc))


@router.get("/recipes", response_model=list[schemas.WorkflowRecipeOut])
async def list_recipes(
    project_id: uuid.UUID | None = None,
    active: bool | None = None,
    session: AsyncSession = Depends(get_session),
):
    statement = sa.select(WorkflowRecipe)
    if project_id is not None:
        statement = statement.where(WorkflowRecipe.project_id == project_id)
    if active is not None:
        statement = statement.where(WorkflowRecipe.is_active.is_(active))
    return list(
        (
            await session.execute(
                statement.order_by(
                    WorkflowRecipe.updated_at.desc(),
                    WorkflowRecipe.id.desc(),
                )
            )
        ).scalars()
    )


@router.post(
    "/recipes",
    response_model=schemas.WorkflowRecipeOut,
    status_code=201,
)
async def create_recipe(
    body: schemas.WorkflowRecipeCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    if await session.get(Project, body.project_id) is None:
        raise HTTPException(404, "project not found")
    name = body.name.strip()
    duplicate = await session.scalar(
        sa.select(WorkflowRecipe.id).where(
            WorkflowRecipe.project_id == body.project_id,
            WorkflowRecipe.name == name,
        )
    )
    if duplicate:
        raise HTTPException(409, "workflow recipe name already exists in this project")
    steps = _steps_payload(body.steps)
    try:
        workflows.validate_recipe_steps(steps)
    except workflows.WorkflowValidationError as exc:
        raise _workflow_error(exc) from None
    recipe = WorkflowRecipe(
        project_id=body.project_id,
        name=name,
        description=body.description.strip(),
        version=1,
        steps=steps,
        created_by=actor.email,
    )
    session.add(recipe)
    await session.flush()
    session.add(
        AuditEvent(
            actor=actor.email,
            action="workflow_recipe_created",
            entity_type="workflow_recipe",
            entity_id=str(recipe.id),
            details={
                "project_id": str(recipe.project_id),
                "version": recipe.version,
                "step_count": len(recipe.steps),
            },
        )
    )
    await session.commit()
    await session.refresh(recipe)
    return recipe


@router.get(
    "/recipes/{recipe_id}",
    response_model=schemas.WorkflowRecipeOut,
)
async def get_recipe(
    recipe_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    recipe = await session.get(WorkflowRecipe, recipe_id)
    if recipe is None:
        raise HTTPException(404, "workflow recipe not found")
    return recipe


@router.patch(
    "/recipes/{recipe_id}",
    response_model=schemas.WorkflowRecipeOut,
)
async def update_recipe(
    recipe_id: uuid.UUID,
    body: schemas.WorkflowRecipePatch,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    recipe = await session.get(WorkflowRecipe, recipe_id, with_for_update=True)
    if recipe is None:
        raise HTTPException(404, "workflow recipe not found")
    changes = body.model_dump(exclude_unset=True)
    material_change = False
    if "name" in changes:
        if body.name is None:
            raise HTTPException(422, "workflow recipe name cannot be null")
        name = body.name.strip()
        duplicate = await session.scalar(
            sa.select(WorkflowRecipe.id).where(
                WorkflowRecipe.project_id == recipe.project_id,
                WorkflowRecipe.name == name,
                WorkflowRecipe.id != recipe.id,
            )
        )
        if duplicate:
            raise HTTPException(409, "workflow recipe name already exists in this project")
        if recipe.name != name:
            recipe.name = name
            material_change = True
    if "description" in changes:
        if body.description is None:
            raise HTTPException(422, "workflow recipe description cannot be null")
        description = body.description.strip()
        if recipe.description != description:
            recipe.description = description
            material_change = True
    if body.steps is not None:
        steps = _steps_payload(body.steps)
        try:
            workflows.validate_recipe_steps(steps)
        except workflows.WorkflowValidationError as exc:
            raise _workflow_error(exc) from None
        if recipe.steps != steps:
            recipe.steps = steps
            material_change = True
    if body.is_active is not None:
        recipe.is_active = body.is_active
    if material_change:
        recipe.version += 1
    session.add(
        AuditEvent(
            actor=actor.email,
            action="workflow_recipe_updated",
            entity_type="workflow_recipe",
            entity_id=str(recipe.id),
            details={
                "fields": sorted(changes),
                "version": recipe.version,
                "is_active": recipe.is_active,
            },
        )
    )
    await session.commit()
    await session.refresh(recipe)
    return recipe


@router.get(
    "/schedules",
    response_model=list[schemas.WorkflowScheduleOut],
)
async def list_schedules(
    recipe_id: uuid.UUID | None = None,
    active: bool | None = None,
    session: AsyncSession = Depends(get_session),
):
    statement = sa.select(WorkflowSchedule)
    if recipe_id is not None:
        statement = statement.where(WorkflowSchedule.recipe_id == recipe_id)
    if active is not None:
        statement = statement.where(WorkflowSchedule.is_active.is_(active))
    return list(
        (
            await session.execute(
                statement.order_by(
                    WorkflowSchedule.next_run_at.asc().nullslast(),
                    WorkflowSchedule.id.desc(),
                )
            )
        ).scalars()
    )


@router.post(
    "/schedules",
    response_model=schemas.WorkflowScheduleOut,
    status_code=201,
)
async def create_schedule(
    body: schemas.WorkflowScheduleCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    recipe = await session.get(WorkflowRecipe, body.recipe_id)
    if recipe is None:
        raise HTTPException(404, "workflow recipe not found")
    if not recipe.is_active:
        raise HTTPException(409, "workflow recipe is inactive")
    name = body.name.strip()
    duplicate = await session.scalar(
        sa.select(WorkflowSchedule.id).where(
            WorkflowSchedule.recipe_id == recipe.id,
            WorkflowSchedule.name == name,
        )
    )
    if duplicate:
        raise HTTPException(409, "schedule name already exists for this recipe")
    try:
        timezone = workflows.validate_timezone(body.timezone)
        next_run_at = workflows.next_cron_after(
            body.cron_expression,
            timezone,
            datetime.now(UTC),
        )
        await workflows.validate_target(session, recipe, body.target_media_id)
    except workflows.WorkflowValidationError as exc:
        raise _workflow_error(exc) from None
    schedule = WorkflowSchedule(
        recipe_id=recipe.id,
        name=name,
        cron_expression=" ".join(body.cron_expression.strip().split()),
        timezone=timezone,
        target_media_id=body.target_media_id,
        is_active=body.is_active,
        next_run_at=next_run_at if body.is_active else None,
        created_by=actor.email,
    )
    session.add(schedule)
    await session.flush()
    session.add(
        AuditEvent(
            actor=actor.email,
            action="workflow_schedule_created",
            entity_type="workflow_schedule",
            entity_id=str(schedule.id),
            details={
                "recipe_id": str(recipe.id),
                "cron_expression": schedule.cron_expression,
                "timezone": schedule.timezone,
                "target_media_id": (
                    str(schedule.target_media_id) if schedule.target_media_id else None
                ),
                "is_active": schedule.is_active,
            },
        )
    )
    await session.commit()
    await session.refresh(schedule)
    return schedule


@router.patch(
    "/schedules/{schedule_id}",
    response_model=schemas.WorkflowScheduleOut,
)
async def update_schedule(
    schedule_id: uuid.UUID,
    body: schemas.WorkflowSchedulePatch,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    schedule = await session.get(WorkflowSchedule, schedule_id, with_for_update=True)
    if schedule is None:
        raise HTTPException(404, "workflow schedule not found")
    recipe = await session.get(WorkflowRecipe, schedule.recipe_id)
    if recipe is None:
        raise HTTPException(409, "workflow recipe is unavailable")
    changes = body.model_dump(exclude_unset=True)
    if "name" in changes:
        if body.name is None:
            raise HTTPException(422, "workflow schedule name cannot be null")
        name = body.name.strip()
        duplicate = await session.scalar(
            sa.select(WorkflowSchedule.id).where(
                WorkflowSchedule.recipe_id == schedule.recipe_id,
                WorkflowSchedule.name == name,
                WorkflowSchedule.id != schedule.id,
            )
        )
        if duplicate:
            raise HTTPException(409, "schedule name already exists for this recipe")
        schedule.name = name
    expression = body.cron_expression if "cron_expression" in changes else schedule.cron_expression
    timezone = body.timezone if "timezone" in changes else schedule.timezone
    if expression is None:
        raise HTTPException(422, "cron expression cannot be null")
    if timezone is None:
        raise HTTPException(422, "schedule timezone cannot be null")
    target_media_id = (
        body.target_media_id if "target_media_id" in changes else schedule.target_media_id
    )
    active = body.is_active if body.is_active is not None else schedule.is_active
    if active and not recipe.is_active:
        raise HTTPException(409, "cannot enable a schedule for an inactive recipe")
    try:
        normalized_timezone = workflows.validate_timezone(timezone)
        await workflows.validate_target(session, recipe, target_media_id)
        next_run_at = workflows.next_cron_after(
            expression,
            normalized_timezone,
            datetime.now(UTC),
        )
    except workflows.WorkflowValidationError as exc:
        raise _workflow_error(exc) from None
    schedule.cron_expression = " ".join(expression.strip().split())
    schedule.timezone = normalized_timezone
    schedule.target_media_id = target_media_id
    schedule.is_active = active
    schedule.next_run_at = next_run_at if active else None
    session.add(
        AuditEvent(
            actor=actor.email,
            action="workflow_schedule_updated",
            entity_type="workflow_schedule",
            entity_id=str(schedule.id),
            details={
                "fields": sorted(changes),
                "is_active": schedule.is_active,
                "next_run_at": (schedule.next_run_at.isoformat() if schedule.next_run_at else None),
            },
        )
    )
    await session.commit()
    await session.refresh(schedule)
    return schedule


@router.post(
    "/recipes/{recipe_id}/runs",
    response_model=schemas.WorkflowRunOut,
    status_code=201,
)
async def run_recipe(
    recipe_id: uuid.UUID,
    body: schemas.WorkflowRunCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    recipe = await session.get(WorkflowRecipe, recipe_id)
    if recipe is None:
        raise HTTPException(404, "workflow recipe not found")
    if not recipe.is_active:
        raise HTTPException(409, "workflow recipe is inactive")
    try:
        run = await workflows.create_run(
            session,
            recipe,
            media_file_id=body.target_media_id,
            trigger="manual",
            actor=actor.email,
        )
    except workflows.WorkflowValidationError as exc:
        raise _workflow_error(exc) from None
    await session.commit()
    await session.refresh(run)
    return await _run_out(session, run)


@router.post(
    "/schedules/{schedule_id}/run",
    response_model=schemas.WorkflowRunOut,
    status_code=201,
)
async def run_schedule_now(
    schedule_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    schedule = await session.get(WorkflowSchedule, schedule_id)
    if schedule is None:
        raise HTTPException(404, "workflow schedule not found")
    if not schedule.is_active:
        raise HTTPException(409, "workflow schedule is inactive")
    recipe = await session.get(WorkflowRecipe, schedule.recipe_id)
    if recipe is None or not recipe.is_active:
        raise HTTPException(409, "workflow recipe is unavailable or inactive")
    try:
        run = await workflows.create_run(
            session,
            recipe,
            media_file_id=schedule.target_media_id,
            trigger="manual",
            actor=actor.email,
            schedule_id=schedule.id,
        )
    except workflows.WorkflowValidationError as exc:
        raise _workflow_error(exc) from None
    schedule.last_run_at = datetime.now(UTC)
    schedule.last_status = "queued"
    schedule.last_error = ""
    await session.commit()
    await session.refresh(run)
    return await _run_out(session, run)


@router.get("/runs", response_model=list[schemas.WorkflowRunOut])
async def list_runs(
    recipe_id: uuid.UUID | None = None,
    schedule_id: uuid.UUID | None = None,
    status: str | None = None,
    limit: int = 100,
    session: AsyncSession = Depends(get_session),
):
    allowed = {
        "queued",
        "running",
        "succeeded",
        "completed_with_errors",
        "failed",
        "canceled",
    }
    if status is not None and status not in allowed:
        raise HTTPException(422, "invalid workflow run status")
    statement = sa.select(WorkflowRun)
    if recipe_id is not None:
        statement = statement.where(WorkflowRun.recipe_id == recipe_id)
    if schedule_id is not None:
        statement = statement.where(WorkflowRun.schedule_id == schedule_id)
    if status is not None:
        statement = statement.where(WorkflowRun.status == status)
    runs = list(
        (
            await session.execute(
                statement.order_by(
                    WorkflowRun.created_at.desc(),
                    WorkflowRun.id.desc(),
                ).limit(max(1, min(limit, 500)))
            )
        ).scalars()
    )
    return [await _run_out(session, run) for run in runs]


@router.get(
    "/runs/{run_id}",
    response_model=schemas.WorkflowRunOut,
)
async def get_run(
    run_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    run = await session.get(WorkflowRun, run_id)
    if run is None:
        raise HTTPException(404, "workflow run not found")
    return await _run_out(session, run)


@router.post(
    "/runs/{run_id}/cancel",
    response_model=schemas.WorkflowRunOut,
)
async def cancel_run(
    run_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    run = await session.get(WorkflowRun, run_id, with_for_update=True)
    if run is None:
        raise HTTPException(404, "workflow run not found")
    try:
        await workflows.cancel_run(session, run, actor=actor.email)
    except workflows.WorkflowValidationError as exc:
        raise HTTPException(409, str(exc)) from None
    await session.commit()
    await session.refresh(run)
    return await _run_out(session, run)


@router.post(
    "/runs/{run_id}/retry",
    response_model=schemas.WorkflowRunOut,
    status_code=201,
)
async def retry_run(
    run_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    prior = await session.get(WorkflowRun, run_id)
    if prior is None:
        raise HTTPException(404, "workflow run not found")
    try:
        run = await workflows.retry_run(session, prior, actor=actor.email)
    except workflows.WorkflowValidationError as exc:
        raise HTTPException(409, str(exc)) from None
    await session.commit()
    await session.refresh(run)
    return await _run_out(session, run)
