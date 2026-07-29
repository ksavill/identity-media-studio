"""Runtime settings & secrets: DB values (set via the UI) override environment."""

import base64
import hashlib
import hmac
import secrets

import sqlalchemy as sa
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings
from studio.core.secrets import resolve_secret_value
from studio.db.models import Setting
from studio.engines.base import EngineTask, Secrets

SECRET_KEYS = {"hf_token", "openai_api_key"}
PROCESSING_KEYS = {"processing.diarization_provider"}
KNOWN_KEYS = SECRET_KEYS | PROCESSING_KEYS | {f"engine_default.{t.value}" for t in EngineTask}
_ENCRYPTED_PREFIX = "enc:v1:"
_KEY_CONTEXT = b"identity-media-studio/database-settings/v1"


def _secret_key(settings: Settings) -> bytes:
    return hmac.new(
        settings.secret_key.get_secret_value().encode("utf-8"),
        _KEY_CONTEXT,
        hashlib.sha256,
    ).digest()


def _encrypt(settings: Settings, key: str, value: str) -> str:
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(_secret_key(settings)).encrypt(
        nonce,
        value.encode("utf-8"),
        key.encode("utf-8"),
    )
    payload = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii").rstrip("=")
    return f"{_ENCRYPTED_PREFIX}{payload}"


def _decrypt(settings: Settings, key: str, value: str) -> str:
    if not value.startswith(_ENCRYPTED_PREFIX):
        return value
    encoded = value.removeprefix(_ENCRYPTED_PREFIX)
    try:
        payload = base64.b64decode(
            encoded + "=" * (-len(encoded) % 4),
            altchars=b"-_",
            validate=True,
        )
        if base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=") != encoded:
            raise ValueError("non-canonical ciphertext")
        return AESGCM(_secret_key(settings)).decrypt(
            payload[:12],
            payload[12:],
            key.encode("utf-8"),
        ).decode("utf-8")
    except (InvalidTag, ValueError, UnicodeDecodeError) as exc:
        raise RuntimeError(f"database secret {key!r} cannot be decrypted") from exc


async def get_setting(session: AsyncSession, key: str) -> str | None:
    row = await session.get(Setting, key)
    return row.value if row else None


async def set_setting(
    session: AsyncSession,
    key: str,
    value: str | None,
    *,
    settings: Settings | None = None,
) -> None:
    if key not in KNOWN_KEYS:
        raise ValueError(f"unknown setting {key!r}")
    if key == "processing.diarization_provider" and value not in {None, "", "local", "openai"}:
        raise ValueError("diarization provider must be 'local' or 'openai'")
    row = await session.get(Setting, key)
    if value is None or value == "":
        if row:
            await session.delete(row)
        return
    stored_value = value
    if key in SECRET_KEYS:
        if settings is None:
            raise ValueError("application settings are required to store a secret")
        stored_value = _encrypt(settings, key, value)
    if row:
        row.value = stored_value
    else:
        session.add(Setting(key=key, value=stored_value, is_secret=key in SECRET_KEYS))


async def encrypt_legacy_secrets(
    session: AsyncSession,
    settings: Settings,
) -> int:
    rows = list(
        (
            await session.execute(
                sa.select(Setting).where(Setting.key.in_(SECRET_KEYS))
            )
        ).scalars()
    )
    migrated = 0
    for row in rows:
        if not row.value.startswith(_ENCRYPTED_PREFIX):
            row.value = _encrypt(settings, row.key, row.value)
            row.is_secret = True
            migrated += 1
    return migrated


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
            value = "••••"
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
    if hf:
        hf = _decrypt(settings, "hf_token", hf)
    if not hf and settings.hf_token:
        hf = settings.hf_token.get_secret_value()
    openai = await get_setting(session, "openai_api_key")
    if openai:
        openai = _decrypt(settings, "openai_api_key", openai)
    if not openai and settings.openai_api_key:
        openai = settings.openai_api_key.get_secret_value()
    # Values may be vault/file/env references (see studio.core.secrets); resolve them to
    # the actual secret material before handing them to engines.
    return {
        "hf_token": resolve_secret_value(hf),
        "openai_api_key": resolve_secret_value(openai),
    }


async def get_engine_default(session: AsyncSession, task: EngineTask) -> str | None:
    return await get_setting(session, f"engine_default.{task.value}")
