"""PostgreSQL lifecycle for the authenticated API coverage ledger."""

import uuid

import sqlalchemy as sa

from studio.db.models import AuditEvent
from tests.conftest import requires_db

pytestmark = requires_db


async def test_authenticated_reads_and_denials_use_content_minimal_route_templates(
    api,
    session_factory,
):
    client, _application = api

    listed = await client.get("/api/v1/identities")
    assert listed.status_code == 200, listed.text
    missing_id = uuid.uuid4()
    denied = await client.get(f"/api/v1/assets/{missing_id}/download")
    assert denied.status_code == 404, denied.text

    async with session_factory() as session:
        events = list(
            (
                await session.execute(
                    sa.select(AuditEvent)
                    .where(AuditEvent.action == "sensitive_api_access")
                    .order_by(AuditEvent.created_at, AuditEvent.id)
                )
            ).scalars()
        )

    identity_event = next(
        row
        for row in events
        if row.details["route_template"] == "/api/v1/identities"
    )
    assert identity_event.details == {
        "method": "GET",
        "route_template": "/api/v1/identities",
        "status": 200,
        "classes": ["identity", "read"],
        "content_captured": False,
    }
    asset_event = next(
        row
        for row in events
        if row.details["route_template"] == "/api/v1/assets/{asset_id}/download"
    )
    assert asset_event.details["status"] == 404
    assert asset_event.details["classes"] == ["export", "read"]
    assert str(missing_id) not in str(asset_event.details)
