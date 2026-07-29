"""Opaque, context-bound HMAC cursors for stable keyset pagination."""

import base64
import hashlib
import hmac
import json
from typing import Any


class CursorError(ValueError):
    """A cursor is malformed, tampered with, or belongs to another query."""


def context_hash(context: dict[str, Any]) -> str:
    canonical = json.dumps(
        context,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def encode_cursor(
    *,
    context: dict[str, Any],
    sort_value: Any,
    row_id: str,
    secret: str,
) -> str:
    payload = json.dumps(
        {
            "v": 1,
            "context": context_hash(context),
            "sort_value": sort_value,
            "id": row_id,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    encoded = base64.urlsafe_b64encode(payload).rstrip(b"=")
    signature = hmac.new(secret.encode("utf-8"), encoded, hashlib.sha256).digest()
    return (
        encoded.decode("ascii")
        + "."
        + base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
    )


def decode_cursor(
    value: str,
    *,
    context: dict[str, Any],
    secret: str,
) -> dict[str, Any]:
    try:
        encoded_text, signature_text = value.split(".", 1)
        encoded = encoded_text.encode("ascii")
        signature = base64.urlsafe_b64decode(signature_text + "=" * (-len(signature_text) % 4))
        expected = hmac.new(secret.encode("utf-8"), encoded, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            raise CursorError("cursor signature is invalid")
        payload = json.loads(
            base64.urlsafe_b64decode(encoded_text + "=" * (-len(encoded_text) % 4))
        )
    except CursorError:
        raise
    except Exception:
        raise CursorError("cursor is malformed") from None
    if (
        payload.get("v") != 1
        or payload.get("context") != context_hash(context)
        or not payload.get("id")
        or "sort_value" not in payload
    ):
        raise CursorError("cursor does not belong to this filtered query")
    return payload
