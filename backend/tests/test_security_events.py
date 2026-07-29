from datetime import UTC, datetime, timedelta

import httpx

from studio.db.models import AuditEvent
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


async def test_security_review_classifies_alerts_and_exposes_metrics(session_factory):
    now = datetime.now(UTC)
    application = make_test_app()
    async with application.router.lifespan_context(application):
        async with session_factory() as session:
            session.add_all(
                [
                    AuditEvent(
                        actor="admin@studio.test",
                        action="face_replacement_emergency_disabled",
                        entity_type="workspace",
                        entity_id="workspace",
                        created_at=now - timedelta(minutes=5),
                    ),
                    AuditEvent(
                        actor="operator@studio.test",
                        action="api_token_created",
                        entity_type="api_token",
                        entity_id="tok-1",
                        created_at=now - timedelta(minutes=10),
                    ),
                    # A benign, non-security action must be ignored by the classifier.
                    AuditEvent(
                        actor="operator@studio.test",
                        action="identity_created",
                        entity_type="identity",
                        entity_id="id-1",
                        created_at=now - timedelta(minutes=10),
                    ),
                ]
            )
            # A spike of policy denials to trip the denial alert.
            for index in range(26):
                session.add(
                    AuditEvent(
                        actor="client@studio.test",
                        action="processing_quota_denied",
                        entity_type="workspace",
                        entity_id="workspace",
                        created_at=now - timedelta(minutes=1, seconds=index),
                    )
                )
            await session.commit()

        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/api/v1/operations/security")).status_code == 401
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text
            response = await client.get("/api/v1/operations/security")
            assert response.status_code == 200, response.text
            body = response.json()
            metrics = await client.get("/api/v1/metrics")

    # Policy denials and administrative events are isolated from login-generated rows.
    assert body["totals_by_category"]["policy_denial"] == 26
    assert body["totals_by_category"]["administration"] == 1
    assert body["totals_by_category"]["credential"] >= 1
    assert "identity" not in body["totals_by_category"]
    alert_codes = {alert["code"] for alert in body["alerts"]}
    assert {"security_critical_events", "security_policy_denial_spike"} <= alert_codes
    # Recent events are redacted to bounded fields only.
    assert all(set(event) == {
        "action",
        "category",
        "severity",
        "actor",
        "entity_type",
        "entity_id",
        "created_at",
    } for event in body["recent"])

    assert metrics.status_code == 200, metrics.text
    assert 'studio_security_events_last_24h{bucket="policy_denial",dimension="category"} 26' in metrics.text
    assert 'studio_security_alerts{code="security_critical_events",severity="critical"} 1' in metrics.text


async def test_security_review_quiet_when_no_security_events(session_factory):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text
            body = (await client.get("/api/v1/operations/security")).json()
    # No seeded security events -> no spike or critical alerts (login audit rows, if any,
    # do not trip alert thresholds).
    assert body["alerts"] == []
    assert "policy_denial" not in body["totals_by_category"]
