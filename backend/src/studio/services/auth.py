"""Authentication account lifecycle and initial-admin seeding."""

import asyncio
import hashlib
import hmac
import re
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings
from studio.core.security import hash_password
from studio.db.models import AuditEvent, User, UserRole, UserSession

_USERNAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9._-]{1,62}[a-z0-9])?$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+$")


def normalize_account_identifier(identifier: str) -> str:
    """Canonicalize a local username or email-shaped account identifier."""
    normalized = identifier.strip().lower()
    if (
        not normalized
        or len(normalized) > 320
        or (
            not _EMAIL_RE.fullmatch(normalized)
            and not _USERNAME_RE.fullmatch(normalized)
        )
    ):
        raise ValueError("a valid username or email address is required")
    return normalized


def is_email_identifier(identifier: str) -> bool:
    return bool(_EMAIL_RE.fullmatch(identifier.strip()))


async def seed_initial_admin(session: AsyncSession, settings: Settings) -> User | None:
    email = normalize_account_identifier(settings.initial_admin_email)
    existing = (
        await session.execute(sa.select(User).where(sa.func.lower(User.email) == email))
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    # Bootstrap exactly once. Restarts must not undo a deliberate account
    # disable/demotion, and changing the configured email must not create
    # another administrator after the workspace already has users.
    if await session.scalar(sa.select(sa.func.count()).select_from(User)):
        return None

    password_hash = await asyncio.to_thread(
        hash_password, settings.initial_admin_password.get_secret_value()
    )
    admin = User(
        email=email,
        password_hash=password_hash,
        role=UserRole.ADMIN,
        is_active=True,
        must_change_password=settings.initial_admin_force_password_change,
    )
    session.add(admin)
    try:
        await session.flush()
        session.add(
            AuditEvent(
                actor="system",
                action="initial_admin_seeded",
                entity_type="user",
                entity_id=str(admin.id),
                details={"email": email},
            )
        )
        await session.commit()
        return admin
    except IntegrityError:
        # Multiple API replicas can race during the very first startup. The unique
        # email constraint selects the winner; every replica then uses that account.
        await session.rollback()
        seeded = (
            await session.execute(sa.select(User).where(sa.func.lower(User.email) == email))
        ).scalar_one()
        return seeded


async def record_login(
    session: AsyncSession,
    user: User,
    *,
    session_id=None,
) -> None:
    user.last_login_at = datetime.now(UTC)
    session.add(
        AuditEvent(
            actor=user.email,
            action="login_succeeded",
            entity_type="user",
            entity_id=str(user.id),
            details={"session_id": str(session_id)} if session_id else {},
        )
    )


def session_client_evidence(
    settings: Settings,
    *,
    user_agent: str | None,
    client_host: str | None,
) -> tuple[str, str]:
    """Return bounded device text plus an irreversible deployment-local network hint."""
    sanitized_agent = re.sub(r"[\x00-\x1f\x7f]+", " ", user_agent or "").strip()[:500]
    network_hash = ""
    if client_host:
        network_hash = hmac.new(
            settings.secret_key.get_secret_value().encode("utf-8"),
            client_host.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()[:32]
    return sanitized_agent, network_hash


async def revoke_user_sessions(
    session: AsyncSession,
    *,
    user_id,
    revoked_by_id,
    reason: str,
    except_session_id=None,
) -> int:
    conditions = [
        UserSession.user_id == user_id,
        UserSession.revoked_at.is_(None),
    ]
    if except_session_id is not None:
        conditions.append(UserSession.id != except_session_id)
    result = await session.execute(
        sa.update(UserSession)
        .where(*conditions)
        .values(
            revoked_at=datetime.now(UTC),
            revoked_by_id=revoked_by_id,
            revoke_reason=reason[:500],
        )
    )
    return int(getattr(result, "rowcount", 0) or 0)
