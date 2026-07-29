"""Private notification inbox and per-user delivery preferences."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    get_app_settings,
    get_session,
    require_user,
)
from studio.core.config import Settings
from studio.db.models import (
    AuditEvent,
    Notification,
    NotificationChannelDelivery,
    NotificationChannelEndpoint,
    NotificationEmailDelivery,
    NotificationPreference,
)
from studio.services import notification_channels
from studio.services import notifications as notification_svc

router = APIRouter(tags=["notifications"], dependencies=[Depends(require_user)])


def _human_id(actor: AuthenticatedUser) -> uuid.UUID:
    if actor.id is None or actor.api_token_id is not None:
        raise HTTPException(403, "notification preferences require a human session")
    return actor.id


def _transport(settings: Settings) -> tuple[str, bool]:
    return (
        settings.email_delivery_mode,
        settings.email_delivery_mode == "smtp"
        and bool(settings.smtp_host)
        and bool(settings.smtp_from_email),
    )


def _channel_snapshot(
    platform: str,
    row: NotificationChannelEndpoint | None,
) -> schemas.NotificationChannelEndpointOut:
    return schemas.NotificationChannelEndpointOut(
        platform=platform,
        configured=row is not None,
        is_active=bool(row and row.is_active),
        host=row.display_host if row is not None else None,
        secret_version=row.secret_version if row is not None else None,
        last_delivery_at=row.last_delivery_at if row is not None else None,
        last_error=row.last_error if row is not None else "",
        updated_at=row.updated_at if row is not None else None,
    )


async def _cancel_channel_deliveries(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    platforms: list[str],
    reason: str,
) -> None:
    if not platforms:
        return
    await session.execute(
        sa.update(NotificationChannelDelivery)
        .where(
            NotificationChannelDelivery.user_id == user_id,
            NotificationChannelDelivery.platform.in_(platforms),
            NotificationChannelDelivery.status.in_(["pending", "failed"]),
        )
        .values(status="canceled", error=reason[:500])
    )


@router.get(
    "/notifications/preferences",
    response_model=schemas.NotificationPreferenceOut,
)
async def get_notification_preferences(
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    user_id = _human_id(actor)
    row = await session.get(NotificationPreference, user_id)
    mode, configured = _transport(settings)
    return schemas.NotificationPreferenceOut(
        **notification_svc.preference_snapshot(row),
        email_transport=mode,
        email_transport_configured=configured,
        updated_at=row.updated_at if row is not None else None,
    )


@router.put(
    "/notifications/preferences",
    response_model=schemas.NotificationPreferenceOut,
)
async def update_notification_preferences(
    body: schemas.NotificationPreferenceIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    user_id = _human_id(actor)
    try:
        values = notification_svc.normalize_preferences(body.model_dump())
    except notification_svc.NotificationPreferenceError as exc:
        raise HTTPException(422, str(exc)) from None
    row = await session.get(NotificationPreference, user_id, with_for_update=True)
    if row is None:
        row = NotificationPreference(user_id=user_id, **values)
        session.add(row)
    else:
        for key, value in values.items():
            setattr(row, key, value)
    now = datetime.now(UTC)
    pending = (
        await session.execute(
            sa.select(NotificationEmailDelivery, Notification)
            .join(Notification, Notification.id == NotificationEmailDelivery.notification_id)
            .where(
                NotificationEmailDelivery.user_id == user_id,
                NotificationEmailDelivery.status.in_(["pending", "failed"]),
            )
            .with_for_update()
        )
    ).all()
    for delivery, notification in pending:
        if (
            not values["email_enabled"]
            or notification.event_type not in values["event_types"]
        ):
            delivery.status = "canceled"
            delivery.error = "canceled by updated notification preferences"
        else:
            delivery.delivery_mode = values["email_mode"]
            delivery.scheduled_at = notification_svc.next_delivery_at(values, now)
            delivery.status = "pending"
            delivery.error = ""
    channel_pending = (
        await session.execute(
            sa.select(NotificationChannelDelivery, Notification)
            .join(
                Notification,
                Notification.id == NotificationChannelDelivery.notification_id,
            )
            .where(
                NotificationChannelDelivery.user_id == user_id,
                NotificationChannelDelivery.status.in_(["pending", "failed"]),
            )
            .with_for_update()
        )
    ).all()
    for delivery, notification in channel_pending:
        if (
            not values[f"{delivery.platform}_enabled"]
            or notification.event_type not in values["event_types"]
        ):
            delivery.status = "canceled"
            delivery.error = "canceled by updated notification preferences"
        else:
            delivery.status = "pending"
            delivery.scheduled_at = now
            delivery.error = ""
    session.add(
        AuditEvent(
            actor=actor.email,
            action="notification_preferences_updated",
            entity_type="user",
            entity_id=str(user_id),
            details={
                "in_app_enabled": values["in_app_enabled"],
                "email_enabled": values["email_enabled"],
                "slack_enabled": values["slack_enabled"],
                "teams_enabled": values["teams_enabled"],
                "event_types": values["event_types"],
                "email_mode": values["email_mode"],
                "timezone": values["timezone"],
                "digest_hour": values["digest_hour"],
                "mute_own_actions": values["mute_own_actions"],
            },
        )
    )
    await session.commit()
    await session.refresh(row)
    mode, configured = _transport(settings)
    return schemas.NotificationPreferenceOut(
        **notification_svc.preference_snapshot(row),
        email_transport=mode,
        email_transport_configured=configured,
        updated_at=row.updated_at,
    )


@router.get("/notifications", response_model=schemas.NotificationListOut)
async def list_notifications(
    unread_only: bool = False,
    event_type: schemas.NotificationEventType | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    user_id = _human_id(actor)
    statement = (
        sa.select(Notification, NotificationEmailDelivery.status)
        .outerjoin(
            NotificationEmailDelivery,
            NotificationEmailDelivery.notification_id == Notification.id,
        )
        .where(
            Notification.user_id == user_id,
            Notification.visible_in_app.is_(True),
        )
    )
    if unread_only:
        statement = statement.where(Notification.read_at.is_(None))
    if event_type is not None:
        statement = statement.where(Notification.event_type == event_type)
    rows = (
        await session.execute(
            statement.order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(limit)
        )
    ).all()
    notification_ids = [notification.id for notification, _ in rows]
    channel_rows = (
        (
            await session.execute(
                sa.select(
                    NotificationChannelDelivery.notification_id,
                    NotificationChannelDelivery.platform,
                    NotificationChannelDelivery.status,
                ).where(
                    NotificationChannelDelivery.notification_id.in_(notification_ids)
                )
            )
        ).all()
        if notification_ids
        else []
    )
    channel_statuses: dict[uuid.UUID, dict[str, str]] = {}
    for notification_id, platform, delivery_status in channel_rows:
        channel_statuses.setdefault(notification_id, {})[platform] = delivery_status
    unread = int(
        await session.scalar(
            sa.select(sa.func.count(Notification.id)).where(
                Notification.user_id == user_id,
                Notification.visible_in_app.is_(True),
                Notification.read_at.is_(None),
            )
        )
        or 0
    )
    return schemas.NotificationListOut(
        items=[
            schemas.NotificationOut(
                **schemas.NotificationOut.model_validate(notification).model_dump(
                    exclude={
                        "email_delivery_status",
                        "channel_delivery_statuses",
                    }
                ),
                email_delivery_status=email_status,
                channel_delivery_statuses=channel_statuses.get(notification.id, {}),
            )
            for notification, email_status in rows
        ],
        unread_count=unread,
    )


@router.get(
    "/notifications/channels",
    response_model=list[schemas.NotificationChannelEndpointOut],
)
async def list_notification_channels(
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    user_id = _human_id(actor)
    rows = list(
        (
            await session.execute(
                sa.select(NotificationChannelEndpoint).where(
                    NotificationChannelEndpoint.user_id == user_id
                )
            )
        ).scalars()
    )
    by_platform = {row.platform: row for row in rows}
    return [
        _channel_snapshot(platform, by_platform.get(platform))
        for platform in notification_channels.PLATFORMS
    ]


@router.put(
    "/notifications/channels/{platform}",
    response_model=schemas.NotificationChannelEndpointOut,
)
async def configure_notification_channel(
    platform: schemas.NotificationChannelPlatform,
    body: schemas.NotificationChannelEndpointIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    user_id = _human_id(actor)
    webhook_url = body.webhook_url.get_secret_value()
    try:
        validated = notification_channels.validate_destination_url(platform, webhook_url)
        encrypted = notification_channels.encrypt_destination(
            settings,
            user_id=user_id,
            platform=platform,
            url=validated,
        )
        host = notification_channels.destination_host(platform, validated)
    except notification_channels.ChannelConfigurationError as exc:
        raise HTTPException(422, str(exc)) from None
    row = await session.scalar(
        sa.select(NotificationChannelEndpoint)
        .where(
            NotificationChannelEndpoint.user_id == user_id,
            NotificationChannelEndpoint.platform == platform,
        )
        .with_for_update()
    )
    if row is None:
        row = NotificationChannelEndpoint(
            user_id=user_id,
            platform=platform,
            encrypted_url=encrypted,
            display_host=host,
            is_active=body.is_active,
            secret_version=1,
        )
        session.add(row)
    else:
        row.encrypted_url = encrypted
        row.display_host = host
        row.is_active = body.is_active
        row.secret_version += 1
        row.last_error = ""
    if not body.is_active:
        await _cancel_channel_deliveries(
            session,
            user_id=user_id,
            platforms=[platform],
            reason="notification destination disabled",
        )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="notification_channel_configured",
            entity_type="user",
            entity_id=str(user_id),
            details={
                "platform": platform,
                "host": host,
                "is_active": body.is_active,
                "secret_version": row.secret_version,
            },
        )
    )
    await session.commit()
    await session.refresh(row)
    return _channel_snapshot(platform, row)


@router.patch(
    "/notifications/channels/{platform}",
    response_model=schemas.NotificationChannelEndpointOut,
)
async def update_notification_channel(
    platform: schemas.NotificationChannelPlatform,
    body: schemas.NotificationChannelEndpointPatch,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    user_id = _human_id(actor)
    row = await session.scalar(
        sa.select(NotificationChannelEndpoint)
        .where(
            NotificationChannelEndpoint.user_id == user_id,
            NotificationChannelEndpoint.platform == platform,
        )
        .with_for_update()
    )
    if row is None:
        raise HTTPException(404, "notification destination not configured")
    row.is_active = body.is_active
    if not body.is_active:
        await _cancel_channel_deliveries(
            session,
            user_id=user_id,
            platforms=[platform],
            reason="notification destination disabled",
        )
    session.add(
        AuditEvent(
            actor=actor.email,
            action=(
                "notification_channel_enabled"
                if body.is_active
                else "notification_channel_disabled"
            ),
            entity_type="notification_channel_endpoint",
            entity_id=str(row.id),
            details={"platform": platform, "host": row.display_host},
        )
    )
    await session.commit()
    await session.refresh(row)
    return _channel_snapshot(platform, row)


@router.delete("/notifications/channels/{platform}", status_code=204)
async def remove_notification_channel(
    platform: schemas.NotificationChannelPlatform,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    user_id = _human_id(actor)
    row = await session.scalar(
        sa.select(NotificationChannelEndpoint)
        .where(
            NotificationChannelEndpoint.user_id == user_id,
            NotificationChannelEndpoint.platform == platform,
        )
        .with_for_update()
    )
    if row is None:
        raise HTTPException(404, "notification destination not configured")
    await _cancel_channel_deliveries(
        session,
        user_id=user_id,
        platforms=[platform],
        reason="notification destination removed",
    )
    endpoint_id = row.id
    host = row.display_host
    await session.delete(row)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="notification_channel_removed",
            entity_type="notification_channel_endpoint",
            entity_id=str(endpoint_id),
            details={"platform": platform, "host": host},
        )
    )
    await session.commit()


@router.post(
    "/notifications/{notification_id}/read",
    response_model=schemas.NotificationOut,
)
async def mark_notification_read(
    notification_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    user_id = _human_id(actor)
    notification = await session.get(Notification, notification_id, with_for_update=True)
    if notification is None or notification.user_id != user_id:
        raise HTTPException(404, "notification not found")
    if notification.read_at is None:
        notification.read_at = datetime.now(UTC)
    email_status = await session.scalar(
        sa.select(NotificationEmailDelivery.status).where(
            NotificationEmailDelivery.notification_id == notification.id
        )
    )
    channel_rows = (
        await session.execute(
            sa.select(
                NotificationChannelDelivery.platform,
                NotificationChannelDelivery.status,
            ).where(NotificationChannelDelivery.notification_id == notification.id)
        )
    ).all()
    await session.commit()
    await session.refresh(notification)
    return schemas.NotificationOut(
        **schemas.NotificationOut.model_validate(notification).model_dump(
            exclude={
                "email_delivery_status",
                "channel_delivery_statuses",
            }
        ),
        email_delivery_status=email_status,
        channel_delivery_statuses={
            platform: delivery_status
            for platform, delivery_status in channel_rows
        },
    )


@router.post("/notifications/read-all", status_code=204)
async def mark_all_notifications_read(
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    user_id = _human_id(actor)
    await session.execute(
        sa.update(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.visible_in_app.is_(True),
            Notification.read_at.is_(None),
        )
        .values(read_at=datetime.now(UTC))
    )
    await session.commit()


@router.get("/notifications/status", response_model=schemas.NotificationStatusOut)
async def notification_status(
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    user_id = _human_id(actor)
    pending, failed = (
        await session.execute(
            sa.select(
                sa.func.count(NotificationEmailDelivery.id).filter(
                    NotificationEmailDelivery.status.in_(["pending", "sending"])
                ),
                sa.func.count(NotificationEmailDelivery.id).filter(
                    NotificationEmailDelivery.status == "failed"
                ),
            ).where(NotificationEmailDelivery.user_id == user_id)
        )
    ).one()
    pending_channels, failed_channels = (
        await session.execute(
            sa.select(
                sa.func.count(NotificationChannelDelivery.id).filter(
                    NotificationChannelDelivery.status.in_(["pending", "delivering"])
                ),
                sa.func.count(NotificationChannelDelivery.id).filter(
                    NotificationChannelDelivery.status == "failed"
                ),
            ).where(NotificationChannelDelivery.user_id == user_id)
        )
    ).one()
    mode, configured = _transport(settings)
    return schemas.NotificationStatusOut(
        email_transport=mode,
        email_transport_configured=configured,
        pending_email_count=int(pending),
        failed_email_count=int(failed),
        pending_channel_count=int(pending_channels),
        failed_channel_count=int(failed_channels),
    )
