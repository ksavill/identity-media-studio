"""Private user notifications and a retrying SMTP email outbox."""

from __future__ import annotations

import asyncio
import html
import json
import smtplib
import ssl
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from email.message import EmailMessage
from email.utils import formataddr
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from studio.core.config import Settings
from studio.core.logging import get_logger
from studio.db.models import (
    AuditEvent,
    Notification,
    NotificationChannelDelivery,
    NotificationChannelEndpoint,
    NotificationEmailDelivery,
    NotificationPreference,
    ReviewState,
    ReviewThread,
    User,
)
from studio.services.auth import is_email_identifier

log = get_logger("studio.notifications")

EVENT_TYPES = (
    "review_assignment",
    "review_mention",
    "review_comment",
    "review_status",
    "due_reminder",
)
DEFAULT_EVENT_TYPES = list(EVENT_TYPES)
MAX_ATTEMPTS = 8


class NotificationPreferenceError(ValueError):
    pass


@dataclass(frozen=True)
class Intent:
    recipient: str
    event_type: str
    actor: str
    title: str
    body: str
    link_path: str
    entity_type: str
    entity_id: str
    project_id: uuid.UUID | None = None
    payload: dict | None = None


@dataclass(frozen=True)
class DeliveryItem:
    delivery_id: uuid.UUID
    notification_id: uuid.UUID
    recipient_email: str
    delivery_mode: str
    attempts: int
    title: str
    body: str
    link_path: str
    created_at: datetime


def default_preferences() -> dict:
    return {
        "in_app_enabled": True,
        "email_enabled": False,
        "slack_enabled": False,
        "teams_enabled": False,
        "event_types": list(DEFAULT_EVENT_TYPES),
        "email_mode": "immediate",
        "timezone": "UTC",
        "digest_hour": 9,
        "mute_own_actions": True,
    }


def preference_snapshot(row: NotificationPreference | None) -> dict:
    defaults = default_preferences()
    if row is None:
        return defaults
    return {
        "in_app_enabled": bool(row.in_app_enabled),
        "email_enabled": bool(row.email_enabled),
        "slack_enabled": bool(row.slack_enabled),
        "teams_enabled": bool(row.teams_enabled),
        "event_types": list(row.event_types or []),
        "email_mode": row.email_mode,
        "timezone": row.timezone,
        "digest_hour": row.digest_hour,
        "mute_own_actions": bool(row.mute_own_actions),
    }


def normalize_preferences(value: dict) -> dict:
    unknown = set(value) - set(default_preferences())
    if unknown:
        raise NotificationPreferenceError(
            f"unknown notification preference fields: {sorted(unknown)}"
        )
    result = default_preferences() | value
    event_types = list(dict.fromkeys(str(item) for item in result["event_types"]))
    invalid = sorted(set(event_types) - set(EVENT_TYPES))
    if invalid:
        raise NotificationPreferenceError(
            f"unsupported notification event types: {invalid}"
        )
    mode = str(result["email_mode"])
    if mode not in {"immediate", "daily"}:
        raise NotificationPreferenceError("email_mode must be immediate or daily")
    try:
        digest_hour = int(result["digest_hour"])
    except (TypeError, ValueError):
        raise NotificationPreferenceError("digest_hour must be from 0 to 23") from None
    if isinstance(result["digest_hour"], bool) or not 0 <= digest_hour <= 23:
        raise NotificationPreferenceError("digest_hour must be from 0 to 23")
    timezone = str(result["timezone"]).strip()
    if not timezone or len(timezone) > 64:
        raise NotificationPreferenceError("timezone is invalid")
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError:
        raise NotificationPreferenceError("timezone is not an installed IANA zone") from None
    return {
        "in_app_enabled": bool(result["in_app_enabled"]),
        "email_enabled": bool(result["email_enabled"]),
        "slack_enabled": bool(result["slack_enabled"]),
        "teams_enabled": bool(result["teams_enabled"]),
        "event_types": event_types,
        "email_mode": mode,
        "timezone": timezone,
        "digest_hour": digest_hour,
        "mute_own_actions": bool(result["mute_own_actions"]),
    }


