"""Actor-bound search-feedback tokens and privacy-bounded telemetry helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import SearchQueryEvent

TOKEN_TTL = timedelta(days=7)
_TOKEN_CONTEXT = b"identity-media-studio/search-feedback/v1"
SUPPORTED_KINDS = frozenset(
    {
        "project",
        "media",
        "transcript",
        "identity",
        "appearance",
        "metadata",
        "caption",
        "provenance",
    }
)


class FeedbackTokenError(ValueError):
    pass


@dataclass(frozen=True)
class FeedbackToken:
    query_event_id: uuid.UUID
    user_id: uuid.UUID
    result_kind: str
    result_entity_id: str
    rank: int
    issued_at: datetime


def _key(secret: str) -> bytes:
    return hmac.new(secret.encode("utf-8"), _TOKEN_CONTEXT, hashlib.sha256).digest()


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _decode(value: str) -> bytes:
    decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if _encode(decoded) != value:
        raise ValueError("non-canonical base64url encoding")
    return decoded


def query_digest(secret: str, public_query_hash: str) -> str:
    """Make the retained query grouping deployment-specific and non-enumerable."""
    if len(public_query_hash) != 64:
        raise ValueError("public query hash must contain 64 hexadecimal characters")
    try:
        bytes.fromhex(public_query_hash)
    except ValueError:
        raise ValueError("public query hash must be hexadecimal") from None
    return hmac.new(
        _key(secret),
        f"query:{public_query_hash}".encode("ascii"),
        hashlib.sha256,
    ).hexdigest()


def sign_token(
    secret: str,
    *,
    query_event_id: uuid.UUID,
    user_id: uuid.UUID,
    result_kind: str,
    result_entity_id: str,
    rank: int,
    now: datetime | None = None,
) -> str:
    if result_kind not in SUPPORTED_KINDS:
        raise ValueError("unsupported search result kind")
    if not result_entity_id or len(result_entity_id) > 64:
        raise ValueError("result entity id must contain 1-64 characters")
    if rank < 1 or rank > 100_000:
        raise ValueError("result rank must be between 1 and 100,000")
    issued_at = (now or datetime.now(UTC)).astimezone(UTC)
    payload = json.dumps(
        {
            "v": 1,
            "e": str(query_event_id),
            "u": str(user_id),
            "k": result_kind,
            "i": result_entity_id,
            "r": rank,
            "t": int(issued_at.timestamp()),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    signature = hmac.new(_key(secret), payload, hashlib.sha256).digest()
    return f"{_encode(payload)}.{_encode(signature)}"


def verify_token(
    secret: str,
    token: str,
    *,
    user_id: uuid.UUID,
    now: datetime | None = None,
) -> FeedbackToken:
    try:
        encoded_payload, encoded_signature = token.split(".", 1)
        payload = _decode(encoded_payload)
        signature = _decode(encoded_signature)
        expected = hmac.new(_key(secret), payload, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            raise FeedbackTokenError("search feedback token signature is invalid")
        data = json.loads(payload)
        if data.get("v") != 1:
            raise FeedbackTokenError("search feedback token version is unsupported")
        parsed = FeedbackToken(
            query_event_id=uuid.UUID(str(data["e"])),
            user_id=uuid.UUID(str(data["u"])),
            result_kind=str(data["k"]),
            result_entity_id=str(data["i"]),
            rank=int(data["r"]),
            issued_at=datetime.fromtimestamp(int(data["t"]), tz=UTC),
        )
    except FeedbackTokenError:
        raise
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        raise FeedbackTokenError("search feedback token is malformed") from None
    current = (now or datetime.now(UTC)).astimezone(UTC)
    if parsed.user_id != user_id:
        raise FeedbackTokenError("search feedback token belongs to another user")
    if parsed.result_kind not in SUPPORTED_KINDS:
        raise FeedbackTokenError("search feedback token has an unsupported result kind")
    if not parsed.result_entity_id or len(parsed.result_entity_id) > 64:
        raise FeedbackTokenError("search feedback token has an invalid result id")
    if parsed.rank < 1 or parsed.rank > 100_000:
        raise FeedbackTokenError("search feedback token has an invalid rank")
    if parsed.issued_at > current + timedelta(minutes=5):
        raise FeedbackTokenError("search feedback token was issued in the future")
    if current - parsed.issued_at > TOKEN_TTL:
        raise FeedbackTokenError("search feedback token has expired")
    return parsed


async def prune(session: AsyncSession, *, retention_days: int) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    result = await session.execute(
        sa.delete(SearchQueryEvent).where(SearchQueryEvent.created_at < cutoff)
    )
    await session.commit()
    return int(getattr(result, "rowcount", 0) or 0)
