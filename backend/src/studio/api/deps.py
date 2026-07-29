"""FastAPI dependencies."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings, get_settings
from studio.core.request_context import set_request_principal
from studio.core.security import AuthenticationError, decode_token
from studio.db.models import ServiceAccount, User, UserRole, UserSession
from studio.engines.registry import EngineRegistry
from studio.services import api_tokens, rate_limits
from studio.storage import Storage


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Session from the app-lifespan-owned engine (see db/session.py docstring)."""
    async with request.app.state.session_factory() as session:
        yield session


def get_app_settings() -> Settings:
    return get_settings()


def get_storage(request: Request) -> Storage:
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
    service_account_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None


def _request_token(request: Request, settings: Settings) -> str | None:
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return request.cookies.get(settings.auth_cookie_name)


async def get_current_user(request: Request) -> AuthenticatedUser:
    """Authenticate using a session that closes before endpoint work begins."""
    cached = getattr(request.state, "authenticated_user", None)
    if isinstance(cached, AuthenticatedUser):
        set_request_principal(cached.email)
        return cached
    settings = get_settings()
    async with request.app.state.session_factory() as session:
        try:
            identity = await _authenticate_request(request, session)
        except HTTPException as exc:
            if exc.status_code == 401 and not settings.auth_disabled:
                await enforce_auth_failure_rate_limit(request, session, settings)
            raise
        principal_value = (
            f"token:{identity.api_token_id}"
            if identity.api_token_id is not None
            else f"principal:{identity.id or identity.email}"
        )
        await enforce_authenticated_rate_limit(
            request,
            session,
            settings,
            principal_value=principal_value,
        )
        request.state.authenticated_user = identity
        set_request_principal(identity.email)
        return identity


async def enforce_auth_failure_rate_limit(
    request: Request,
    session: AsyncSession,
    settings: Settings,
) -> None:
    network_hash = rate_limits.opaque_scope_hash(
        settings,
        "auth-failure-network",
        rate_limits.network_scope_value(request.client.host if request.client else None),
    )
    decision = await rate_limits.consume(
        session,
        scope_hash=network_hash,
        category="auth_failure",
        limit=settings.auth_failure_limit,
        window_seconds=settings.auth_failure_window_seconds,
    )
    await session.commit()
    if not decision.allowed:
        raise rate_limit_exception(
            decision,
            "too many failed authentication attempts",
        )


async def enforce_authenticated_rate_limit(
    request: Request,
    session: AsyncSession,
    settings: Settings,
    *,
    principal_value: str,
) -> None:
    principal_hash = rate_limits.opaque_scope_hash(
        settings,
        "api-principal",
        principal_value,
    )
    decision = await rate_limits.consume(
        session,
        scope_hash=principal_hash,
        category="authenticated_api",
        limit=settings.api_rate_limit_requests,
        window_seconds=settings.api_rate_limit_window_seconds,
    )
    await session.commit()
    request.state.rate_limit = decision
    if not decision.allowed:
        raise rate_limit_exception(decision, "authenticated API rate limit exceeded")


def rate_limit_exception(
    decision: rate_limits.RateLimitDecision,
    message: str,
) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail={
            "code": "rate_limit_exceeded",
            "message": message,
            "retry_after_seconds": decision.retry_after_seconds,
        },
        headers={
            "Retry-After": str(decision.retry_after_seconds),
            "RateLimit-Limit": str(decision.limit),
            "RateLimit-Remaining": str(decision.remaining),
            "RateLimit-Reset": str(decision.reset_epoch),
        },
    )


async def _authenticate_request(request: Request, session: AsyncSession) -> AuthenticatedUser:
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
        api_token, principal = verified
        if isinstance(principal, ServiceAccount):
            identity = AuthenticatedUser(
                principal.id,
                f"service-account:{principal.slug}",
                principal.role,
                False,
                api_token.id,
                frozenset(api_token.scopes),
                principal.id,
            )
        else:
            identity = AuthenticatedUser(
                principal.id,
                principal.email,
                principal.role,
                principal.must_change_password,
                api_token.id,
                frozenset(api_token.scopes),
            )
        _enforce_api_token_scope(request, identity)
        return identity
    try:
        claims = decode_token(settings, token)
    except AuthenticationError:
        raise HTTPException(status_code=401, detail="invalid or expired session") from None
    if claims.session_id is None:
        raise HTTPException(status_code=401, detail="unmanaged session; sign in again")
    user = (
        await session.execute(sa.select(User).where(User.id == claims.subject))
    ).scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="account is unavailable")
    login_session = await session.get(UserSession, claims.session_id)
    now = datetime.now(UTC)
    if (
        login_session is None
        or login_session.user_id != user.id
        or login_session.revoked_at is not None
        or login_session.expires_at <= now
    ):
        raise HTTPException(status_code=401, detail="session was revoked or expired")
    if login_session.last_seen_at <= now - timedelta(minutes=5):
        login_session.last_seen_at = now
        await session.commit()
    return AuthenticatedUser(
        user.id,
        user.email,
        user.role,
        user.must_change_password,
        session_id=login_session.id,
    )


