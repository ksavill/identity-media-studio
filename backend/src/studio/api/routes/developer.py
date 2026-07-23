"""Administrator API-token lifecycle for REST and MCP clients."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_session, require_admin
from studio.db.models import ApiToken, AuditEvent
from studio.services import api_tokens

router = APIRouter(prefix="/developer", tags=["developer"])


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
    token = ApiToken(
        name=body.name.strip(),
        token_prefix=secret[:20],
        token_hash=api_tokens.hash_secret(secret),
        scopes=scopes,
        created_by_id=admin.id,
        expires_at=expires_at,
    )
    session.add(token)
    await session.flush()
    session.add(AuditEvent(
        actor=admin.email,
        action="api_token_created",
        entity_type="api_token",
        entity_id=str(token.id),
        details={"name": token.name, "scopes": scopes},
    ))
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
        session.add(AuditEvent(
            actor=admin.email,
            action="api_token_revoked",
            entity_type="api_token",
            entity_id=str(token.id),
            details={"name": token.name},
        ))
        await session.commit()
