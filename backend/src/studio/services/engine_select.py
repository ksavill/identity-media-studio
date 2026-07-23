"""Engine selection policy: explicit request > configured default > first available engine.

Requested-but-unavailable engines fail loudly with setup guidance. If no registered
engine is ready, processing fails instead of substituting synthetic output.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings
from studio.engines.base import BaseEngine, EngineTask, Secrets
from studio.engines.registry import EngineRegistry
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
) -> tuple[BaseEngine, Secrets]:
    secrets = await settings_svc.resolve_secrets(session, settings)

    if requested_id:
        engine = registry.get(requested_id)
        if engine.task != task:
            raise ValueError(f"engine {requested_id!r} is a {engine.task.value} engine, not {task.value}")
        status = engine.status(secrets)
        if not status.available:
            raise EngineUnavailable(engine, status.reason, status.guidance)
        return engine, secrets

    default_id = await settings_svc.get_engine_default(session, task)
    candidates = registry.for_task(task)
    if default_id:
        candidates = sorted(candidates, key=lambda e: e.id != default_id)
    unavailable: list[str] = []
    for engine in candidates:
        status = engine.status(secrets)
        if status.available:
            return engine, secrets
        unavailable.append(f"{engine.id}: {status.reason or 'unavailable'}")
    detail = "; ".join(unavailable) if unavailable else "no engine registered"
    raise RuntimeError(f"no available engine for task {task.value} ({detail})")


async def engines_overview(
    session: AsyncSession, registry: EngineRegistry, settings: Settings
) -> list[dict]:
    secrets = await settings_svc.resolve_secrets(session, settings)
    defaults = {
        task: await settings_svc.get_engine_default(session, task) for task in EngineTask
    }
    out = []
    for engine in registry.all():
        status = engine.status(secrets)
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
