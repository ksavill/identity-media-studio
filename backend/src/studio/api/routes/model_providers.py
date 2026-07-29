"""Administrator model/provider evaluation and routing."""

import asyncio
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    get_app_settings,
    get_registry,
    get_session,
    require_admin,
)
from studio.core.config import Settings
from studio.db.models import (
    AuditEvent,
    EvaluationDataset,
    EvaluationRun,
    EvaluationRunStatus,
    Job,
    JobStatus,
    JobType,
    Lane,
    ModelProvider,
    ProviderDeployment,
    ProviderLifecycle,
    ProviderUsage,
    RouteDecision,
    RoutingPolicy,
)
from studio.engines.registry import EngineRegistry
from studio.jobs import queue
from studio.services import provider_routing
from studio.services import settings as settings_svc

router = APIRouter(
    tags=["model providers"],
    dependencies=[Depends(require_admin)],
)


def _validate_capabilities(values: list[str]) -> list[str]:
    known = set(provider_routing.capability_values())
    invalid = sorted(set(values) - known)
    if invalid:
        raise HTTPException(422, f"unknown capabilities: {invalid}")
    return sorted(set(values))


@router.get(
    "/evaluation-requirements",
    response_model=list[schemas.EvaluationRequirementOut],
)
async def list_evaluation_requirements():
    return provider_routing.evaluation_requirements()


@router.get("/model-providers", response_model=list[schemas.ModelProviderOut])
async def list_providers(
    session: AsyncSession = Depends(get_session),
):
    return list(
        (
            await session.execute(
                sa.select(ModelProvider).order_by(
                    ModelProvider.lifecycle,
                    ModelProvider.name,
                )
            )
        ).scalars()
    )


@router.post(
    "/model-providers/sync-runtime",
    response_model=list[schemas.ModelProviderOut],
)
async def sync_runtime_providers(
    session: AsyncSession = Depends(get_session),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    secrets = await settings_svc.resolve_secrets(session, settings)
    return await provider_routing.sync_registry(session, registry, secrets)


@router.post(
    "/model-providers",
    response_model=schemas.ModelProviderOut,
    status_code=201,
)
async def create_provider(
    body: schemas.ModelProviderCreate,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
):
    data = body.model_dump()
    data["capabilities"] = _validate_capabilities(data["capabilities"])
    provider = ModelProvider(
        id=uuid.uuid4(),
        **data,
        lifecycle=ProviderLifecycle.DRAFT,
        readiness="unknown",
        health="unknown",
        enabled=False,
        created_by=actor.email,
    )
    session.add(provider)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="model_provider_created",
            entity_type="model_provider",
            entity_id=str(provider.id),
            details={"key": provider.key, "version": provider.version},
        )
    )
    try:
        await session.commit()
    except IntegrityError:
        raise HTTPException(409, f"provider key {body.key!r} already exists") from None
    await session.refresh(provider)
    return provider


@router.patch(
    "/model-providers/{provider_id}",
    response_model=schemas.ModelProviderOut,
)
async def patch_provider(
    provider_id: uuid.UUID,
    body: schemas.ModelProviderPatch,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
):
    provider = await session.get(ModelProvider, provider_id)
    if provider is None:
        raise HTTPException(404, "provider not found")
    changes = body.model_dump(exclude_unset=True)
    if changes.get("lifecycle") == "active" or changes.get("enabled") is True:
        raise HTTPException(
            409,
            "providers can only be enabled by promoting a reviewed passing evaluation",
        )
    if "lifecycle" in changes:
        raise HTTPException(
            409,
            "provider lifecycle changes require the reasoned lifecycle endpoint",
        )
    if "capabilities" in changes:
        changes["capabilities"] = _validate_capabilities(changes["capabilities"])
    for key, value in changes.items():
        setattr(provider, key, value)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="model_provider_updated",
            entity_type="model_provider",
            entity_id=str(provider.id),
            details={"fields": sorted(changes)},
        )
    )
    await session.commit()
    await session.refresh(provider)
    return provider


