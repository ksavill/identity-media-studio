"""Creation and verification of one-time-revealed Studio API tokens."""

import hashlib
import secrets
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import ApiToken, ServiceAccount, User

TOKEN_PREFIX = "studio_pat_"
VALID_SCOPES = {
    "projects:read",
    "projects:write",
    "media:read",
    "media:write",
    "processing:write",
    "rendering:write",
    "identities:read",
    "identities:review",
    "identities:admin",
    "audit:read",
    "audit:admin",
    "storage:read",
    "storage:admin",
    "models:read",
    "models:admin",
    "automation:read",
    "automation:write",
}
DEFAULT_SCOPES = sorted(VALID_SCOPES)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def create_secret() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


async def verify(
    session: AsyncSession, secret: str, *, update_last_used: bool = True
) -> tuple[ApiToken, User | ServiceAccount] | None:
    if not secret.startswith(TOKEN_PREFIX):
        return None
    token = (
        await session.execute(sa.select(ApiToken).where(ApiToken.token_hash == _digest(secret)))
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if token is None or token.revoked_at is not None:
        return None
    if token.expires_at is not None and token.expires_at <= now:
        return None
    if token.service_account_id is not None:
        principal = await session.get(ServiceAccount, token.service_account_id)
        if principal is None or not principal.is_active:
            return None
    else:
        principal = await session.get(User, token.created_by_id)
        if principal is None or not principal.is_active:
            return None
    if update_last_used:
        token.last_used_at = now
        if isinstance(principal, ServiceAccount):
            principal.last_used_at = now
        await session.commit()
    return token, principal


def hash_secret(secret: str) -> str:
    return _digest(secret)


def normalize_scopes(scopes: list[str]) -> list[str]:
    selected = sorted(set(scopes))
    invalid = set(selected) - VALID_SCOPES
    if invalid:
        raise ValueError(f"unknown scopes: {sorted(invalid)}")
    if not selected:
        raise ValueError("at least one scope is required")
    return selected