def next_delivery_at(preferences: dict, now: datetime | None = None) -> datetime:
    instant = now or datetime.now(UTC)
    if preferences["email_mode"] == "immediate":
        return instant
    zone = ZoneInfo(preferences["timezone"])
    local = instant.astimezone(zone)
    candidate = datetime.combine(
        local.date(),
        time(hour=preferences["digest_hour"]),
        tzinfo=zone,
    )
    if candidate <= local:
        candidate += timedelta(days=1)
    return candidate.astimezone(UTC)


def _project_id(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except (TypeError, ValueError):
        return None


async def _review_intents(
    session: AsyncSession,
    data: dict,
) -> list[Intent]:
    thread_id = _project_id(data.get("thread_id"))
    if thread_id is None:
        return []
    thread = await session.get(ReviewThread, thread_id)
    if thread is None:
        return []
    actor = str(data.get("actor") or thread.created_by)
    action = str(data.get("action") or "updated")
    link = f"/projects/{thread.project_id}/reviews"
    base = {
        "actor": actor,
        "link_path": link,
        "entity_type": "review_thread",
        "entity_id": str(thread.id),
        "project_id": thread.project_id,
        "payload": {"state": thread.state.value, "action": action},
    }
    intents: list[Intent] = []
    if action == "commented":
        mentions = {
            str(item).strip()
            for item in data.get("mentions", [])
            if str(item).strip()
        }
        for recipient in sorted(mentions):
            intents.append(
                Intent(
                    recipient=recipient,
                    event_type="review_mention",
                    title=f"You were mentioned: {thread.title}",
                    body=f"{actor} mentioned you in a production review.",
                    **base,
                )
            )
        if thread.assigned_to and thread.assigned_to not in mentions:
            intents.append(
                Intent(
                    recipient=thread.assigned_to,
                    event_type="review_comment",
                    title=f"New review comment: {thread.title}",
                    body=f"{actor} commented on a review assigned to you.",
                    **base,
                )
            )
    elif data.get("assignment_changed") or action == "created":
        if thread.assigned_to:
            intents.append(
                Intent(
                    recipient=thread.assigned_to,
                    event_type="review_assignment",
                    title=f"Review assigned: {thread.title}",
                    body=f"{actor} assigned you a production review.",
                    **base,
                )
            )
    elif thread.assigned_to and data.get("state_changed"):
        intents.append(
            Intent(
                recipient=thread.assigned_to,
                event_type="review_status",
                title=f"Review updated: {thread.title}",
                body=f"{actor} changed a review assigned to you to {thread.state.value.replace('_', ' ')}.",
                **base,
            )
        )
    return intents


async def enqueue_from_event(
    session: AsyncSession,
    event_type: str,
    data: dict,
    *,
    event_id: uuid.UUID,
) -> int:
    if event_type == "review":
        intents = await _review_intents(session, data)
    else:
        return 0
    created = 0
    for intent in intents:
        inserted = await enqueue_intent(
            session,
            intent,
            dedupe_key=(
                f"event:{event_id}:{intent.recipient.casefold()}:{intent.event_type}"
            ),
        )
        created += int(inserted)
    if created:
        payload = json.dumps({"kind": "notification", "changed": created})
        await session.execute(sa.select(sa.func.pg_notify("studio_events", payload)))
    return created


async def enqueue_intent(
    session: AsyncSession,
    intent: Intent,
    *,
    dedupe_key: str,
    now: datetime | None = None,
) -> bool:
    normalized_email = intent.recipient.strip().casefold()
    user = await session.scalar(
        sa.select(User).where(
            sa.func.lower(User.email) == normalized_email,
            User.is_active.is_(True),
        )
    )
    if user is None:
        return False
    row = await session.get(NotificationPreference, user.id)
    preferences = preference_snapshot(row)
    if intent.event_type not in preferences["event_types"]:
        return False
    if preferences["mute_own_actions"] and normalized_email == intent.actor.casefold():
        return False
    platforms = [
        platform
        for platform in ("slack", "teams")
        if preferences[f"{platform}_enabled"]
    ]
    endpoints = (
        list(
            (
                await session.execute(
                    sa.select(NotificationChannelEndpoint).where(
                        NotificationChannelEndpoint.user_id == user.id,
                        NotificationChannelEndpoint.platform.in_(platforms),
                        NotificationChannelEndpoint.is_active.is_(True),
                    )
                )
            ).scalars()
        )
        if platforms
        else []
    )
    email_delivery_enabled = (
        preferences["email_enabled"] and is_email_identifier(user.email)
    )
    if (
        not preferences["in_app_enabled"]
        and not email_delivery_enabled
        and not endpoints
    ):
        return False
    notification_id = uuid.uuid4()
    inserted = await session.scalar(
        postgresql_insert(Notification)
        .values(
            id=notification_id,
            user_id=user.id,
            project_id=intent.project_id,
            event_type=intent.event_type,
            actor=intent.actor[:200],
            title=intent.title[:300],
            body=intent.body[:4000],
            link_path=intent.link_path[:500],
            entity_type=intent.entity_type[:64],
            entity_id=intent.entity_id[:64],
            payload=intent.payload or {},
            dedupe_key=dedupe_key[:300],
            visible_in_app=preferences["in_app_enabled"],
        )
        .on_conflict_do_nothing(index_elements=[Notification.dedupe_key])
        .returning(Notification.id)
    )
    if inserted is None:
        return False
    if email_delivery_enabled:
        session.add(
            NotificationEmailDelivery(
                notification_id=notification_id,
                user_id=user.id,
                recipient_email=user.email,
                delivery_mode=preferences["email_mode"],
                scheduled_at=next_delivery_at(preferences, now),
            )
        )
    if endpoints:
        scheduled_at = now or datetime.now(UTC)
        for endpoint in endpoints:
            session.add(
                NotificationChannelDelivery(
                    notification_id=notification_id,
                    endpoint_id=endpoint.id,
                    user_id=user.id,
                    platform=endpoint.platform,
                    scheduled_at=scheduled_at,
                )
            )
    return True


async def enqueue_due_reminders(
    session: AsyncSession,
    *,
    now: datetime | None = None,
) -> int:
    instant = now or datetime.now(UTC)
    deadline = instant + timedelta(hours=24)
    intents: list[tuple[Intent, str]] = []
    reviews = list(
        (
            await session.execute(
                sa.select(ReviewThread).where(
                    ReviewThread.assigned_to.is_not(None),
                    ReviewThread.state == ReviewState.NEEDS_REVIEW,
                    ReviewThread.due_at > instant,
                    ReviewThread.due_at <= deadline,
                )
            )
        ).scalars()
    )
    for thread in reviews:
        assert thread.assigned_to is not None and thread.due_at is not None
        intents.append(
            (
                Intent(
                    recipient=thread.assigned_to,
                    event_type="due_reminder",
                    actor="system",
                    title=f"Review due soon: {thread.title}",
                    body=f"This production review is due at {thread.due_at.astimezone(UTC).isoformat()}.",
                    link_path=f"/projects/{thread.project_id}/reviews",
                    entity_type="review_thread",
                    entity_id=str(thread.id),
                    project_id=thread.project_id,
                    payload={"due_at": thread.due_at.isoformat()},
                ),
                f"due:review:{thread.id}:{thread.due_at.date().isoformat()}",
            )
        )
    created = 0
    for intent, dedupe_key in intents:
        created += int(
            await enqueue_intent(
                session,
                intent,
                dedupe_key=dedupe_key,
                now=instant,
            )
        )
    if created:
        payload = json.dumps({"kind": "notification", "changed": created})
        await session.execute(sa.select(sa.func.pg_notify("studio_events", payload)))
    return created


def render_message(
    settings: Settings,
    items: list[DeliveryItem],
) -> EmailMessage:
    if not items:
        raise ValueError("at least one notification is required")
    recipient = items[0].recipient_email
    if any(item.recipient_email.casefold() != recipient.casefold() for item in items):
        raise ValueError("a digest cannot mix recipients")
    if "\r" in recipient or "\n" in recipient or "@" not in recipient:
        raise ValueError("notification recipient is invalid")
    base_url = settings.notification_public_base_url.rstrip("/")
    digest = len(items) > 1 or items[0].delivery_mode == "daily"
    subject = (
        f"[Identity Media Studio] {len(items)} notifications"
        if digest
        else f"[Identity Media Studio] {items[0].title}"
    )
    subject = subject.replace("\r", " ").replace("\n", " ")[:500]
    text_parts = [
        "Identity Media Studio notification digest"
        if digest
        else "Identity Media Studio notification",
        "",
    ]
    html_parts = [
        "<h1 style=\"font:600 20px sans-serif\">"
        + ("Identity Media Studio notifications" if digest else "Identity Media Studio")
        + "</h1>"
    ]
    for item in items:
        url = base_url + (item.link_path if item.link_path.startswith("/") else "/")
        text_parts.extend([item.title, item.body, url, ""])
        html_parts.append(
            "<section style=\"margin:18px 0\">"
            f"<h2 style=\"font:600 16px sans-serif\">{html.escape(item.title)}</h2>"
            f"<p style=\"font:14px sans-serif\">{html.escape(item.body)}</p>"
            f"<p><a href=\"{html.escape(url, quote=True)}\">Open in Studio</a></p>"
            "</section>"
        )
    text_parts.append(
        "Change email categories or delivery timing from Studio → Notifications."
    )
    html_parts.append(
        "<p style=\"color:#666;font:12px sans-serif\">Change email categories or "
        "delivery timing from Studio → Notifications.</p>"
    )
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = formataddr(
        (settings.smtp_from_name, settings.smtp_from_email or "")
    )
    message["To"] = recipient
    message.set_content("\n".join(text_parts))
    message.add_alternative("\n".join(html_parts), subtype="html")
    return message


def _send_smtp(settings: Settings, message: EmailMessage) -> None:
    assert settings.smtp_host is not None
    connection: smtplib.SMTP
    if settings.smtp_ssl:
        connection = smtplib.SMTP_SSL(
            settings.smtp_host,
            settings.smtp_port,
            timeout=30,
            context=ssl.create_default_context(),
        )
    else:
        connection = smtplib.SMTP(
            settings.smtp_host,
            settings.smtp_port,
            timeout=30,
        )
    try:
        connection.ehlo()
        if settings.smtp_starttls:
            connection.starttls(context=ssl.create_default_context())
            connection.ehlo()
        if settings.smtp_username:
            assert settings.smtp_password is not None
            connection.login(
                settings.smtp_username,
                settings.smtp_password.get_secret_value(),
            )
        connection.send_message(message)
    finally:
        try:
            connection.quit()
        except Exception:
            connection.close()


class NotificationDispatcher:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
    ):
        self.session_factory = session_factory
        self.settings = settings
        self._last_reminders_at: datetime | None = None

    async def run(self) -> None:
        while True:
            try:
                worked = await self.deliver_once()
                if not worked:
                    await asyncio.sleep(self.settings.notification_poll_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("notification dispatcher iteration failed")
                await asyncio.sleep(self.settings.notification_poll_seconds)

    async def deliver_once(self) -> bool:
        await self._enqueue_reminders_if_due()
        if self.settings.email_delivery_mode == "disabled":
            return False
        items = await self._claim()
        if not items:
            return False
        try:
            message = render_message(self.settings, items)
            await asyncio.to_thread(_send_smtp, self.settings, message)
        except Exception as exc:
            await self._finish(items, success=False, error=str(exc)[:2000])
        else:
            await self._finish(items, success=True, error="")
        return True

    async def _enqueue_reminders_if_due(self) -> None:
        now = datetime.now(UTC)
        if (
            self._last_reminders_at is not None
            and now - self._last_reminders_at < timedelta(minutes=15)
        ):
            return
        async with self.session_factory() as session:
            created = await enqueue_due_reminders(session, now=now)
            await session.commit()
        self._last_reminders_at = now
        if created:
            log.info("due notifications queued", count=created)

    async def _claim(self) -> list[DeliveryItem]:
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            await session.execute(
                sa.update(NotificationEmailDelivery)
                .where(
                    NotificationEmailDelivery.status == "sending",
                    NotificationEmailDelivery.last_attempt_at
                    < now - timedelta(minutes=5),
                )
                .values(
                    status="failed",
                    scheduled_at=now,
                    error="delivery lease expired before completion",
                )
            )
            first = await session.scalar(
                sa.select(NotificationEmailDelivery)
                .where(
                    NotificationEmailDelivery.status.in_(["pending", "failed"]),
                    NotificationEmailDelivery.attempts < MAX_ATTEMPTS,
                    NotificationEmailDelivery.scheduled_at <= now,
                )
                .order_by(
                    NotificationEmailDelivery.scheduled_at,
                    NotificationEmailDelivery.created_at,
                    NotificationEmailDelivery.id,
                )
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if first is None:
                await session.commit()
                return []
            rows = [first]
            if first.delivery_mode == "daily":
                rows = list(
                    (
                        await session.execute(
                            sa.select(NotificationEmailDelivery)
                            .where(
                                NotificationEmailDelivery.user_id == first.user_id,
                                NotificationEmailDelivery.delivery_mode == "daily",
                                NotificationEmailDelivery.status.in_(["pending", "failed"]),
                                NotificationEmailDelivery.attempts < MAX_ATTEMPTS,
                                NotificationEmailDelivery.scheduled_at <= now,
                            )
                            .order_by(
                                NotificationEmailDelivery.scheduled_at,
                                NotificationEmailDelivery.id,
                            )
                            .with_for_update(skip_locked=True)
                            .limit(100)
                        )
                    ).scalars()
                )
            items: list[DeliveryItem] = []
            for row in rows:
                notification = await session.get(Notification, row.notification_id)
                if notification is None:
                    row.status = "canceled"
                    continue
                row.status = "sending"
                row.attempts += 1
                row.last_attempt_at = now
                items.append(
                    DeliveryItem(
                        delivery_id=row.id,
                        notification_id=notification.id,
                        recipient_email=row.recipient_email,
                        delivery_mode=row.delivery_mode,
                        attempts=row.attempts,
                        title=notification.title,
                        body=notification.body,
                        link_path=notification.link_path,
                        created_at=notification.created_at,
                    )
                )
            await session.commit()
            return items

    async def _finish(
        self,
        items: list[DeliveryItem],
        *,
        success: bool,
        error: str,
    ) -> None:
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            rows = list(
                (
                    await session.execute(
                        sa.select(NotificationEmailDelivery)
                        .where(
                            NotificationEmailDelivery.id.in_(
                                [item.delivery_id for item in items]
                            )
                        )
                        .with_for_update()
                    )
                ).scalars()
            )
            for row in rows:
                row.error = error
                if success:
                    row.status = "sent"
                    row.sent_at = now
                else:
                    row.status = "failed"
                    row.scheduled_at = now + timedelta(
                        seconds=min(3600, 2 ** min(row.attempts, 12))
                    )
            session.add(
                AuditEvent(
                    actor="system:notification-dispatcher",
                    action=(
                        "notification_email_sent"
                        if success
                        else "notification_email_failed"
                    ),
                    entity_type="notification_email_delivery",
                    entity_id=str(items[0].delivery_id),
                    details={
                        "delivery_count": len(items),
                        "attempt": max(item.attempts for item in items),
                        "error": error if not success else "",
                    },
                )
            )
            await session.commit()