@router.get(
    "/evaluation-datasets",
    response_model=list[schemas.EvaluationDatasetOut],
)
async def list_datasets(session: AsyncSession = Depends(get_session)):
    return list(
        (
            await session.execute(
                sa.select(EvaluationDataset).order_by(
                    EvaluationDataset.key,
                    EvaluationDataset.version.desc(),
                )
            )
        ).scalars()
    )


@router.post(
    "/evaluation-datasets",
    response_model=schemas.EvaluationDatasetOut,
    status_code=201,
)
async def create_dataset(
    body: schemas.EvaluationDatasetCreate,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
):
    data = body.model_dump()
    data["capabilities"] = _validate_capabilities(data["capabilities"])
    dataset = EvaluationDataset(**data, created_by=actor.email)
    session.add(dataset)
    try:
        await session.commit()
    except IntegrityError:
        raise HTTPException(
            409,
            f"dataset {body.key!r} version {body.version!r} already exists",
        ) from None
    return dataset


@router.get("/evaluation-runs", response_model=list[schemas.EvaluationRunOut])
async def list_evaluation_runs(
    provider_id: uuid.UUID | None = None,
    status: EvaluationRunStatus | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    session: AsyncSession = Depends(get_session),
):
    statement = sa.select(EvaluationRun).order_by(EvaluationRun.created_at.desc())
    if provider_id:
        statement = statement.where(EvaluationRun.provider_id == provider_id)
    if status:
        statement = statement.where(EvaluationRun.status == status)
    return list((await session.execute(statement.limit(limit))).scalars())


@router.post(
    "/evaluation-runs",
    response_model=schemas.EvaluationRunOut,
    status_code=201,
)
async def create_evaluation_run(
    body: schemas.EvaluationRunCreate,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
):
    provider = await session.get(ModelProvider, body.provider_id)
    dataset = await session.get(EvaluationDataset, body.dataset_id)
    if provider is None or dataset is None:
        raise HTTPException(404, "provider or dataset not found")
    _validate_capabilities([body.capability])
    if body.capability not in provider.capabilities:
        raise HTTPException(422, "provider does not declare this capability")
    if body.capability not in dataset.capabilities:
        raise HTTPException(422, "dataset does not cover this capability")
    data = body.model_dump()
    data["lineage"] = {
        **dict(data.get("lineage") or {}),
        "provider_snapshot": {
            "key": provider.key,
            "version": provider.version,
            "checksum": provider.checksum,
            "deployment": provider.deployment.value,
            "capabilities": list(provider.capabilities or []),
        },
    }
    run = EvaluationRun(
        **data,
        status=EvaluationRunStatus.RUNNING,
        started_at=datetime.now(UTC),
        created_by=actor.email,
    )
    provider.lifecycle = ProviderLifecycle.EVALUATING
    session.add(run)
    await session.commit()
    return run


@router.post(
    "/evaluation-runs/{run_id}/finalize",
    response_model=schemas.EvaluationRunOut,
)
async def finalize_evaluation_run(
    run_id: uuid.UUID,
    body: schemas.EvaluationRunFinalize,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
):
    run = await session.get(EvaluationRun, run_id)
    if run is None:
        raise HTTPException(404, "evaluation run not found")
    if run.status not in {
        EvaluationRunStatus.DRAFT,
        EvaluationRunStatus.RUNNING,
    }:
        raise HTTPException(409, "evaluation is already final")
    run, _failures = await provider_routing.finalize_evaluation(
        session,
        run,
        metrics=body.metrics,
        cohort_metrics=body.cohort_metrics,
        human_rubric=body.human_rubric,
        calibration=body.calibration,
        adversarial_tests=[evidence.model_dump() for evidence in body.adversarial_tests],
        dataset=await session.get(EvaluationDataset, run.dataset_id),
        reviewer=actor.email,
    )
    return run


