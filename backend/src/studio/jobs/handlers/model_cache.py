"""Worker-local model-cache prewarming."""

import asyncio
import uuid

from studio.db.models import (
    AuditEvent,
    EvaluationRun,
    EvaluationRunStatus,
    Job,
    ModelProvider,
    ProviderDeployment,
    ProviderLifecycle,
)
from studio.jobs.context import JobContext
from studio.services import settings as settings_svc


async def handle_prewarm_model(ctx: JobContext) -> None:
    payload = dict(ctx.job.payload or {})
    provider_id = uuid.UUID(str(payload["provider_id"]))
    await ctx.progress(0.05, "revalidating provider evaluation and runtime")
    async with ctx.session_factory() as session:
        provider = await session.get(ModelProvider, provider_id)
        if provider is None:
            raise RuntimeError("prewarm provider no longer exists")
        if (
            provider.deployment != ProviderDeployment.LOCAL
            or provider.lifecycle != ProviderLifecycle.ACTIVE
            or not provider.enabled
            or provider.promoted_evaluation_run_id is None
        ):
            raise RuntimeError("prewarm provider is no longer active and enabled")
        evaluation = await session.get(
            EvaluationRun,
            provider.promoted_evaluation_run_id,
        )
        if (
            evaluation is None
            or evaluation.provider_id != provider.id
            or evaluation.status != EvaluationRunStatus.PASSED
            or evaluation.shadow
            or evaluation.reviewed_at is None
            or evaluation.evidence_status not in {"complete", "conformance"}
            or str(evaluation.id) != str(payload.get("evaluation_run_id"))
        ):
            raise RuntimeError("prewarm evaluation evidence changed after dispatch")
        if provider.key != payload.get("provider_key"):
            raise RuntimeError("prewarm provider key changed after dispatch")
        if provider.version != payload.get("provider_version"):
            raise RuntimeError("prewarm provider version changed after dispatch")
        secrets = await settings_svc.resolve_secrets(session, ctx.settings)

    try:
        engine = ctx.engines.get(provider.key)
    except KeyError:
        raise RuntimeError("prewarm runtime adapter is not registered in this worker") from None
    if engine.version != provider.version:
        raise RuntimeError("prewarm runtime version does not match the active provider")
    if not engine.supports_prewarm or engine.cache_status() is None:
        raise RuntimeError("prewarm runtime adapter does not support prewarming")
    readiness = engine.status(secrets)
    if not readiness.available:
        raise RuntimeError(f"prewarm runtime adapter is unavailable: {readiness.reason}")

    await ctx.progress(0.2, f"loading {provider.key} into this worker cache")
    cache = await asyncio.to_thread(
        engine.prewarm,
        secrets,
        dict(payload.get("params") or {}),
    )
    if not cache.loaded or cache.entries < 1:
        raise RuntimeError("prewarm adapter returned without a loaded cache")
    result = {
        "loaded": cache.loaded,
        "entries": cache.entries,
        "capacity": cache.capacity,
        "policy": cache.policy,
        "identity": cache.identity,
        "scope": "worker_process",
    }
    async with ctx.session_factory() as session:
        job = await session.get(Job, ctx.job.id, with_for_update=True)
        if job is None:
            raise RuntimeError("prewarm job no longer exists")
        job.payload = {**dict(job.payload or {}), "result": result}
        session.add(
            AuditEvent(
                actor=str(payload.get("requested_by") or "system:model-prewarm"),
                action="model_provider_cache_prewarmed",
                entity_type="model_provider",
                entity_id=str(provider.id),
                details={
                    "job_id": str(ctx.job.id),
                    "reason": str(payload.get("reason") or ""),
                    "engine_version": engine.version,
                    "evaluation_run_id": str(evaluation.id),
                    "cache": result,
                },
            )
        )
        await session.commit()
    await ctx.progress(0.98, f"{provider.key} cache loaded in this worker")