def _enforce_api_token_scope(request: Request, identity: AuthenticatedUser) -> None:
    """Keep PATs away from account/provider administration and enforce coarse scopes."""
    # Authorization must use the raw ASGI routing path.  request.url is
    # reconstructed from client-controlled authority data and must never be a
    # security boundary (CVE-2026-48710).
    path = str(request.scope["path"])
    if path.startswith(
        (
            "/api/v1/settings",
            "/api/v1/engines",
            "/api/v1/developer",
            "/api/v1/operations",
        )
    ):
        raise HTTPException(403, "API tokens cannot access Administration settings")
    if path.startswith("/api/v1/auth/") and path != "/api/v1/auth/me":
        raise HTTPException(403, "API tokens cannot manage accounts")
    identity_path = path.startswith(
        (
            "/api/v1/identities",
            "/api/v1/identity-observations",
            "/api/v1/identity-references",
            "/api/v1/identity-match-assertions",
            "/api/v1/identity-operations",
        )
    )
    jobs_path = path.startswith("/api/v1/jobs")
    audit_path = path.startswith(("/api/v1/audit-events", "/api/v1/audit-retention"))
    storage_path = path.startswith("/api/v1/storage")
    media_path = path.startswith(("/api/v1/media", "/api/v1/assets")) or "/media" in path
    rendering_path = (
        path.startswith("/api/v1/face-replacements")
        or path.startswith("/api/v1/dubbing-renders")
        or "/dubbing" in path
        or path.startswith("/api/v1/voice-lab/renders")
        or path.startswith("/api/v1/voice-model-evaluations")
        or path.startswith("/api/v1/render-batches")
        or (
            path.startswith("/api/v1/voice-profiles")
            and ("/training-data" in path or path.endswith("/train"))
        )
        or (path.startswith("/api/v1/edit-sequences") and path.endswith("/render"))
    )
    models_path = path.startswith(
        (
            "/api/v1/model-providers",
            "/api/v1/evaluation-datasets",
            "/api/v1/evaluation-runs",
            "/api/v1/routing-policies",
            "/api/v1/routes",
            "/api/v1/route-decisions",
            "/api/v1/provider-usage",
        )
    )
    automation_path = path.startswith("/api/v1/automation")
    aliases: set[str] = set()
    if jobs_path and request.method in {"GET", "HEAD", "OPTIONS"}:
        needed = "projects:read"
    elif jobs_path:
        needed = "processing:write"
        aliases.add("projects:write")
    elif automation_path and request.method in {"GET", "HEAD", "OPTIONS"}:
        needed = "automation:read"
    elif automation_path:
        needed = "automation:write"
    elif models_path and request.method in {"GET", "HEAD", "OPTIONS"}:
        needed = "models:read"
    elif models_path:
        needed = "models:admin"
    elif storage_path and request.method in {"GET", "HEAD", "OPTIONS"}:
        needed = "storage:read"
    elif storage_path:
        needed = "storage:admin"
    elif audit_path and request.method in {"GET", "HEAD", "OPTIONS"}:
        needed = "audit:read"
    elif audit_path:
        needed = "audit:admin"
    elif identity_path and request.method in {"GET", "HEAD", "OPTIONS"}:
        needed = "identities:read"
    elif identity_path and (
        "/assertions" in path
        or "/not-same" in path
        or "/references" in path
        or path.startswith("/api/v1/identity-references")
    ):
        needed = "identities:review"
    elif identity_path:
        needed = "identities:admin"
    elif rendering_path and request.method not in {"GET", "HEAD", "OPTIONS"}:
        needed = "rendering:write"
        aliases.add("processing:write")
    elif "/process" in path:
        needed = "processing:write"
    elif media_path and request.method in {"GET", "HEAD", "OPTIONS"}:
        needed = "media:read"
        aliases.add("projects:read")
    elif media_path:
        needed = "media:write"
        aliases.add("projects:write")
    elif request.method in {"GET", "HEAD", "OPTIONS"}:
        needed = "projects:read"
    else:
        needed = "projects:write"
    if needed not in identity.scopes and not aliases.intersection(identity.scopes):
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
