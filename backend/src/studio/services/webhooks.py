"""Transaction-coupled signed webhook enqueueing and bounded delivery."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import socket
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from studio.core.config import Settings
from studio.core.logging import get_logger
from studio.db.models import WebhookDelivery, WebhookEndpoint

log = get_logger("studio.webhooks")

EVENT_TYPES = frozenset(
    {
        "*",
        "asset",
        "delivery",
        "face_replacement",
        "identity",
        "job",
        "media",
        "render",
        "review",
        "revision",
        "speakers",
        "timeline",
        "voice_lab",
        "workflow",
    }
)
MAX_ATTEMPTS = 10


def validate_endpoint_url(value: str, *, allow_private: bool = False) -> str:
    """Reject unsafe webhook destinations before they reach the worker."""

    url = value.strip()
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("webhook URL must use HTTPS")
    if not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("webhook URL must have a host and no credentials or fragment")
    try:
        _ = parsed.port
    except ValueError:
        raise ValueError("webhook URL has an invalid port") from None
    if parsed.scheme != "https" and not allow_private:
        raise ValueError("webhook URL must use HTTPS")
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        address = None
    if address is not None and not address.is_global and not allow_private:
        raise ValueError("webhook URL must use a public destination")
    return url


async def _validate_resolved_destination(url: str) -> None:
    """Prevent production deliveries to DNS names that resolve off the public internet."""

    parsed = urlsplit(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    addresses = await asyncio.to_thread(
        socket.getaddrinfo,
        parsed.hostname,
        port,
        type=socket.SOCK_STREAM,
    )
    if not addresses:
        raise ValueError("webhook destination did not resolve")
    for address in addresses:
        value = ipaddress.ip_address(address[4][0])
        if not value.is_global:
            raise ValueError("webhook destination resolved to a non-public address")


def endpoint_secret(settings: Settings, endpoint: WebhookEndpoint) -> str:
    material = f"webhook:{endpoint.id}:v{endpoint.secret_version}".encode()
    digest = hmac.new(
        settings.secret_key.get_secret_value().encode(),
        material,
        hashlib.sha256,
    ).digest()
    return "whsec_" + base64.urlsafe_b64encode(digest).decode().rstrip("=")


def canonical_payload(payload: dict) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def signature(
    secret: str,
    timestamp: int,
    body: bytes,
) -> str:
    signed = str(timestamp).encode("ascii") + b"." + body
    return "v1=" + hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()


async def enqueue(
    session: AsyncSession,
    event_type: str,
    data: dict,
) -> uuid.UUID:
    event_id = uuid.uuid4()
    created_at = datetime.now(UTC)
    payload = {
        "id": str(event_id),
        "type": event_type,
        "created_at": created_at.isoformat(),
        "data": data,
    }
    endpoints = list(
        (
            await session.execute(
                sa.select(WebhookEndpoint).where(
                    WebhookEndpoint.is_active.is_(True),
                    sa.or_(
                        WebhookEndpoint.event_types.contains([event_type]),
                        WebhookEndpoint.event_types.contains(["*"]),
                    ),
                )
            )
        ).scalars()
    )
    for endpoint in endpoints:
        session.add(
            WebhookDelivery(
                event_id=event_id,
                endpoint_id=endpoint.id,
                event_type=event_type,
                payload=payload,
                next_attempt_at=created_at,
            )
        )
    return event_id


class WebhookDispatcher:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
    ):
        self.session_factory = session_factory
        self.settings = settings

    async def run(self) -> None:
        while True:
            try:
                delivered = await self.deliver_once()
                if not delivered:
                    await asyncio.sleep(self.settings.webhook_poll_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("webhook dispatcher iteration failed")
                await asyncio.sleep(self.settings.webhook_poll_seconds)

    async def deliver_once(
        self,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> bool:
        claimed = await self._claim()
        if claimed is None:
            return False
        delivery, endpoint = claimed
        body = canonical_payload(delivery.payload)
        timestamp = int(datetime.now(UTC).timestamp())
        secret = endpoint_secret(self.settings, endpoint)
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "Identity-Media-Studio-Webhooks/1",
            "X-Studio-Webhook-Id": str(delivery.event_id),
            "X-Studio-Webhook-Delivery": str(delivery.id),
            "X-Studio-Webhook-Timestamp": str(timestamp),
            "X-Studio-Webhook-Signature": signature(secret, timestamp, body),
        }
        owned_client = client is None
        if owned_client:
            client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    self.settings.webhook_timeout_seconds,
                    connect=min(10.0, self.settings.webhook_timeout_seconds),
                ),
                follow_redirects=False,
                trust_env=False,
            )
        try:
            assert client is not None
            if self.settings.environment == "prod":
                await _validate_resolved_destination(endpoint.url)
            response = await client.post(endpoint.url, content=body, headers=headers)
            success = 200 <= response.status_code < 300
            await self._finish(
                delivery.id,
                endpoint.id,
                success=success,
                response_status=response.status_code,
                response_body=response.text[:2000],
                error="" if success else f"HTTP {response.status_code}",
            )
        except Exception as exc:
            await self._finish(
                delivery.id,
                endpoint.id,
                success=False,
                response_status=None,
                response_body="",
                error=str(exc)[:2000],
            )
        finally:
            if owned_client and client is not None:
                await client.aclose()
        return True

    async def _claim(
        self,
    ) -> tuple[WebhookDelivery, WebhookEndpoint] | None:
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            stale_before = now - timedelta(
                seconds=max(60, self.settings.webhook_timeout_seconds * 4)
            )
            await session.execute(
                sa.update(WebhookDelivery)
                .where(
                    WebhookDelivery.status == "delivering",
                    WebhookDelivery.last_attempt_at < stale_before,
                )
                .values(
                    status="failed",
                    next_attempt_at=now,
                    error="delivery lease expired before completion",
                )
            )
            delivery = await session.scalar(
                sa.select(WebhookDelivery)
                .join(WebhookEndpoint, WebhookEndpoint.id == WebhookDelivery.endpoint_id)
                .where(
                    WebhookEndpoint.is_active.is_(True),
                    WebhookDelivery.status.in_(["pending", "failed"]),
                    WebhookDelivery.attempts < MAX_ATTEMPTS,
                    WebhookDelivery.next_attempt_at <= now,
                )
                .order_by(
                    WebhookDelivery.next_attempt_at,
                    WebhookDelivery.created_at,
                    WebhookDelivery.id,
                )
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if delivery is None:
                return None
            endpoint = await session.get(WebhookEndpoint, delivery.endpoint_id)
            if endpoint is None:
                return None
            delivery.status = "delivering"
            delivery.attempts += 1
            delivery.last_attempt_at = now
            await session.commit()
            return delivery, endpoint

    async def _finish(
        self,
        delivery_id: uuid.UUID,
        endpoint_id: uuid.UUID,
        *,
        success: bool,
        response_status: int | None,
        response_body: str,
        error: str,
    ) -> None:
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            delivery = await session.get(
                WebhookDelivery,
                delivery_id,
                with_for_update=True,
            )
            endpoint = await session.get(WebhookEndpoint, endpoint_id)
            if delivery is None:
                return
            delivery.response_status = response_status
            delivery.response_body = response_body
            delivery.error = error
            if success:
                delivery.status = "delivered"
                if endpoint is not None:
                    endpoint.last_delivery_at = now
            else:
                delivery.status = "failed"
                delay_seconds = min(3600, 2 ** min(delivery.attempts, 12))
                delivery.next_attempt_at = now + timedelta(seconds=delay_seconds)
            await session.commit()
