"""FastAPI app factory: `uvicorn studio.api.app:app --factory`."""

import asyncio
import secrets
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path

import sqlalchemy as sa
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

import studio
from studio.api import schemas
from studio.api.deps import (
    enforce_auth_failure_rate_limit,
    enforce_authenticated_rate_limit,
    get_current_user,
)
from studio.api.eventhub import EventHub
from studio.api.idempotency import IdempotencyMiddleware
from studio.api.idempotency import prune_expired as prune_idempotency
from studio.api.network_access import NetworkAccessPolicy, NetworkGuardMiddleware
from studio.api.observability import (
    EventLoopLagMonitor,
    RequestTimingMiddleware,
    SecurityHeadersMiddleware,
)
from studio.api.request_limits import RequestBodyLimitMiddleware
from studio.api.routes import (
    auth,
    automation,
    capture,
    catalog,
    developer,
    discover,
    dubbing,
    editor,
    engines,
    events,
    external_reviews,
    face_replacements,
    identities,
    jobs,
    mcp,
    media,
    model_providers,
    notifications,
    operations,
    photos,
    presence,
    process,
    projects,
    pronunciations,
    realtime,
    render_batches,
    reviews,
    segments,
    speakers,
    storage,
    transcript_safety,
    voice_lab,
    voice_model_evaluations,
    voices,
)
from studio.api.routes import (
    help as help_routes,
)
from studio.api.routes import (
    settings as settings_routes,
)
from studio.api.sensitive_audit import SensitiveAccessAuditMiddleware
from studio.core.config import get_settings
from studio.core.logging import configure_logging, get_logger
from studio.core.request_context import RequestContextMiddleware, request_principal
from studio.core.tracing import asgi_tracing_middleware_class, configure_tracing
from studio.db.models import AuditEvent
from studio.db.session import build_engine, build_session_factory
from studio.engines.base import EngineTask
from studio.engines.registry import EngineRegistry, build_default_registry
from studio.services import database_monitoring as database_monitoring_svc
from studio.services import metrics as metrics_svc
from studio.services import operations as operations_svc
from studio.services import processing_quotas, provider_routing, rate_limits
from studio.services import settings as settings_svc
from studio.services.auth import seed_initial_admin
from studio.storage import build_storage

log = get_logger("studio.api.app")


