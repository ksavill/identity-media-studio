"""Cookie/bearer authentication and administrator-managed local accounts."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    get_current_user,
    get_session,
    rate_limit_exception,
    require_admin,
)
from studio.core.config import Settings, get_settings
from studio.core.security import (
    AuthenticationError,
    create_token,
    decode_token,
    hash_password,
    validate_new_password,
    verify_password,
)
from studio.db.models import AuditEvent, User, UserRole, UserSession
from studio.services import rate_limits
from studio.services.auth import (
    normalize_account_identifier,
    record_login,
    revoke_user_sessions,
    session_client_evidence,
)

router = APIRouter(prefix="/auth", tags=["auth"])

_DUMMY_PASSWORD_HASH = (
    "scrypt$16384$8$1$jeFpYF6QuWbIgGLhN-L0ng$"
    "_UdbV6MBSmjodti_016HEUsQdbtfT_0ZYl9uonZxfig"
)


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
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    settings = get_settings()
    network_hash = rate_limits.opaque_scope_hash(
        settings,
        "login-network",
        rate_limits.network_scope_value(
            request.client.host if request.client else None
        ),
    )
    try:
        email = normalize_account_identifier(body.email)
    except ValueError:
        email = None
    account_hash = rate_limits.opaque_scope_hash(
        settings,
        "login-account",
        email or body.email,
    )
    network_decision = await rate_limits.consume(
        session,
        scope_hash=network_hash,
        category="login",
        limit=settings.login_network_limit,
        window_seconds=settings.login_window_seconds,
    )
    account_decision = await rate_limits.consume(
        session,
        scope_hash=account_hash,
        category="login",
        limit=settings.login_account_limit,
        window_seconds=settings.login_window_seconds,
    )
    denied = not network_decision.allowed or not account_decision.allowed
    if denied and (
        network_decision.count == network_decision.limit + 1
        or account_decision.count == account_decision.limit + 1
    ):
        session.add(
            AuditEvent(
                actor="anonymous",
                action="login_rate_limited",
                entity_type="authentication",
                entity_id=account_hash[:32],
                details={
                    "account_scope_hash": account_hash[:32],
                    "network_scope_hash": network_hash[:32],
                    "account_limit_reached": not account_decision.allowed,
                    "network_limit_reached": not network_decision.allowed,
                },
            )
        )
    await session.commit()
    if denied:
        decision = (
            account_decision
            if not account_decision.allowed
            else network_decision
        )
        raise rate_limit_exception(decision, "too many sign-in attempts")
    user = (
        await session.execute(sa.select(User).where(sa.func.lower(User.email) == email))
    ).scalar_one_or_none() if email is not None else None
    candidate_hash = user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
    password_matches = await asyncio.to_thread(
        verify_password,
        body.password,
        candidate_hash,
    )
    password_valid = bool(
        user is not None
        and user.is_active
        and password_matches
    )
    if not password_valid:
        raise HTTPException(401, "invalid username or password")
    assert user is not None
    session_id = uuid.uuid4()
    expires_in = settings.auth_token_expire_hours * 60 * 60
    user_agent, network_hash = session_client_evidence(
        settings,
        user_agent=request.headers.get("user-agent"),
        client_host=request.client.host if request.client else None,
    )
    login_session = UserSession(
        id=session_id,
        user_id=user.id,
        expires_at=datetime.now(UTC) + timedelta(seconds=expires_in),
        user_agent=user_agent,
        network_hash=network_hash,
    )
    session.add(login_session)
    await rate_limits.clear_scope(
        session,
        scope_hash=account_hash,
        category="login",
    )
    await record_login(session, user, session_id=session_id)
    await session.commit()
    token = create_token(settings, user.id, session_id=session_id)
    _set_session_cookie(response, settings, token)
    return schemas.LoginOut(
        access_token=token,
        expires_in=expires_in,
        user=schemas.UserOut.model_validate(user),
    )


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    settings = get_settings()
    token = request.cookies.get(settings.auth_cookie_name)
    authorization = request.headers.get("authorization", "")
    if token is None and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if token:
        try:
            claims = decode_token(settings, token)
        except AuthenticationError:
            claims = None
        if claims and claims.session_id:
            login_session = await session.get(UserSession, claims.session_id)
            if login_session is not None and login_session.revoked_at is None:
                now = datetime.now(UTC)
                login_session.revoked_at = now
                login_session.revoked_by_id = claims.subject
                login_session.revoke_reason = "self logout"
                user = await session.get(User, claims.subject)
                session.add(
                    AuditEvent(
                        actor=user.email if user else "unknown",
                        action="session_revoked",
                        entity_type="user_session",
                        entity_id=str(login_session.id),
                        details={"reason": "self logout", "current": True},
                    )
                )
                await session.commit()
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
        raise HTTPException(
            400, "password changes are unavailable while authentication is disabled"
        )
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
    revoked = await revoke_user_sessions(
        session,
        user_id=user.id,
        revoked_by_id=user.id,
        reason="password changed",
        except_session_id=identity.session_id,
    )
    if revoked:
        await events.emit(
            session,
            "session",
            action="password_changed",
            user_id=str(user.id),
        )
    session.add(
        AuditEvent(
            actor=user.email,
            action="password_changed",
            entity_type="user",
            entity_id=str(user.id),
            details={"other_sessions_revoked": revoked},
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
        token=create_token(
            settings,
            identity.id,
            token_type="realtime",
            lifetime_seconds=expires_in,
            session_id=identity.session_id,
        ),
        expires_in=expires_in,
    )


def _session_out(
    login_session: UserSession,
    user: User,
    *,
    current_session_id: uuid.UUID | None,
) -> schemas.UserSessionOut:
    now = datetime.now(UTC)
    status = (
        "revoked"
        if login_session.revoked_at is not None
        else "expired"
        if login_session.expires_at <= now
        else "active"
    )
    return schemas.UserSessionOut(
        id=login_session.id,
        user_id=user.id,
        user_email=user.email,
        user_agent=login_session.user_agent,
        network_hash=login_session.network_hash,
        created_at=login_session.created_at,
        last_seen_at=login_session.last_seen_at,
        expires_at=login_session.expires_at,
        revoked_at=login_session.revoked_at,
        revoke_reason=login_session.revoke_reason,
        status=status,
        current=login_session.id == current_session_id,
    )


@router.get("/sessions", response_model=list[schemas.UserSessionOut])
async def list_sessions(
    all_users: bool = Query(default=False),
    include_revoked: bool = Query(default=True),
    identity: AuthenticatedUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if identity.id is None:
        return []
    if all_users and identity.role != UserRole.ADMIN:
        raise HTTPException(403, "administrator access required for all-user sessions")
    query = (
        sa.select(UserSession, User)
        .join(User, User.id == UserSession.user_id)
        .order_by(UserSession.created_at.desc())
        .limit(500)
    )
    if not all_users:
        query = query.where(UserSession.user_id == identity.id)
    if not include_revoked:
        query = query.where(
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > datetime.now(UTC),
        )
    rows = (await session.execute(query)).all()
    return [
        _session_out(login_session, user, current_session_id=identity.session_id)
        for login_session, user in rows
    ]


@router.delete("/sessions/{session_id}", status_code=204)
async def revoke_session(
    session_id: uuid.UUID,
    response: Response,
    identity: AuthenticatedUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if identity.id is None:
        raise HTTPException(400, "sessions are unavailable while authentication is disabled")
    login_session = await session.get(UserSession, session_id)
    if login_session is None:
        raise HTTPException(404, "session not found")
    if login_session.user_id != identity.id and identity.role != UserRole.ADMIN:
        raise HTTPException(404, "session not found")
    if login_session.revoked_at is None:
        login_session.revoked_at = datetime.now(UTC)
        login_session.revoked_by_id = identity.id
        login_session.revoke_reason = (
            "administrator remote revocation"
            if login_session.user_id != identity.id
            else "user remote revocation"
        )
        session.add(
            AuditEvent(
                actor=identity.email,
                action="session_revoked",
                entity_type="user_session",
                entity_id=str(login_session.id),
                details={
                    "user_id": str(login_session.user_id),
                    "current": login_session.id == identity.session_id,
                    "reason": login_session.revoke_reason,
                },
            )
        )
        await events.emit(
            session,
            "session",
            action="session_revoked",
            user_id=str(login_session.user_id),
            session_id=str(login_session.id),
        )
        await session.commit()
    if login_session.id == identity.session_id:
        settings = get_settings()
        response.delete_cookie(
            settings.auth_cookie_name,
            path="/",
            secure=settings.environment == "prod",
            httponly=True,
            samesite="lax",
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
        email = normalize_account_identifier(body.email)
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
        raise HTTPException(409, "an account with that username or email already exists") from None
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
    revoke_reason = "account disabled" if body.is_active is False else None
    if body.new_password is not None:
        try:
            validate_new_password(body.new_password)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        user.password_hash = await asyncio.to_thread(hash_password, body.new_password)
        user.must_change_password = (
            body.must_change_password if body.must_change_password is not None else True
        )
        revoke_reason = "administrator password reset"
    elif body.must_change_password is not None:
        user.must_change_password = body.must_change_password
    revoked_sessions = 0
    if revoke_reason is not None:
        revoked_sessions = await revoke_user_sessions(
            session,
            user_id=user.id,
            revoked_by_id=admin.id,
            reason=revoke_reason,
        )
        if revoked_sessions:
            await events.emit(
                session,
                "session",
                action="account_sessions_revoked",
                user_id=str(user.id),
            )
    session.add(
        AuditEvent(
            actor=admin.email,
            action="user_updated",
            entity_type="user",
            entity_id=str(user.id),
            details={
                "role": user.role.value,
                "active": user.is_active,
                "sessions_revoked": revoked_sessions,
                "session_revoke_reason": revoke_reason,
            },
        )
    )
    await session.commit()
    await session.refresh(user)
    return user
