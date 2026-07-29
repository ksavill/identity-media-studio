"""Shared fixed-window rate limits without retaining raw network or account values."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import math
from dataclasses import dataclass
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings
from studio.db.models import RateLimitBucket


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    count: int
    remaining: int
    reset_epoch: int
    retry_after_seconds: int


def fixed_window(epoch_seconds: float, window_seconds: int) -> tuple[int, int]:
    if window_seconds <= 0 or not math.isfinite(epoch_seconds):
        raise ValueError("rate-limit window and time must be positive and finite")
    start = math.floor(epoch_seconds / window_seconds) * window_seconds
    return start, start + window_seconds


def opaque_scope_hash(settings: Settings, namespace: str, value: str) -> str:
    namespace = namespace.strip().lower()
    if not namespace or len(namespace) > 64:
        raise ValueError("rate-limit namespace must contain 1-64 characters")
    material = f"{namespace}\0{value.strip().lower()}".encode()
    return hmac.new(
        settings.secret_key.get_secret_value().encode("utf-8"),
        material,
        hashlib.sha256,
    ).hexdigest()


def network_scope_value(client_host: str | None) -> str:
    value = (client_host or "unknown").strip()
    try:
        return ipaddress.ip_address(value).compressed
    except ValueError:
        return value.lower()[:200] or "unknown"


async def consume(
    session: AsyncSession,
    *,
    scope_hash: str,
    category: str,
    limit: int,
    window_seconds: int,
    now: datetime | None = None,
) -> RateLimitDecision:
    if len(scope_hash) != 64 or any(char not in "0123456789abcdef" for char in scope_hash):
        raise ValueError("rate-limit scope hash must be lowercase SHA-256")
    category = category.strip().lower()
    if not category or len(category) > 64:
        raise ValueError("rate-limit category must contain 1-64 characters")
    if limit <= 0:
        raise ValueError("rate-limit count must be positive")
    current = now or datetime.now(UTC)
    window_start, reset_epoch = fixed_window(current.timestamp(), window_seconds)
    statement = (
        insert(RateLimitBucket)
        .values(
            scope_hash=scope_hash,
            category=category,
            window_start_epoch=window_start,
            count=1,
        )
        .on_conflict_do_update(
            index_elements=[
                RateLimitBucket.scope_hash,
                RateLimitBucket.category,
                RateLimitBucket.window_start_epoch,
            ],
            set_={
                "count": RateLimitBucket.count + 1,
                "updated_at": sa.func.now(),
            },
        )
        .returning(RateLimitBucket.count)
    )
    count = int((await session.execute(statement)).scalar_one())
    retry_after = max(1, math.ceil(reset_epoch - current.timestamp()))
    return RateLimitDecision(
        allowed=count <= limit,
        limit=limit,
        count=count,
        remaining=max(0, limit - count),
        reset_epoch=reset_epoch,
        retry_after_seconds=retry_after,
    )


async def clear_scope(
    session: AsyncSession,
    *,
    scope_hash: str,
    category: str,
) -> None:
    await session.execute(
        sa.delete(RateLimitBucket).where(
            RateLimitBucket.scope_hash == scope_hash,
            RateLimitBucket.category == category,
        )
    )


async def prune_expired(
    session: AsyncSession,
    *,
    now: datetime | None = None,
    retention_seconds: int = 172_800,
) -> int:
    current_epoch = int((now or datetime.now(UTC)).timestamp())
    result = await session.execute(
        sa.delete(RateLimitBucket).where(
            RateLimitBucket.window_start_epoch < current_epoch - retention_seconds
        )
    )
    return int(result.rowcount or 0)
