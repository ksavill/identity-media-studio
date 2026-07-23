"""FastAPI app factory: `uvicorn studio.api.app:app --factory`."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import studio
from studio.api import schemas
from studio.api.eventhub import EventHub
from studio.api.observability import EventLoopLagMonitor, RequestTimingMiddleware
from studio.api.routes import (
    auth,
    developer,
    discover,
    engines,
    events,
    jobs,
    mcp,
    media,
    process,
    projects,
    realtime,
    segments,
    speakers,
    voice_lab,
    voices,
)
from studio.api.routes import (
    settings as settings_routes,
)
from studio.core.config import get_settings
from studio.core.logging import configure_logging
from studio.db.session import build_engine, build_session_factory
from studio.engines.registry import EngineRegistry, build_default_registry
from studio.services.auth import seed_initial_admin
from studio.storage import LocalStorage


def app(*, engine_registry: EngineRegistry | None = None) -> FastAPI:
    configure_logging()
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        engine = build_engine()
        application.state.db_engine = engine
        application.state.session_factory = build_session_factory(engine)
        application.state.storage = LocalStorage(settings.data_dir)
        application.state.engines = engine_registry or build_default_registry()
        application.state.eventhub = EventHub(settings.asyncpg_dsn)
        application.state.event_loop_monitor = EventLoopLagMonitor()
        async with application.state.session_factory() as session:
            await seed_initial_admin(session, settings)
        await application.state.eventhub.start()
        application.state.event_loop_monitor.start()
        yield
        await application.state.event_loop_monitor.stop()
        await application.state.eventhub.stop()
        await engine.dispose()

    application = FastAPI(
        title="Studio V4",
        version=studio.__version__,
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.add_middleware(RequestTimingMiddleware, slow_ms=1000.0)

    @application.get("/api/v1/health", response_model=schemas.HealthOut, tags=["health"])
    async def health() -> schemas.HealthOut:
        pool = application.state.db_engine.sync_engine.pool
        return schemas.HealthOut(
            status="ok",
            version=studio.__version__,
            event_loop_lag_ms=round(application.state.event_loop_monitor.latest_ms, 1),
            db_pool_checked_out=pool.checkedout(),
            db_pool_capacity=pool.size() + pool._max_overflow,
        )

    for router in (
        auth.router,
        projects.router,
        media.router,
        process.router,
        jobs.router,
        events.router,
        engines.router,
        settings_routes.router,
        segments.router,
        speakers.router,
        voices.router,
        voice_lab.router,
        realtime.router,
        discover.router,
        developer.router,
    ):
        application.include_router(router, prefix="/api/v1")

    application.include_router(mcp.router)

    _mount_spa(application, settings.frontend_dist)

    return application


def _mount_spa(application: FastAPI, dist: Path | None) -> None:
    """Serve the built frontend from the API container (single-URL mode). The
    catch-all registers after the API routers, so /api/* always wins."""
    if dist is None or not (dist / "index.html").is_file():
        return
    assets = dist / "assets"
    if assets.is_dir():
        application.mount("/assets", StaticFiles(directory=assets), name="assets")
    index = dist / "index.html"

    @application.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        if full_path.startswith(("api/", "assets/")):
            raise HTTPException(404)
        candidate = dist / full_path
        if full_path and ".." not in full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index)
