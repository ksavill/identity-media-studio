"""Administrator API-token lifecycle for REST and MCP clients."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_app_settings, get_session, require_admin
from studio.core.config import Settings
from studio.db.models import (
    ApiToken,
    AuditEvent,
    ServiceAccount,
    UserRole,
    WebhookDelivery,
    WebhookEndpoint,
)
from studio.services import api_tokens, webhooks

router = APIRouter(prefix="/developer", tags=["developer"])


def _normalize_event_types(values: list[str]) -> list[str]:
    normalized = sorted(set(values))
    invalid = sorted(set(normalized) - webhooks.EVENT_TYPES)
    if invalid:
        raise HTTPException(
            422,
            f"unsupported webhook event types: {', '.join(invalid)}",
        )
    return normalized


def _validated_url(value: str, settings: Settings) -> str:
    try:
        return webhooks.validate_endpoint_url(
            value,
            allow_private=settings.environment == "dev",
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get(
    "/service-accounts",
    response_model=list[schemas.ServiceAccountOut],
)
async def list_service_accounts(
    _: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    return list(
        (
            await session.execute(
                sa.select(ServiceAccount).order_by(
                    ServiceAccount.created_at.desc(),
                    ServiceAccount.id.desc(),
                )
            )
        ).scalars()
    )


@router.post(
    "/service-accounts",
    response_model=schemas.ServiceAccountOut,
    status_code=201,
)
async def create_service_account(
    body: schemas.ServiceAccountCreate,
    admin: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    if admin.id is None:
        raise HTTPException(400, "service accounts require an administrator account")
    if await session.scalar(sa.select(ServiceAccount.id).where(ServiceAccount.slug == body.slug)):
        raise HTTPException(409, "service account slug already exists")
    account = ServiceAccount(
        name=body.name.strip(),
        slug=body.slug,
        description=body.description.strip(),
        role=UserRole(body.role),
        created_by_id=admin.id,
    )
    session.add(account)
    await session.flush()
    session.add(
        AuditEvent(
            actor=admin.email,
            action="service_account_created",
            entity_type="service_account",
            entity_id=str(account.id),
            details={
                "name": account.name,
                "slug": account.slug,
                "role": account.role.value,
            },
        )
    )
    await session.commit()
    await session.refresh(account)
    return account


@router.patch(
    "/service-accounts/{account_id}",
    response_model=schemas.ServiceAccountOut,
)
async def update_service_account(
    account_id: uuid.UUID,
    body: schemas.ServiceAccountPatch,
    admin: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    account = await session.get(ServiceAccount, account_id, with_for_update=True)
    if account is None:
        raise HTTPException(404, "service account not found")
    changes = body.model_dump(exclude_unset=True)
    if "name" in changes:
        account.name = changes["name"].strip()
    if "description" in changes:
        account.description = changes["description"].strip()
    if "role" in changes:
        account.role = UserRole(changes["role"])
    revoked_tokens = 0
    if "is_active" in changes:
        account.is_active = changes["is_active"]
        if not account.is_active:
            now = datetime.now(UTC)
            result = await session.execute(
                sa.update(ApiToken)
                .where(
                    ApiToken.service_account_id == account.id,
                    ApiToken.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            revoked_tokens = result.rowcount
    session.add(
        AuditEvent(
            actor=admin.email,
            action="service_account_updated",
            entity_type="service_account",
            entity_id=str(account.id),
            details={
                "changes": sorted(changes),
                "active": account.is_active,
                "role": account.role.value,
                "revoked_tokens": revoked_tokens,
            },
        )
    )
    await session.commit()
    await session.refresh(account)
    return account


@router.get("/tokens", response_model=list[schemas.ApiTokenOut])
async def list_tokens(
    _: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    return list(
        (await session.execute(sa.select(ApiToken).order_by(ApiToken.created_at.desc()))).scalars()
    )


@router.post("/tokens", response_model=schemas.ApiTokenCreated, status_code=201)
async def create_token(
    body: schemas.ApiTokenCreate,
    admin: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    if admin.id is None:
        raise HTTPException(400, "API tokens require an administrator account")
    expires_at = body.expires_at
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if expires_at is not None and expires_at <= datetime.now(UTC):
        raise HTTPException(400, "expiration must be in the future")
    try:
        scopes = api_tokens.normalize_scopes(body.scopes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    secret = api_tokens.create_secret()
    service_account = (
        await session.get(ServiceAccount, body.service_account_id)
        if body.service_account_id
        else None
    )
    if body.service_account_id and (service_account is None or not service_account.is_active):
        raise HTTPException(422, "service account is unavailable")
    token = ApiToken(
        name=body.name.strip(),
        token_prefix=secret[:20],
        token_hash=api_tokens.hash_secret(secret),
        scopes=scopes,
        created_by_id=None if service_account else admin.id,
        service_account_id=service_account.id if service_account else None,
        expires_at=expires_at,
    )
    session.add(token)
    await session.flush()
    session.add(
        AuditEvent(
            actor=admin.email,
            action="api_token_created",
            entity_type="api_token",
            entity_id=str(token.id),
            details={
                "name": token.name,
                "scopes": scopes,
                "service_account_id": (str(service_account.id) if service_account else None),
            },
        )
    )
    await session.commit()
    await session.refresh(token)
    public = schemas.ApiTokenOut.model_validate(token)
    return schemas.ApiTokenCreated(**public.model_dump(), token=secret)


@router.delete("/tokens/{token_id}", status_code=204)
async def revoke_token(
    token_id: uuid.UUID,
    admin: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    token = await session.get(ApiToken, token_id)
    if token is None:
        raise HTTPException(404, "API token not found")
    if token.revoked_at is None:
        token.revoked_at = datetime.now(UTC)
        session.add(
            AuditEvent(
                actor=admin.email,
                action="api_token_revoked",
                entity_type="api_token",
                entity_id=str(token.id),
                details={"name": token.name},
            )
        )
        await session.commit()


@router.get(
    "/webhooks",
    response_model=list[schemas.WebhookEndpointOut],
)
async def list_webhook_endpoints(
    _: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    return list(
        (
            await session.execute(
                sa.select(WebhookEndpoint).order_by(
                    WebhookEndpoint.created_at.desc(),
                    WebhookEndpoint.id.desc(),
                )
            )
        ).scalars()
    )


@router.post(
    "/webhooks",
    response_model=schemas.WebhookEndpointCreated,
    status_code=201,
)
async def create_webhook_endpoint(
    body: schemas.WebhookEndpointCreate,
    admin: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    endpoint = WebhookEndpoint(
        name=body.name.strip(),
        url=_validated_url(body.url, settings),
        event_types=_normalize_event_types(body.event_types),
        created_by=admin.email,
    )
    session.add(endpoint)
    await session.flush()
    session.add(
        AuditEvent(
            actor=admin.email,
            action="webhook_endpoint_created",
            entity_type="webhook_endpoint",
            entity_id=str(endpoint.id),
            details={
                "name": endpoint.name,
                "url": endpoint.url,
                "event_types": endpoint.event_types,
            },
        )
    )
    await session.commit()
    await session.refresh(endpoint)
    public = schemas.WebhookEndpointOut.model_validate(endpoint)
    return schemas.WebhookEndpointCreated(
        **public.model_dump(),
        secret=webhooks.endpoint_secret(settings, endpoint),
    )


@router.patch(
    "/webhooks/{endpoint_id}",
    response_model=schemas.WebhookEndpointOut,
)
async def update_webhook_endpoint(
    endpoint_id: uuid.UUID,
    body: schemas.WebhookEndpointPatch,
    admin: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    endpoint = await session.get(WebhookEndpoint, endpoint_id, with_for_update=True)
    if endpoint is None:
        raise HTTPException(404, "webhook endpoint not found")
    changes = body.model_dump(exclude_unset=True)
    if "name" in changes:
        endpoint.name = changes["name"].strip()
    if "url" in changes:
        endpoint.url = _validated_url(changes["url"], settings)
    if "event_types" in changes:
        endpoint.event_types = _normalize_event_types(changes["event_types"])
    if "is_active" in changes:
        endpoint.is_active = changes["is_active"]
    session.add(
        AuditEvent(
            actor=admin.email,
            action="webhook_endpoint_updated",
            entity_type="webhook_endpoint",
            entity_id=str(endpoint.id),
            details={
                "changes": sorted(changes),
                "is_active": endpoint.is_active,
            },
        )
    )
    await session.commit()
    await session.refresh(endpoint)
    return endpoint


@router.post(
    "/webhooks/{endpoint_id}/rotate-secret",
    response_model=schemas.WebhookEndpointCreated,
)
async def rotate_webhook_secret(
    endpoint_id: uuid.UUID,
    admin: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    endpoint = await session.get(WebhookEndpoint, endpoint_id, with_for_update=True)
    if endpoint is None:
        raise HTTPException(404, "webhook endpoint not found")
    endpoint.secret_version += 1
    session.add(
        AuditEvent(
            actor=admin.email,
            action="webhook_secret_rotated",
            entity_type="webhook_endpoint",
            entity_id=str(endpoint.id),
            details={"secret_version": endpoint.secret_version},
        )
    )
    await session.commit()
    await session.refresh(endpoint)
    public = schemas.WebhookEndpointOut.model_validate(endpoint)
    return schemas.WebhookEndpointCreated(
        **public.model_dump(),
        secret=webhooks.endpoint_secret(settings, endpoint),
    )


@router.get(
    "/webhook-deliveries",
    response_model=list[schemas.WebhookDeliveryOut],
)
async def list_webhook_deliveries(
    endpoint_id: uuid.UUID | None = None,
    status: str | None = None,
    limit: int = 100,
    _: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    if status is not None and status not in {"pending", "delivering", "delivered", "failed"}:
        raise HTTPException(422, "invalid webhook delivery status")
    limit = max(1, min(limit, 500))
    statement = sa.select(WebhookDelivery)
    if endpoint_id is not None:
        statement = statement.where(WebhookDelivery.endpoint_id == endpoint_id)
    if status is not None:
        statement = statement.where(WebhookDelivery.status == status)
    return list(
        (
            await session.execute(
                statement.order_by(
                    WebhookDelivery.created_at.desc(),
                    WebhookDelivery.id.desc(),
                ).limit(limit)
            )
        ).scalars()
    )


@router.post(
    "/webhook-deliveries/{delivery_id}/replay",
    response_model=schemas.WebhookDeliveryOut,
    status_code=201,
)
async def replay_webhook_delivery(
    delivery_id: uuid.UUID,
    admin: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    original = await session.get(WebhookDelivery, delivery_id)
    if original is None:
        raise HTTPException(404, "webhook delivery not found")
    endpoint = await session.get(WebhookEndpoint, original.endpoint_id)
    if endpoint is None or not endpoint.is_active:
        raise HTTPException(409, "webhook endpoint is inactive")
    replay = WebhookDelivery(
        event_id=original.event_id,
        endpoint_id=original.endpoint_id,
        event_type=original.event_type,
        payload=original.payload,
        next_attempt_at=datetime.now(UTC),
        replay_of_id=original.id,
    )
    session.add(replay)
    await session.flush()
    session.add(
        AuditEvent(
            actor=admin.email,
            action="webhook_delivery_replayed",
            entity_type="webhook_delivery",
            entity_id=str(replay.id),
            details={
                "original_delivery_id": str(original.id),
                "endpoint_id": str(original.endpoint_id),
                "event_id": str(original.event_id),
            },
        )
    )
    await session.commit()
    await session.refresh(replay)
    return replay