@router.post(
    "/evaluation-runs/{run_id}/graduate-shadow",
    response_model=schemas.EvaluationRunOut,
    status_code=201,
)
async def graduate_shadow_evaluation(
    run_id: uuid.UUID,
    body: schemas.EvaluationShadowGraduateIn,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
):
    shadow = await session.get(EvaluationRun, run_id)
    if shadow is None:
        raise HTTPException(404, "evaluation run not found")
    if (
        not shadow.shadow
        or shadow.status != EvaluationRunStatus.PASSED
        or shadow.reviewed_at is None
        or shadow.evidence_status != "complete"
    ):
        raise HTTPException(
            409,
            "only a reviewed passing shadow evaluation with complete evidence can graduate",
        )
    existing = await session.scalar(
        sa.select(EvaluationRun).where(
            EvaluationRun.provider_id == shadow.provider_id,
            EvaluationRun.lineage["graduated_from_shadow_run_id"].astext == str(shadow.id),
        )
    )
    if existing is not None:
        return existing
    graduated = EvaluationRun(
        provider_id=shadow.provider_id,
        dataset_id=shadow.dataset_id,
        capability=shadow.capability,
        status=shadow.status,
        metrics=dict(shadow.metrics or {}),
        cohort_metrics=dict(shadow.cohort_metrics or {}),
        thresholds=dict(shadow.thresholds or {}),
        parameters=dict(shadow.parameters or {}),
        seed=shadow.seed,
        hardware=dict(shadow.hardware or {}),
        lineage={
            **dict(shadow.lineage or {}),
            "graduated_from_shadow_run_id": str(shadow.id),
            "graduation_reason": body.reason.strip(),
            "graduated_by": actor.email,
        },
        human_rubric=dict(shadow.human_rubric or {}),
        calibration=dict(shadow.calibration or {}),
        adversarial_tests=list(shadow.adversarial_tests or []),
        evidence_status=shadow.evidence_status,
        evidence_failures=list(shadow.evidence_failures or []),
        evidence_warnings=list(shadow.evidence_warnings or []),
        shadow=False,
        reviewed_by=actor.email,
        reviewed_at=datetime.now(UTC),
        started_at=shadow.started_at,
        finished_at=datetime.now(UTC),
        created_by=actor.email,
    )
    session.add(graduated)
    await session.flush()
    session.add(
        AuditEvent(
            actor=actor.email,
            action="provider_shadow_evaluation_graduated",
            entity_type="evaluation_run",
            entity_id=str(graduated.id),
            details={
                "shadow_run_id": str(shadow.id),
                "provider_id": str(shadow.provider_id),
                "dataset_id": str(shadow.dataset_id),
                "capability": shadow.capability,
                "reason": body.reason.strip(),
            },
        )
    )
    await session.commit()
    await session.refresh(graduated)
    return graduated


