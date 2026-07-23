"""Authentication account lifecycle and initial-admin seeding."""

import asyncio
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import Settings
from studio.core.security import hash_password
from studio.db.models import AuditEvent, User, UserRole


def normalize_email(email: str) -> str:
    normalized = email.strip().lower()
    if not normalized or "@" not in normalized or len(normalized) > 320:
        raise ValueError("a valid email address is required")
    return normalized


async def seed_initial_admin(session: AsyncSession, settings: Settings) -> User:
    email = normalize_email(settings.initial_admin_email)
    existing = (
        await session.execute(sa.select(User).where(sa.func.lower(User.email) == email))
    ).scalar_one_or_none()
    if existing is not None:
        changed = False
        if existing.role != UserRole.ADMIN:
            existing.role = UserRole.ADMIN
            changed = True
        if not existing.is_active:
            existing.is_active = True
            changed = True
        if changed:
            session.add(
                AuditEvent(
                    actor="system",
                    action="initial_admin_repaired",
                    entity_type="user",
                    entity_id=str(existing.id),
                    details={"email": email, "role": "admin", "active": True},
                )
            )
            await session.commit()
        return existing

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


async def record_login(session: AsyncSession, user: User) -> None:
    user.last_login_at = datetime.now(UTC)
    session.add(
        AuditEvent(
            actor=user.email,
            action="login_succeeded",
            entity_type="user",
            entity_id=str(user.id),
            details={},
        )
    )
    await session.commit()
