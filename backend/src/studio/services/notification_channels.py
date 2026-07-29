"""Encrypted, retryable Slack and Teams notification delivery."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import os
import socket
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import sqlalchemy as sa
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from studio.core.config import Settings
from studio.core.logging import get_logger
from studio.db.models import (
    AuditEvent,
    Notification,
    NotificationChannelDelivery,
    NotificationChannelEndpoint,
)

log = get_logger("studio.notification_channels")

PLATFORMS = ("slack", "teams")
MAX_ATTEMPTS = 8
_SLACK_HOSTS = frozenset({"hooks.slack.com", "hooks.slack-gov.com"})
_TEAMS_HOST_SUFFIXES = (
    ".logic.azure.com",
    ".logic.azure.us",
    ".logic.azure.cn",
    ".environment.api.powerplatform.com",
    ".environment.api.powerplatform.us",
    ".environment.api.powerplatform.cn",
)
_ENCRYPTION_PREFIX = "v1."


class ChannelConfigurationError(ValueError):
    pass


@dataclass(frozen=True)
class ChannelDeliveryItem:
    delivery_id: uuid.UUID
    notification_id: uuid.UUID
    endpoint_id: uuid.UUID
    user_id: uuid.UUID
    platform: str
    attempts: int
    encrypted_url: str
    title: str
    body: str
    link_path: str
    event_type: str


def validate_platform(value: str) -> str:
    platform = value.strip().casefold()
    if platform not in PLATFORMS:
        raise ChannelConfigurationError("platform must be slack or teams")
    return platform


def _valid_teams_host(host: str) -> bool:
    return any(host.endswith(suffix) for suffix in _TEAMS_HOST_SUFFIXES)


def validate_destination_url(platform: str, value: str) -> str:
    """Accept only secret-bearing webhook URLs owned by Slack or Microsoft."""

    selected = validate_platform(platform)
    url = value.strip()
    if not url or len(url) > 4000:
        raise ChannelConfigurationError("webhook URL must be from 1 to 4000 characters")
    parsed = urlsplit(url)
    host = (parsed.hostname or "").casefold()
    try:
        port = parsed.port
    except ValueError:
        raise ChannelConfigurationError("webhook URL has an invalid port") from None
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username
        or parsed.password
        or parsed.fragment
        or port not in {None, 443}
    ):
        raise ChannelConfigurationError(
            "webhook URL must be a credential-free HTTPS URL on the default port"
        )
    if selected == "slack":
        parts = [part for part in parsed.path.split("/") if part]
        if (
            host not in _SLACK_HOSTS
            or len(parts) < 4
            or parts[0] != "services"
            or parsed.query
        ):
            raise ChannelConfigurationError(
                "Slack requires an incoming webhook URL from hooks.slack.com/services"
            )
    else:
        path = parsed.path.casefold()
        query = parse_qs(parsed.query, keep_blank_values=True)
        workflow_path = (
            "/workflows/" in path
            and "/triggers/" in path
            and path.rstrip("/").endswith("/invoke")
        )
        power_platform_path = (
            "/powerautomate/automations/" in path and "/workflows/" in path
        )
        if (
            not _valid_teams_host(host)
            or not (workflow_path or power_platform_path)
            or not query.get("sig")
        ):
            raise ChannelConfigurationError(
                "Teams requires a signed Workflows webhook URL from Microsoft"
            )
    return url


def destination_host(platform: str, value: str) -> str:
    return (urlsplit(validate_destination_url(platform, value)).hostname or "").casefold()


def _encryption_key(settings: Settings) -> bytes:
    secret = settings.secret_key.get_secret_value().encode("utf-8")
    return hashlib.sha256(
        b"identity-media-studio:notification-channel:v1\x00" + secret
    ).digest()


def _aad(user_id: uuid.UUID, platform: str) -> bytes:
    return f"{user_id}:{validate_platform(platform)}".encode("ascii")


def encrypt_destination(
    settings: Settings,
    *,
    user_id: uuid.UUID,
    platform: str,
    url: str,
) -> str:
    validated = validate_destination_url(platform, url)
    nonce = os.urandom(12)
    encrypted = AESGCM(_encryption_key(settings)).encrypt(
        nonce,
        validated.encode("utf-8"),
        _aad(user_id, platform),
    )
    encoded = base64.urlsafe_b64encode(nonce + encrypted).decode("ascii").rstrip("=")
    return _ENCRYPTION_PREFIX + encoded


def decrypt_destination(
    settings: Settings,
    *,
    user_id: uuid.UUID,
    platform: str,
    encrypted_url: str,
) -> str:
    if not encrypted_url.startswith(_ENCRYPTION_PREFIX):
        raise ChannelConfigurationError("notification destination format is unsupported")
    value = encrypted_url.removeprefix(_ENCRYPTION_PREFIX)
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        if len(raw) <= 28:
            raise ValueError
        plaintext = AESGCM(_encryption_key(settings)).decrypt(
            raw[:12],
            raw[12:],
            _aad(user_id, platform),
        )
        url = plaintext.decode("utf-8")
    except (InvalidTag, UnicodeDecodeError, ValueError):
        raise ChannelConfigurationError(
            "notification destination could not be decrypted"
        ) from None
    return validate_destination_url(platform, url)


async def _validate_public_resolution(url: str) -> None:
    parsed = urlsplit(url)
    addresses = await asyncio.to_thread(
        socket.getaddrinfo,
        parsed.hostname,
        parsed.port or 443,
        type=socket.SOCK_STREAM,
    )
    if not addresses:
        raise ChannelConfigurationError("notification destination did not resolve")
    for address in addresses:
        if not ipaddress.ip_address(address[4][0]).is_global:
            raise ChannelConfigurationError(
                "notification destination resolved to a non-public address"
            )


def _notification_url(settings: Settings, link_path: str) -> str:
    base = settings.notification_public_base_url.rstrip("/")
    return base + (link_path if link_path.startswith("/") else "/notifications")


def build_payload(
    platform: str,
    settings: Settings,
    item: ChannelDeliveryItem,
) -> dict:
    selected = validate_platform(platform)
    url = _notification_url(settings, item.link_path)
    if selected == "slack":
        return {
            "text": f"{item.title}\n{item.body}\n{url}",
            "blocks": [
                {
                    "type": "header",
                    "text": {
                        "type": "plain_text",
                        "text": item.title[:150],
                        "emoji": True,
                    },
                },
                {
                    "type": "section",
                    "text": {
                        "type": "plain_text",
                        "text": item.body[:3000],
                        "emoji": True,
                    },
                },
                {
                    "type": "actions",
                    "elements": [
                        {
                            "type": "button",
                            "text": {
                                "type": "plain_text",
                                "text": "Open in Studio",
                                "emoji": True,
                            },
                            "url": url,
                            "action_id": "open_studio_notification",
                        }
                    ],
                },
            ],
        }
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": {
                    "$schema": "https://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.2",
                    "body": [
                        {
                            "type": "TextBlock",
                            "text": item.title[:300],
                            "weight": "Bolder",
                            "size": "Medium",
                            "wrap": True,
                        },
                        {
                            "type": "TextBlock",
                            "text": item.body[:3000],
                            "wrap": True,
                        },
                    ],
                    "actions": [
                        {
                            "type": "Action.OpenUrl",
                            "title": "Open in Studio",
                            "url": url,
                        }
                    ],
                },
            }
        ],
    }


def _safe_error(exc: Exception) -> str:
    if isinstance(exc, ChannelConfigurationError):
        return str(exc)[:500]
    if isinstance(exc, httpx.TimeoutException):
        return "notification destination timed out"
    if isinstance(exc, httpx.RequestError):
        return f"notification delivery transport error ({type(exc).__name__})"[:500]
    return f"notification delivery failed ({type(exc).__name__})"[:500]


def _retry_seconds(attempts: int, response: httpx.Response | None = None) -> int:
    if response is not None:
        value = response.headers.get("Retry-After", "").strip()
        try:
            return max(1, min(3600, int(value)))
        except ValueError:
            pass
    return min(3600, 2 ** min(attempts, 12))


class NotificationChannelDispatcher:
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
                worked = await self.deliver_once()
                if not worked:
                    await asyncio.sleep(self.settings.notification_poll_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("notification channel dispatcher iteration failed")
                await asyncio.sleep(self.settings.notification_poll_seconds)

    async def deliver_once(
        self,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> bool:
        item = await self._claim()
        if item is None:
            return False
        response: httpx.Response | None = None
        owned_client = client is None
        try:
            url = decrypt_destination(
                self.settings,
                user_id=item.user_id,
                platform=item.platform,
                encrypted_url=item.encrypted_url,
            )
            if self.settings.environment == "prod":
                await _validate_public_resolution(url)
            if owned_client:
                client = httpx.AsyncClient(
                    timeout=httpx.Timeout(
                        self.settings.webhook_timeout_seconds,
                        connect=min(10.0, self.settings.webhook_timeout_seconds),
                    ),
                    follow_redirects=False,
                    trust_env=False,
                )
            assert client is not None
            response = await client.post(
                url,
                json=build_payload(item.platform, self.settings, item),
                headers={
                    "User-Agent": "Identity-Media-Studio-Notifications/1",
                },
            )
            success = 200 <= response.status_code < 300
            error = "" if success else f"HTTP {response.status_code}"
        except Exception as exc:
            success = False
            error = _safe_error(exc)
        finally:
            if owned_client and client is not None:
                await client.aclose()
        await self._finish(
            item,
            success=success,
            response_status=response.status_code if response is not None else None,
            error=error,
            retry_seconds=_retry_seconds(item.attempts, response),
        )
        return True

    async def _claim(self) -> ChannelDeliveryItem | None:
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            await session.execute(
                sa.update(NotificationChannelDelivery)
                .where(
                    NotificationChannelDelivery.status == "delivering",
                    NotificationChannelDelivery.last_attempt_at
                    < now - timedelta(minutes=5),
                )
                .values(
                    status="failed",
                    scheduled_at=now,
                    error="delivery lease expired before completion",
                )
            )
            row = await session.scalar(
                sa.select(NotificationChannelDelivery)
                .where(
                    NotificationChannelDelivery.status.in_(["pending", "failed"]),
                    NotificationChannelDelivery.attempts < MAX_ATTEMPTS,
                    NotificationChannelDelivery.scheduled_at <= now,
                )
                .order_by(
                    NotificationChannelDelivery.scheduled_at,
                    NotificationChannelDelivery.created_at,
                    NotificationChannelDelivery.id,
                )
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if row is None:
                await session.commit()
                return None
            endpoint = (
                await session.get(NotificationChannelEndpoint, row.endpoint_id)
                if row.endpoint_id is not None
                else None
            )
            notification = await session.get(Notification, row.notification_id)
            if (
                endpoint is None
                or not endpoint.is_active
                or endpoint.user_id != row.user_id
                or endpoint.platform != row.platform
                or notification is None
            ):
                row.status = "canceled"
                row.error = "notification destination is no longer active"
                await session.commit()
                return None
            row.status = "delivering"
            row.attempts += 1
            row.last_attempt_at = now
            item = ChannelDeliveryItem(
                delivery_id=row.id,
                notification_id=notification.id,
                endpoint_id=endpoint.id,
                user_id=row.user_id,
                platform=row.platform,
                attempts=row.attempts,
                encrypted_url=endpoint.encrypted_url,
                title=notification.title,
                body=notification.body,
                link_path=notification.link_path,
                event_type=notification.event_type,
            )
            await session.commit()
            return item

    async def _finish(
        self,
        item: ChannelDeliveryItem,
        *,
        success: bool,
        response_status: int | None,
        error: str,
        retry_seconds: int,
    ) -> None:
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            row = await session.get(
                NotificationChannelDelivery,
                item.delivery_id,
                with_for_update=True,
            )
            endpoint = await session.get(NotificationChannelEndpoint, item.endpoint_id)
            if row is None:
                return
            row.response_status = response_status
            row.error = error[:500]
            if success:
                row.status = "delivered"
                row.sent_at = now
            else:
                row.status = "failed"
                row.scheduled_at = now + timedelta(seconds=retry_seconds)
            if endpoint is not None:
                endpoint.last_error = error[:500]
                if success:
                    endpoint.last_delivery_at = now
            session.add(
                AuditEvent(
                    actor="system:notification-channel-dispatcher",
                    action=(
                        "notification_channel_delivered"
                        if success
                        else "notification_channel_failed"
                    ),
                    entity_type="notification_channel_delivery",
                    entity_id=str(row.id),
                    details={
                        "platform": item.platform,
                        "attempt": item.attempts,
                        "response_status": response_status,
                        "error": error[:500] if not success else "",
                    },
                )
            )
            await session.commit()
