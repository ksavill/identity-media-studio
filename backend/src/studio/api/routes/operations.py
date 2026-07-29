"""Administrator operational diagnostics."""

from fastapi import APIRouter, Depends, Query, Request

from studio.api import schemas
from studio.api.deps import require_admin
from studio.services import security_events

router = APIRouter(
    prefix="/operations",
    tags=["operations"],
    dependencies=[Depends(require_admin)],
)


@router.get("/database", response_model=schemas.DatabaseMonitoringOut)
async def database_monitoring(request: Request, refresh: bool = False):
    return await request.app.state.database_monitoring_cache.get(
        request.app,
        refresh=refresh,
    )


@router.get("/security", response_model=schemas.SecurityReviewOut)
async def security_review(
    request: Request,
    window_hours: int = Query(default=24, ge=1, le=168),
):
    """Administrator security-event review derived from the audit log."""
    async with request.app.state.session_factory() as session:
        return await security_events.review(session, window_hours=window_hours)