@router.get(
    "/evaluation-runs/compare",
    response_model=schemas.EvaluationComparisonOut,
)
async def compare_evaluation_runs(
    left_id: uuid.UUID,
    right_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    left = await session.get(EvaluationRun, left_id)
    right = await session.get(EvaluationRun, right_id)
    if left is None or right is None:
        raise HTTPException(404, "evaluation run not found")
    if left.dataset_id != right.dataset_id or left.capability != right.capability:
        raise HTTPException(409, "comparison requires the same dataset and capability")
    if left.status in {EvaluationRunStatus.DRAFT, EvaluationRunStatus.RUNNING} or right.status in {
        EvaluationRunStatus.DRAFT,
        EvaluationRunStatus.RUNNING,
    }:
        raise HTTPException(409, "comparison requires finalized evaluation runs")
    metric_names = sorted(set(left.metrics or {}) | set(right.metrics or {}))
    comparisons = []
    warnings = []
    if left.evidence_status != "complete":
        warnings.append(f"left evidence status is {left.evidence_status}")
    if right.evidence_status != "complete":
        warnings.append(f"right evidence status is {right.evidence_status}")
    warnings.extend(f"left: {warning}" for warning in (left.evidence_warnings or []))
    warnings.extend(f"right: {warning}" for warning in (right.evidence_warnings or []))
    for metric in metric_names:
        left_value = (left.metrics or {}).get(metric)
        right_value = (right.metrics or {}).get(metric)
        left_number = float(left_value) if isinstance(left_value, int | float) else None
        right_number = float(right_value) if isinstance(right_value, int | float) else None
        rule = (right.thresholds or {}).get(metric) or (left.thresholds or {}).get(metric) or {}
        direction = (
            "lower"
            if isinstance(rule, dict) and rule.get("max") is not None and rule.get("min") is None
            else (
                "higher"
                if isinstance(rule, dict)
                and rule.get("min") is not None
                and rule.get("max") is None
                else "unknown"
            )
        )
        delta = (
            right_number - left_number
            if left_number is not None and right_number is not None
            else None
        )
        preferred = "unknown"
        if delta == 0:
            preferred = "tie"
        elif delta is not None and direction == "higher":
            preferred = "right" if delta > 0 else "left"
        elif delta is not None and direction == "lower":
            preferred = "right" if delta < 0 else "left"
        if left_number is None or right_number is None:
            warnings.append(f"{metric} is missing or non-numeric in one run")
        comparisons.append(
            schemas.EvaluationMetricComparison(
                metric=metric,
                left=left_number,
                right=right_number,
                delta=delta,
                preferred=preferred,
                direction=direction,
            )
        )
    return schemas.EvaluationComparisonOut(
        left_run_id=left.id,
        right_run_id=right.id,
        provider_ids=list(dict.fromkeys([left.provider_id, right.provider_id])),
        dataset_id=left.dataset_id,
        capability=left.capability,
        metrics=comparisons,
        left_cohort_metrics=left.cohort_metrics,
        right_cohort_metrics=right.cohort_metrics,
        left_human_rubric=left.human_rubric,
        right_human_rubric=right.human_rubric,
        warnings=warnings,
    )


@router.post(
    "/model-providers/{provider_id}/promote",
    response_model=schemas.ModelProviderOut,
)
async def promote_provider(
    provider_id: uuid.UUID,
    body: schemas.ProviderPromoteIn,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
):
    provider = await session.get(ModelProvider, provider_id)
    run = await session.get(EvaluationRun, body.evaluation_run_id)
    if provider is None or run is None:
        raise HTTPException(404, "provider or evaluation run not found")
    try:
        return await provider_routing.promote_provider(
            session,
            provider,
            run,
            actor=actor.email,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post(
    "/model-providers/{provider_id}/rollback",
    response_model=schemas.ModelProviderOut,
)
async def rollback_provider(
    provider_id: uuid.UUID,
    body: schemas.ProviderRollbackIn,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
):
    provider = await session.get(ModelProvider, provider_id, with_for_update=True)
    target = await session.get(EvaluationRun, body.evaluation_run_id)
    if provider is None or target is None:
        raise HTTPException(404, "provider or evaluation run not found")
    current = (
        await session.get(EvaluationRun, provider.promoted_evaluation_run_id)
        if provider.promoted_evaluation_run_id is not None
        else None
    )
    if current is None:
        raise HTTPException(409, "provider has no promoted evaluation to roll back")
    if target.id == current.id:
        raise HTTPException(409, "target evaluation is already promoted")
    if target.created_at >= current.created_at:
        raise HTTPException(409, "rollback target must predate the current evaluation")
    try:
        return await provider_routing.promote_provider(
            session,
            provider,
            target,
            actor=actor.email,
            audit_action="model_provider_rolled_back",
            reason=body.reason,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post(
    "/model-providers/{provider_id}/lifecycle",
    response_model=schemas.ModelProviderOut,
)
async def change_provider_lifecycle(
    provider_id: uuid.UUID,
    body: schemas.ProviderLifecycleChangeIn,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
):
    provider = await session.get(ModelProvider, provider_id, with_for_update=True)
    if provider is None:
        raise HTTPException(404, "provider not found")
    previous = provider.lifecycle
    provider.lifecycle = ProviderLifecycle(body.lifecycle)
    provider.enabled = False
    session.add(
        AuditEvent(
            actor=actor.email,
            action=f"model_provider_{body.lifecycle}",
            entity_type="model_provider",
            entity_id=str(provider.id),
            details={
                "from": previous.value,
                "to": body.lifecycle,
                "reason": body.reason.strip(),
                "promoted_evaluation_run_id": (
                    str(provider.promoted_evaluation_run_id)
                    if provider.promoted_evaluation_run_id
                    else None
                ),
            },
        )
    )
    await session.commit()
    await session.refresh(provider)
    return provider


@router.post(
    "/model-providers/{provider_id}/evict-cache",
    response_model=schemas.ProviderCacheEvictionOut,
)
async def evict_provider_cache(
    provider_id: uuid.UUID,
    body: schemas.ProviderCacheEvictIn,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
    registry: EngineRegistry = Depends(get_registry),
):
    provider = await session.get(ModelProvider, provider_id, with_for_update=True)
    if provider is None:
        raise HTTPException(404, "provider not found")
    if body.confirmation != f"evict-{provider.key}-cache":
        raise HTTPException(
            422,
            f"confirmation must exactly equal 'evict-{provider.key}-cache'",
        )
    if provider.deployment != ProviderDeployment.LOCAL:
        raise HTTPException(409, "only a local provider has a Studio runtime cache")
    try:
        engine = registry.get(provider.key)
    except KeyError:
        raise HTTPException(
            409, "the local provider has no loaded Studio runtime adapter"
        ) from None
    if engine.version != provider.version:
        raise HTTPException(
            409,
            "the registered provider version does not match the loaded runtime adapter",
        )
    active_jobs = list(
        (
            await session.execute(
                sa.select(Job).where(Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]))
            )
        ).scalars()
    )
    route_ids = {
        uuid.UUID(str(route_id))
        for job in active_jobs
        for route_id in (job.route_decision_ids or [])
    }
    in_use = (
        bool(route_ids)
        and await session.scalar(
            sa.select(sa.func.count(RouteDecision.id)).where(
                RouteDecision.id.in_(route_ids),
                RouteDecision.selected_provider_id == provider.id,
            )
        )
        > 0
    )
    if in_use:
        raise HTTPException(409, "provider cache is in use by queued or running work")
    await asyncio.to_thread(engine.unload)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="model_provider_cache_evicted",
            entity_type="model_provider",
            entity_id=str(provider.id),
            details={
                "reason": body.reason.strip(),
                "scope": "runtime_memory",
                "engine_version": engine.version,
            },
        )
    )
    await session.commit()
    return schemas.ProviderCacheEvictionOut(
        provider_id=provider.id,
        provider_key=provider.key,
        evicted=True,
        scope="runtime_memory",
        engine_version=engine.version,
    )


