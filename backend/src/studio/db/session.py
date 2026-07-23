"""Async engine / session factory.

Engines hold loop-bound pooled connections, so they must be owned by whoever owns
the event loop: the API creates one per app lifespan (app.state), the worker one per
process. No module-level caching — that breaks the moment a second loop appears.
"""

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from studio.core.config import get_settings


def build_engine() -> AsyncEngine:
    return create_async_engine(get_settings().database_url, pool_pre_ping=True)


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
