import json
from datetime import UTC, datetime, timedelta

import httpx
import sqlalchemy as sa

from studio import events
from studio.db.models import WebhookDelivery
from studio.services import webhooks
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


async def test_signed_webhook_delivery_retry_replay_and_rotation(
    session_factory,
    settings,
):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as admin:
            login = await admin.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            invalid = await admin.post(
                "/api/v1/developer/webhooks",
                json={
                    "name": "invalid",
                    "url": "file:///etc/passwd",
                    "event_types": ["job"],
                },
            )
            assert invalid.status_code == 422, invalid.text
            created = await admin.post(
                "/api/v1/developer/webhooks",
                json={
                    "name": "automation receiver",
                    "url": "https://hooks.example.test/studio",
                    "event_types": ["job"],
                },
            )
            assert created.status_code == 201, created.text
            endpoint = created.json()
            secret = endpoint["secret"]
            assert secret.startswith("whsec_")
            assert secret not in (await admin.get("/api/v1/developer/webhooks")).text

            async with session_factory() as session:
                event_id = await events.emit(
                    session,
                    "job",
                    job_id="00000000-0000-0000-0000-000000000001",
                    status="queued",
                )
                await session.commit()
            assert event_id is None

            captured: list[httpx.Request] = []

            async def failing_receiver(request: httpx.Request) -> httpx.Response:
                captured.append(request)
                return httpx.Response(503, text="try later")

            dispatcher = webhooks.WebhookDispatcher(session_factory, settings)
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(failing_receiver)
            ) as receiver:
                assert await dispatcher.deliver_once(client=receiver) is True

            assert len(captured) == 1
            request = captured[0]
            payload = json.loads(request.content)
            assert payload["type"] == "job"
            assert payload["data"]["status"] == "queued"
            timestamp = int(request.headers["X-Studio-Webhook-Timestamp"])
            assert request.headers["X-Studio-Webhook-Id"] == payload["id"]
            assert request.headers["X-Studio-Webhook-Signature"] == webhooks.signature(
                secret,
                timestamp,
                request.content,
            )

            async with session_factory() as session:
                failed = await session.scalar(sa.select(WebhookDelivery))
                assert failed is not None
                assert failed.status == "failed"
                assert failed.attempts == 1
                assert failed.response_status == 503
                failed.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
                await session.commit()

            async def successful_receiver(request: httpx.Request) -> httpx.Response:
                captured.append(request)
                return httpx.Response(204)

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(successful_receiver)
            ) as receiver:
                assert await dispatcher.deliver_once(client=receiver) is True
                assert await dispatcher.deliver_once(client=receiver) is False

            deliveries = await admin.get(
                "/api/v1/developer/webhook-deliveries",
                params={"endpoint_id": endpoint["id"]},
            )
            assert deliveries.status_code == 200, deliveries.text
            delivery = deliveries.json()[0]
            assert delivery["status"] == "delivered"
            assert delivery["attempts"] == 2
            assert delivery["response_status"] == 204

            replayed = await admin.post(
                f"/api/v1/developer/webhook-deliveries/{delivery['id']}/replay"
            )
            assert replayed.status_code == 201, replayed.text
            assert replayed.json()["status"] == "pending"
            assert replayed.json()["replay_of_id"] == delivery["id"]
            assert replayed.json()["event_id"] == delivery["event_id"]

            rotated = await admin.post(f"/api/v1/developer/webhooks/{endpoint['id']}/rotate-secret")
            assert rotated.status_code == 200, rotated.text
            assert rotated.json()["secret"] != secret
            assert rotated.json()["secret_version"] == 2

            disabled = await admin.patch(
                f"/api/v1/developer/webhooks/{endpoint['id']}",
                json={"is_active": False},
            )
            assert disabled.status_code == 200, disabled.text
            async with session_factory() as session:
                await events.emit(
                    session,
                    "job",
                    job_id="00000000-0000-0000-0000-000000000002",
                    status="queued",
                )
                await session.commit()
                delivery_count = await session.scalar(
                    sa.select(sa.func.count()).select_from(WebhookDelivery)
                )
            assert delivery_count == 2


def test_webhook_url_validation():
    assert (
        webhooks.validate_endpoint_url("https://hooks.example.com/events")
        == "https://hooks.example.com/events"
    )
    for value in (
        "http://hooks.example.com/events",
        "https://user:password@hooks.example.com/events",
        "https://127.0.0.1/events",
        "ftp://hooks.example.com/events",
    ):
        try:
            webhooks.validate_endpoint_url(value)
        except ValueError:
            pass
        else:
            raise AssertionError(f"unsafe URL was accepted: {value}")