@router.post(
    "/model-providers/{provider_id}/prewarm-cache",
    response_model=schemas.JobOut,
    status_code=201,
)
async def prewarm_provider_cache(
    provider_id: uuid.UUID,
    body: schemas.ProviderCachePrewarmIn,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    provider = await session.get(ModelProvider, provider_id, with_for_update=True)
    if provider is None:
        raise HTTPException(404, "provider not found")
    if body.confirmation != f"prewarm-{provider.key}-cache":
        raise HTTPException(
            422,
            f"confirmation must exactly equal 'prewarm-{provider.key}-cache'",
        )
    if provider.deployment != ProviderDeployment.LOCAL:
        raise HTTPException(409, "only a local provider has a Studio runtime cache")
    if (
        provider.lifecycle != ProviderLifecycle.ACTIVE
        or not provider.enabled
        or provider.promoted_evaluation_run_id is None
    ):
        raise HTTPException(
            409,
            "prewarming requires an active, enabled provider with a promoted evaluation",
        )
    promoted = await session.get(EvaluationRun, provider.promoted_evaluation_run_id)
    if (
        promoted is None
        or promoted.provider_id != provider.id
        or promoted.status != EvaluationRunStatus.PASSED
        or promoted.shadow
        or promoted.reviewed_at is None
        or promoted.evidence_status not in {"complete", "conformance"}
    ):
        raise HTTPException(
            409,
            "the promoted evaluation is not a reviewed non-shadow pass with accepted evidence",
        )
    try:
        engine = registry.get(provider.key)
    except KeyError:
        raise HTTPException(
            409, "the local provider has no loaded Studio runtime adapter"
        ) from None
    if engine.version != provider.version:
        raise HTTPException(
            409,
            "the registered provider version does not match the loaded runtime adapter",
        )
    if not engine.supports_prewarm or engine.cache_status() is None:
        raise HTTPException(409, "this runtime adapter does not support model prewarming")
    secrets = await settings_svc.resolve_secrets(session, settings)
    status = engine.status(secrets)
    if not status.available:
        raise HTTPException(409, f"runtime adapter is unavailable: {status.reason}")
    duplicate = await session.scalar(
        sa.select(Job.id).where(
            Job.type == JobType.PREWARM_MODEL,
            Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
            Job.payload["provider_id"].astext == str(provider.id),
        )
    )
    if duplicate is not None:
        raise HTTPException(409, "a prewarm for this provider is already queued or running")
    job = await queue.enqueue(
        session,
        type=JobType.PREWARM_MODEL,
        lane=Lane(body.lane),
        payload={
            "provider_id": str(provider.id),
            "provider_key": provider.key,
            "provider_version": provider.version,
            "evaluation_run_id": str(promoted.id),
            "reason": body.reason.strip(),
            "requested_by": actor.email,
            "params": body.params,
        },
        max_attempts=1,
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="model_provider_cache_prewarm_queued",
            entity_type="model_provider",
            entity_id=str(provider.id),
            details={
                "job_id": str(job.id),
                "reason": body.reason.strip(),
                "lane": body.lane,
                "engine_version": engine.version,
                "evaluation_run_id": str(promoted.id),
                "params": body.params,
            },
        )
    )
    await session.commit()
    await session.refresh(job)
    return job


