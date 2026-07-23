"""Cookie/bearer authentication and administrator-managed local accounts."""

import asyncio
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_current_user, get_session, require_admin
from studio.core.config import Settings, get_settings
from studio.core.security import create_token, hash_password, validate_new_password, verify_password
from studio.db.models import AuditEvent, User, UserRole
from studio.services.auth import normalize_email, record_login

router = APIRouter(prefix="/auth", tags=["auth"])


def _role(value: str) -> UserRole:
    try:
        return UserRole(value)
    except ValueError:
        raise HTTPException(400, f"role must be one of {[r.value for r in UserRole]}") from None


def _set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    max_age = settings.auth_token_expire_hours * 60 * 60
    response.set_cookie(
        settings.auth_cookie_name,
        token,
        max_age=max_age,
        httponly=True,
        secure=settings.environment == "prod",
        samesite="lax",
        path="/",
    )


@router.post("/login", response_model=schemas.LoginOut)
async def login(
    body: schemas.LoginIn,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    settings = get_settings()
    try:
        email = normalize_email(body.email)
    except ValueError:
        raise HTTPException(401, "invalid email or password") from None
    user = (
        await session.execute(sa.select(User).where(sa.func.lower(User.email) == email))
    ).scalar_one_or_none()
    password_valid = bool(
        user is not None
        and user.is_active
        and await asyncio.to_thread(verify_password, body.password, user.password_hash)
    )
    if not password_valid:
        raise HTTPException(401, "invalid email or password")
    assert user is not None
    await record_login(session, user)
    token = create_token(settings, user.id)
    _set_session_cookie(response, settings, token)
    return schemas.LoginOut(
        access_token=token,
        expires_in=settings.auth_token_expire_hours * 60 * 60,
        user=schemas.UserOut.model_validate(user),
    )


@router.post("/logout", status_code=204)
async def logout(response: Response):
    settings = get_settings()
    response.delete_cookie(
        settings.auth_cookie_name,
        path="/",
        secure=settings.environment == "prod",
        httponly=True,
        samesite="lax",
    )


@router.get("/me", response_model=schemas.UserOut)
async def me(
    identity: AuthenticatedUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if identity.id is None:
        # Only reachable in explicit development bypass mode.
        return schemas.UserOut(
            id=uuid.UUID(int=0),
            email=identity.email,
            role=identity.role.value,
            is_active=True,
            must_change_password=False,
            last_login_at=None,
            created_at=datetime.now(UTC),
        )
    user = await session.get(User, identity.id)
    if user is None:
        raise HTTPException(401, "account is unavailable")
    return user


@router.post("/change-password", response_model=schemas.UserOut)
async def change_password(
    body: schemas.ChangePasswordIn,
    identity: AuthenticatedUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if identity.id is None:
        raise HTTPException(400, "password changes are unavailable while authentication is disabled")
    user = await session.get(User, identity.id)
    if user is None or not await asyncio.to_thread(
        verify_password, body.current_password, user.password_hash
    ):
        raise HTTPException(400, "current password is incorrect")
    try:
        validate_new_password(body.new_password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if await asyncio.to_thread(verify_password, body.new_password, user.password_hash):
        raise HTTPException(400, "new password must differ from the current password")
    user.password_hash = await asyncio.to_thread(hash_password, body.new_password)
    user.must_change_password = False
    session.add(
        AuditEvent(
            actor=user.email,
            action="password_changed",
            entity_type="user",
            entity_id=str(user.id),
            details={},
        )
    )
    await session.commit()
    await session.refresh(user)
    return user


@router.post("/realtime-token", response_model=schemas.RealtimeTokenOut)
async def realtime_token(identity: AuthenticatedUser = Depends(get_current_user)):
    if identity.must_change_password:
        raise HTTPException(403, "password change required")
    if identity.id is None:
        return schemas.RealtimeTokenOut(token="local", expires_in=300)
    settings = get_settings()
    expires_in = settings.realtime_token_expire_minutes * 60
    return schemas.RealtimeTokenOut(
        token=create_token(settings, identity.id, token_type="realtime", lifetime_seconds=expires_in),
        expires_in=expires_in,
    )


@router.get("/users", response_model=list[schemas.UserOut], dependencies=[Depends(require_admin)])
async def list_users(session: AsyncSession = Depends(get_session)):
    return list((await session.execute(sa.select(User).order_by(User.email))).scalars())


@router.post(
    "/users",
    response_model=schemas.UserOut,
    status_code=201,
)
async def create_user(
    body: schemas.UserCreate,
    admin: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    try:
        email = normalize_email(body.email)
        validate_new_password(body.password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    password_hash = await asyncio.to_thread(hash_password, body.password)
    user = User(
        email=email,
        password_hash=password_hash,
        role=_role(body.role),
        is_active=True,
        must_change_password=body.must_change_password,
    )
    session.add(user)
    try:
        await session.flush()
        session.add(
            AuditEvent(
                actor=admin.email,
                action="user_created",
                entity_type="user",
                entity_id=str(user.id),
                details={"email": email, "role": user.role.value},
            )
        )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(409, "an account with that email already exists") from None
    await session.refresh(user)
    return user


@router.patch("/users/{user_id}", response_model=schemas.UserOut)
async def update_user(
    user_id: uuid.UUID,
    body: schemas.UserPatch,
    admin: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(404, "user not found")
    if admin.id == user.id and body.is_active is False:
        raise HTTPException(400, "you cannot disable your own account")
    if body.role is not None:
        if admin.id == user.id and body.role != UserRole.ADMIN.value:
            raise HTTPException(400, "you cannot remove your own administrator role")
        user.role = _role(body.role)
    if body.is_active is not None:
        user.is_active = body.is_active
    if body.new_password is not None:
        try:
            validate_new_password(body.new_password)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        user.password_hash = await asyncio.to_thread(hash_password, body.new_password)
        user.must_change_password = (
            body.must_change_password if body.must_change_password is not None else True
        )
    elif body.must_change_password is not None:
        user.must_change_password = body.must_change_password
    session.add(
        AuditEvent(
            actor=admin.email,
            action="user_updated",
            entity_type="user",
            entity_id=str(user.id),
            details={"role": user.role.value, "active": user.is_active},
        )
    )
    await session.commit()
    await session.refresh(user)
    return user
