"""Engine selection policy: explicit request > configured default > first available engine.

Only providers with a promoted passing evaluation are eligible. Route decisions preserve
the considered candidates and reasons; requested-but-unavailable providers fail loudly.
"""

import asyncio
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings
from studio.db.models import Job
from studio.engines.base import BaseEngine, EngineTask, Secrets
from studio.engines.registry import EngineRegistry
from studio.services import provider_routing
from studio.services import settings as settings_svc


class EngineUnavailable(RuntimeError):
    def __init__(self, engine: BaseEngine, reason: str, guidance: list[str]):
        self.engine_id = engine.id
        self.guidance = guidance
        super().__init__(f"engine {engine.id!r} unavailable: {reason}")


async def select_engine(
    session: AsyncSession,
    registry: EngineRegistry,
    task: EngineTask,
    settings: Settings,
    requested_id: str | None = None,
    *,
    project_id: uuid.UUID | None = None,
    routing_context: dict | None = None,
    request_id: str | None = None,
    job_id: uuid.UUID | None = None,
    persist: bool = True,
) -> tuple[BaseEngine, Secrets]:
    secrets = await settings_svc.resolve_secrets(session, settings)
    await provider_routing.sync_registry(session, registry, secrets)
    default_id = await settings_svc.get_engine_default(session, task)
    selected_id = requested_id or default_id
    if selected_id:
        try:
            configured = registry.get(selected_id)
        except KeyError:
            raise RuntimeError(f"configured provider {selected_id!r} is not registered") from None
        if configured.task != task:
            raise ValueError(
                f"engine {selected_id!r} is a {configured.task.value} engine, not {task.value}"
            )
    job = await session.get(Job, job_id) if job_id else None
    context = _routing_context_from_job(job)
    context.update(routing_context or {})
    if selected_id:
        context["requested_provider_key"] = selected_id
    decision, provider = await provider_routing.simulate_route(
        session,
        capability=task.value,
        project_id=project_id,
        context=context,
        request_id=request_id or (f"job:{job_id}:{task.value}" if job_id else None),
        persist=persist,
        consume=bool(persist and job is not None),
    )
    if persist and job is not None:
        route_ids = [str(value) for value in (job.route_decision_ids or [])]
        if str(decision.id) not in route_ids:
            job.route_decision_ids = [*route_ids, str(decision.id)]
        by_attempt = dict((job.payload or {}).get("_route_decisions_by_attempt") or {})
        attempt_key = str(max(1, job.attempts))
        attempt_ids = list(by_attempt.get(attempt_key) or [])
        if str(decision.id) not in attempt_ids:
            by_attempt[attempt_key] = [*attempt_ids, str(decision.id)]
        payload = dict(job.payload or {})
        payload["_route_decisions_by_attempt"] = by_attempt
        job.payload = payload
        if provider is not None:
            provider_routing.apply_job_retry_policy(job, provider)
        await session.commit()
    if provider is None:
        detail = "; ".join(
            f"{item['provider_key']}: {', '.join(item['reasons'])}" for item in decision.candidates
        )
        raise RuntimeError(
            f"no evaluated provider eligible for {task.value}" + (f" ({detail})" if detail else "")
        )
    engine = registry.get(provider.key)
    status = await asyncio.to_thread(engine.status, secrets)
    if not status.available:
        raise EngineUnavailable(engine, status.reason, status.guidance)
    return engine, secrets


def _routing_context_from_job(job: Job | None) -> dict:
    """Add the job identity to material, hashed routing inputs."""
    if job is None:
        return {}
    return {"job_id": str(job.id)}


async def engines_overview(
    session: AsyncSession, registry: EngineRegistry, settings: Settings
) -> list[dict]:
    secrets = await settings_svc.resolve_secrets(session, settings)
    defaults = {task: await settings_svc.get_engine_default(session, task) for task in EngineTask}
    out = []
    for engine in registry.all():
        status = await asyncio.to_thread(engine.status, secrets)
        out.append(
            {
                "id": engine.id,
                "task": engine.task.value,
                "display_name": engine.display_name,
                "description": engine.description,
                "local": engine.local,
                "available": status.available,
                "reason": status.reason,
                "guidance": status.guidance or engine.setup,
                "is_default": defaults.get(engine.task) == engine.id,
            }
        )
    return out