@router.post(
    "/model-providers/{provider_id}/reset-circuit",
    response_model=schemas.ModelProviderOut,
)
async def reset_provider_circuit(
    provider_id: uuid.UUID,
    body: schemas.ProviderCircuitResetIn,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
):
    provider = await session.get(ModelProvider, provider_id, with_for_update=True)
    if provider is None:
        raise HTTPException(404, "provider not found")
    previous = {
        "health": provider.health,
        "consecutive_failures": provider.consecutive_failures,
        "circuit_open_until": (
            provider.circuit_open_until.isoformat() if provider.circuit_open_until else None
        ),
    }
    provider.consecutive_failures = 0
    provider.circuit_open_until = None
    provider.health = "healthy" if provider.readiness == "ready" else "unavailable"
    session.add(
        AuditEvent(
            actor=actor.email,
            action="model_provider_circuit_reset",
            entity_type="model_provider",
            entity_id=str(provider.id),
            details={"reason": body.reason.strip(), "previous": previous},
        )
    )
    await session.commit()
    await session.refresh(provider)
    return provider


@router.get("/routing-policies", response_model=list[schemas.RoutingPolicyOut])
async def list_routing_policies(
    session: AsyncSession = Depends(get_session),
):
    return list(
        (
            await session.execute(
                sa.select(RoutingPolicy).order_by(
                    RoutingPolicy.active.desc(),
                    RoutingPolicy.updated_at.desc(),
                )
            )
        ).scalars()
    )


@router.post(
    "/routing-policies",
    response_model=schemas.RoutingPolicyOut,
    status_code=201,
)
async def create_routing_policy(
    body: schemas.RoutingPolicyCreate,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
):
    _validate_capabilities([body.capability])
    provider_ids = {
        *body.fallback_provider_ids,
        *([body.preferred_provider_id] if body.preferred_provider_id is not None else []),
    }
    if provider_ids:
        found = set(
            (
                await session.execute(
                    sa.select(ModelProvider.id).where(ModelProvider.id.in_(provider_ids))
                )
            ).scalars()
        )
        if found != provider_ids:
            raise HTTPException(422, "routing policy references unknown providers")
    policy = RoutingPolicy(
        id=uuid.uuid4(),
        **(
            body.model_dump(exclude={"fallback_provider_ids"})
            | {"fallback_provider_ids": [str(value) for value in body.fallback_provider_ids]}
        ),
        created_by=actor.email,
    )
    session.add(policy)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="routing_policy_created",
            entity_type="routing_policy",
            entity_id=str(policy.id),
            details={
                "capability": policy.capability,
                "mode": body.mode,
                "project_id": str(policy.project_id) if policy.project_id else None,
            },
        )
    )
    await session.commit()
    return policy


