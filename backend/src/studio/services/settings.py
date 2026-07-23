"""Runtime settings & secrets: DB values (set via the UI) override environment."""

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings
from studio.db.models import Setting
from studio.engines.base import EngineTask, Secrets

SECRET_KEYS = {"hf_token", "openai_api_key"}
PROCESSING_KEYS = {"processing.diarization_provider"}
KNOWN_KEYS = SECRET_KEYS | PROCESSING_KEYS | {f"engine_default.{t.value}" for t in EngineTask}


async def get_setting(session: AsyncSession, key: str) -> str | None:
    row = await session.get(Setting, key)
    return row.value if row else None


async def set_setting(session: AsyncSession, key: str, value: str | None) -> None:
    if key not in KNOWN_KEYS:
        raise ValueError(f"unknown setting {key!r}")
    if key == "processing.diarization_provider" and value not in {None, "", "local", "openai"}:
        raise ValueError("diarization provider must be 'local' or 'openai'")
    row = await session.get(Setting, key)
    if value is None or value == "":
        if row:
            await session.delete(row)
        return
    if row:
        row.value = value
    else:
        session.add(Setting(key=key, value=value, is_secret=key in SECRET_KEYS))


async def masked_settings(session: AsyncSession, settings: Settings) -> dict[str, dict]:
    rows = {r.key: r for r in (await session.execute(sa.select(Setting))).scalars()}
    out: dict[str, dict] = {}
    for key in sorted(KNOWN_KEYS):
        row = rows.get(key)
        env_fallback = None
        if key == "hf_token" and settings.hf_token:
            env_fallback = "env"
        if key == "openai_api_key" and settings.openai_api_key:
            env_fallback = "env"
        configured = row is not None or env_fallback is not None
        value: str | None
        if row is None:
            value = None
        elif key in SECRET_KEYS:
            value = f"•••{row.value[-4:]}" if len(row.value) > 4 else "•••"
        else:
            value = row.value
        out[key] = {
            "configured": configured,
            "value": value,
            "source": "db" if row else env_fallback,
            "secret": key in SECRET_KEYS,
        }
    return out


async def resolve_secrets(session: AsyncSession, settings: Settings) -> Secrets:
    hf = await get_setting(session, "hf_token")
    if not hf and settings.hf_token:
        hf = settings.hf_token.get_secret_value()
    openai = await get_setting(session, "openai_api_key")
    if not openai and settings.openai_api_key:
        openai = settings.openai_api_key.get_secret_value()
    return {"hf_token": hf, "openai_api_key": openai}


async def get_engine_default(session: AsyncSession, task: EngineTask) -> str | None:
    return await get_setting(session, f"engine_default.{task.value}")