async def _prune_housekeeping_records(application: FastAPI) -> None:
    while True:
        await asyncio.sleep(3600)
        try:
            async with application.state.session_factory() as session:
                upload_count = await media.prune_expired_upload_sessions(
                    session,
                    application.state.storage,
                )
                object_upload_count = (
                    await media.prune_expired_object_upload_sessions(
                        application.state.storage
                    )
                )
                rate_limit_count = await rate_limits.prune_expired(session)
                idempotency_count = await prune_idempotency(session)
                await session.commit()
            if (
                upload_count
                or object_upload_count
                or rate_limit_count
                or idempotency_count
            ):
                log.info(
                    "expired_housekeeping_records_pruned",
                    upload_sessions=upload_count,
                    object_upload_sessions=object_upload_count,
                    rate_limit_buckets=rate_limit_count,
                    idempotency_records=idempotency_count,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("rate_limit_bucket_prune_failed")


def app(*, engine_registry: EngineRegistry | None = None) -> FastAPI:
    configure_logging()
    settings = get_settings()
    tracing_active = configure_tracing(settings)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        engine = build_engine()
        application.state.db_engine = engine
        application.state.session_factory = build_session_factory(engine)
        application.state.storage = build_storage(settings)
        application.state.engines = engine_registry or build_default_registry()
        application.state.eventhub = EventHub(settings.asyncpg_dsn)
        application.state.event_loop_monitor = EventLoopLagMonitor()
        application.state.realtime_slots = asyncio.Semaphore(
            settings.realtime_max_connections
        )
        async with application.state.session_factory() as session:
            await seed_initial_admin(session, settings)
            encrypted_legacy_secrets = await settings_svc.encrypt_legacy_secrets(
                session,
                settings,
            )
            secrets = await settings_svc.resolve_secrets(session, settings)
            await provider_routing.sync_registry(
                session,
                application.state.engines,
                secrets,
            )
            await media.prune_expired_upload_sessions(
                session,
                application.state.storage,
            )
            await media.prune_expired_object_upload_sessions(
                application.state.storage
            )
            await rate_limits.prune_expired(session)
            await session.commit()
            if encrypted_legacy_secrets:
                log.info(
                    "legacy_database_secrets_encrypted",
                    count=encrypted_legacy_secrets,
                )
        await application.state.eventhub.start()
        application.state.event_loop_monitor.start()
        housekeeping_pruner = asyncio.create_task(
            _prune_housekeeping_records(application),
            name="housekeeping-pruner",
        )
        try:
            yield
        finally:
            housekeeping_pruner.cancel()
            await asyncio.gather(housekeeping_pruner, return_exceptions=True)
            await application.state.event_loop_monitor.stop()
            await application.state.eventhub.stop()
            await engine.dispose()

    application = FastAPI(
        title="Studio V4",
        version=studio.__version__,
        lifespan=lifespan,
    )
    application.state.operations_status_cache = operations_svc.OperationsStatusCache()
    application.state.database_monitoring_cache = (
        database_monitoring_svc.DatabaseMonitoringCache()
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.add_middleware(RequestTimingMiddleware, slow_ms=1000.0)
    application.add_middleware(IdempotencyMiddleware)
    application.add_middleware(SecurityHeadersMiddleware)
    application.add_middleware(SensitiveAccessAuditMiddleware)
    application.add_middleware(RequestContextMiddleware)
    application.add_middleware(RequestBodyLimitMiddleware, settings=settings)
    application.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=settings.allowed_hosts,
    )
    # Outermost: normalize the trusted-proxy client/scheme and reject disallowed
    # networks before any other middleware inspects the request.
    application.add_middleware(
        NetworkGuardMiddleware,
        policy=NetworkAccessPolicy.from_settings(settings),
    )
    if tracing_active:
        # Outermost server span covering the whole request lifecycle.
        application.add_middleware(asgi_tracing_middleware_class())

    @application.exception_handler(processing_quotas.ProcessingQuotaExceeded)
    async def processing_quota_exceeded(
        request: Request,
        exc: processing_quotas.ProcessingQuotaExceeded,
    ):
        try:
            async with request.app.state.session_factory() as audit_session:
                audit_session.add(
                    AuditEvent(
                        actor=request_principal() or "system",
                        action="processing_quota_denied",
                        entity_type=(
                            "project" if exc.project_id is not None else "workspace"
                        ),
                        entity_id=(
                            str(exc.project_id)
                            if exc.project_id is not None
                            else "workspace"
                        ),
                        details={
                            "dimension": exc.dimension,
                            "limit": exc.limit,
                            "current": exc.current,
                        },
                    )
                )
                await audit_session.commit()
        except Exception:
            log.exception(
                "processing_quota_denial_audit_failed",
                project_id=str(exc.project_id) if exc.project_id else None,
                dimension=exc.dimension,
            )
        return JSONResponse(
            {
                "detail": {
                    "code": "processing_quota_exceeded",
                    "message": str(exc),
                    "dimension": exc.dimension,
                    "limit": exc.limit,
                    "current": exc.current,
                    "retry_after_seconds": exc.retry_after_seconds,
                }
            },
            status_code=429,
            headers={"Retry-After": str(exc.retry_after_seconds)},
        )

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

    @application.get(
        "/api/v1/health/live",
        response_model=schemas.HealthOut,
        tags=["health"],
    )
    async def liveness() -> schemas.HealthOut:
        return await health()

    @application.get(
        "/api/v1/health/ready",
        response_model=schemas.ReadinessOut,
        tags=["health"],
    )
    async def readiness():
        dependencies: dict[str, schemas.ReadinessDependencyOut] = {}
        secrets: dict[str, str | None] = {}
        database_started = time.perf_counter()
        try:
            async with application.state.session_factory() as session:
                await session.execute(sa.select(1))
                secrets = await settings_svc.resolve_secrets(session, settings)
            database_status = "ready"
        except Exception:
            database_status = "unavailable"
        dependencies["database"] = schemas.ReadinessDependencyOut(
            status=database_status,
            latency_ms=round((time.perf_counter() - database_started) * 1000, 1),
        )

        storage_started = time.perf_counter()
        try:
            await asyncio.to_thread(application.state.storage.check_ready)
            storage_status = "ready"
        except Exception:
            storage_status = "unavailable"
        dependencies["storage"] = schemas.ReadinessDependencyOut(
            status=storage_status,
            latency_ms=round((time.perf_counter() - storage_started) * 1000, 1),
            backend=application.state.storage.backend,
        )

        for name, executable in (
            ("ffmpeg", settings.ffmpeg_path),
            ("ffprobe", settings.ffprobe_path),
        ):
            started = time.perf_counter()
            available = shutil.which(executable) is not None
            dependencies[name] = schemas.ReadinessDependencyOut(
                status="ready" if available else "unavailable",
                latency_ms=round((time.perf_counter() - started) * 1000, 1),
            )

        def inspect_engines():
            rows = []
            for engine in application.state.engines.all():
                try:
                    available = (
                        database_status == "ready"
                        and engine.status(secrets).available
                    )
                except Exception:
                    available = False
                rows.append(
                    schemas.EngineReadinessOut(
                        id=engine.id,
                        task=engine.task.value,
                        status="ready" if available else "unavailable",
                    )
                )
            return rows

        engine_rows = await asyncio.to_thread(inspect_engines)
        tasks = [task.value for task in EngineTask]
        capabilities = {
            task: any(row.task == task and row.status == "ready" for row in engine_rows)
            for task in tasks
        }
        status = (
            "ready"
            if all(row.status == "ready" for row in dependencies.values())
            else "not_ready"
        )
        payload = schemas.ReadinessOut(
            status=status,
            version=studio.__version__,
            dependencies=dependencies,
            engines=engine_rows,
            capabilities=capabilities,
        )
        return JSONResponse(
            payload.model_dump(mode="json"),
            status_code=200 if status == "ready" else 503,
        )

    @application.get("/api/v1/metrics", tags=["health"])
    async def prometheus_metrics(request: Request):
        if settings.metrics_token is not None:
            async with application.state.session_factory() as session:
                authorization = request.headers.get("authorization", "")
                expected = f"Bearer {settings.metrics_token.get_secret_value()}"
                if not secrets.compare_digest(authorization, expected):
                    await enforce_auth_failure_rate_limit(request, session, settings)
                    raise HTTPException(
                        401,
                        "valid metrics bearer token required",
                        headers={"WWW-Authenticate": "Bearer"},
                    )
                await enforce_authenticated_rate_limit(
                    request,
                    session,
                    settings,
                    principal_value="metrics-exporter",
                )
        else:
            identity = await get_current_user(request)
            if identity.must_change_password:
                raise HTTPException(403, "password change required")
            if identity.role.value != "admin":
                raise HTTPException(403, "administrator access required")
        return Response(
            content=await metrics_svc.render_prometheus_metrics(application),
            media_type="text/plain; version=0.0.4",
        )

    for router in (
        auth.router,
        catalog.router,
        capture.router,
        automation.router,
        projects.router,
        pronunciations.router,
        media.router,
        dubbing.router,
        external_reviews.router,
        model_providers.router,
        notifications.router,
        operations.router,
        photos.router,
        presence.router,
        editor.router,
        face_replacements.router,
        help_routes.router,
        process.router,
        jobs.router,
        events.router,
        engines.router,
        settings_routes.router,
        segments.router,
        speakers.router,
        identities.router,
        reviews.router,
        storage.router,
        transcript_safety.router,
        voices.router,
        voice_lab.router,
        voice_model_evaluations.router,
        render_batches.router,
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
