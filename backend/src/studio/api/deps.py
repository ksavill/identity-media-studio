"""FastAPI dependencies."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import sqlalchemy as sa
from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings, get_settings
from studio.core.security import AuthenticationError, decode_token
from studio.db.models import User, UserRole
from studio.engines.registry import EngineRegistry
from studio.services import api_tokens
from studio.storage import LocalStorage


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Session from the app-lifespan-owned engine (see db/session.py docstring)."""
    async with request.app.state.session_factory() as session:
        yield session


def get_app_settings() -> Settings:
    return get_settings()


def get_storage(request: Request) -> LocalStorage:
    return request.app.state.storage


def get_registry(request: Request) -> EngineRegistry:
    return request.app.state.engines


@dataclass(frozen=True)
class AuthenticatedUser:
    id: uuid.UUID | None
    email: str
    role: UserRole
    must_change_password: bool = False
    api_token_id: uuid.UUID | None = None
    scopes: frozenset[str] = frozenset()


def _request_token(request: Request, settings: Settings) -> str | None:
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return request.cookies.get(settings.auth_cookie_name)


async def get_current_user(request: Request) -> AuthenticatedUser:
    """Authenticate using a session that closes before endpoint work begins."""
    async with request.app.state.session_factory() as session:
        return await _authenticate_request(request, session)


async def _authenticate_request(
    request: Request, session: AsyncSession
) -> AuthenticatedUser:
    settings = get_settings()
    if settings.auth_disabled:
        return AuthenticatedUser(None, "local", UserRole.ADMIN)
    token = _request_token(request, settings)
    if not token:
        raise HTTPException(status_code=401, detail="authentication required")
    if token.startswith(api_tokens.TOKEN_PREFIX):
        verified = await api_tokens.verify(session, token)
        if verified is None:
            raise HTTPException(status_code=401, detail="invalid, expired, or revoked API token")
        api_token, user = verified
        identity = AuthenticatedUser(
            user.id,
            user.email,
            user.role,
            user.must_change_password,
            api_token.id,
            frozenset(api_token.scopes),
        )
        _enforce_api_token_scope(request, identity)
        return identity
    try:
        claims = decode_token(settings, token)
    except AuthenticationError:
        raise HTTPException(status_code=401, detail="invalid or expired session") from None
    user = (
        await session.execute(sa.select(User).where(User.id == claims.subject))
    ).scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="account is unavailable")
    return AuthenticatedUser(user.id, user.email, user.role, user.must_change_password)


def _enforce_api_token_scope(request: Request, identity: AuthenticatedUser) -> None:
    """Keep PATs away from account/provider administration and enforce coarse scopes."""
    path = request.url.path
    if path.startswith(("/api/v1/settings", "/api/v1/engines", "/api/v1/developer")):
        raise HTTPException(403, "API tokens cannot access Administration settings")
    if path.startswith("/api/v1/auth/") and path != "/api/v1/auth/me":
        raise HTTPException(403, "API tokens cannot manage accounts")
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        needed = "projects:read"
    elif "/process" in path:
        needed = "processing:write"
    else:
        needed = "projects:write"
    if needed not in identity.scopes:
        raise HTTPException(403, f"API token requires scope {needed}")


async def require_stream_user(request: Request) -> AuthenticatedUser:
    """Authenticate a long-lived response without retaining a DB session.

    Yield dependencies normally live until a streaming response finishes. Opening the
    session here guarantees the authentication transaction and pooled connection are
    released before the endpoint constructs its stream.
    """
    user = await get_current_user(request)
    if user.must_change_password:
        raise HTTPException(status_code=403, detail="password change required")
    return user


async def require_user(
    user: AuthenticatedUser = Depends(get_current_user),
) -> AuthenticatedUser:
    if user.must_change_password:
        raise HTTPException(status_code=403, detail="password change required")
    return user


async def require_admin(
    user: AuthenticatedUser = Depends(require_user),
) -> AuthenticatedUser:
    if user.role != UserRole.ADMIN:
        raise HTTPException(status_code=403, detail="administrator access required")
    return user