@router.patch(
    "/routing-policies/{policy_id}",
    response_model=schemas.RoutingPolicyOut,
)
async def patch_routing_policy(
    policy_id: uuid.UUID,
    body: schemas.RoutingPolicyPatch,
    session: AsyncSession = Depends(get_session),
    actor: AuthenticatedUser = Depends(require_admin),
):
    policy = await session.get(RoutingPolicy, policy_id)
    if policy is None:
        raise HTTPException(404, "routing policy not found")
    changes = body.model_dump(exclude_unset=True)
    provider_ids = {
        *changes.get("fallback_provider_ids", []),
        *(
            [changes["preferred_provider_id"]]
            if changes.get("preferred_provider_id") is not None
            else []
        ),
    }
    if provider_ids:
        found = set(
            (
                await session.execute(
                    sa.select(ModelProvider.id).where(ModelProvider.id.in_(provider_ids))
                )
            ).scalars()
        )
        if found != provider_ids:
            raise HTTPException(422, "routing policy references unknown providers")
    if "fallback_provider_ids" in changes:
        changes["fallback_provider_ids"] = [
            str(value) for value in changes["fallback_provider_ids"]
        ]
    for key, value in changes.items():
        setattr(policy, key, value)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="routing_policy_updated",
            entity_type="routing_policy",
            entity_id=str(policy.id),
            details={"fields": sorted(changes)},
        )
    )
    await session.commit()
    await session.refresh(policy)
    return policy


@router.post("/routes/simulate", response_model=schemas.RouteSimulationOut)
async def simulate_route(
    body: schemas.RouteSimulationIn,
    session: AsyncSession = Depends(get_session),
):
    _validate_capabilities([body.capability])
    decision, selected = await provider_routing.simulate_route(
        session,
        capability=body.capability,
        project_id=body.project_id,
        context=body.context,
        request_id=body.request_id,
        persist=body.persist,
    )
    return {"decision": decision, "selected_provider": selected}


@router.get("/route-decisions", response_model=list[schemas.RouteDecisionOut])
async def list_route_decisions(
    capability: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    session: AsyncSession = Depends(get_session),
):
    statement = sa.select(RouteDecision).order_by(RouteDecision.created_at.desc())
    if capability:
        statement = statement.where(RouteDecision.capability == capability)
    return list((await session.execute(statement.limit(limit))).scalars())


@router.get("/provider-usage")
async def provider_usage_report(session: AsyncSession = Depends(get_session)):
    rows = (
        await session.execute(
            sa.select(
                ModelProvider.key,
                ProviderUsage.capability,
                sa.func.count(ProviderUsage.id),
                sa.func.coalesce(sa.func.sum(ProviderUsage.units), 0),
                sa.func.coalesce(sa.func.sum(ProviderUsage.cost), 0),
                sa.func.avg(ProviderUsage.latency_ms),
                sa.func.count(ProviderUsage.id).filter(ProviderUsage.success.is_(False)),
            )
            .join(ModelProvider, ModelProvider.id == ProviderUsage.provider_id)
            .group_by(ModelProvider.key, ProviderUsage.capability)
            .order_by(ModelProvider.key, ProviderUsage.capability)
        )
    ).all()
    return [
        {
            "provider_key": key,
            "capability": capability,
            "requests": requests,
            "units": float(units),
            "cost": float(cost),
            "average_latency_ms": float(latency) if latency is not None else None,
            "failures": failures,
        }
        for key, capability, requests, units, cost, latency, failures in rows
    ]
