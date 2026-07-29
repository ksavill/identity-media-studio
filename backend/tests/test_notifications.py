from datetime import UTC, datetime, timedelta

import httpx
import sqlalchemy as sa

from studio.db.models import (
    Notification,
    NotificationChannelDelivery,
    NotificationChannelEndpoint,
    NotificationEmailDelivery,
)
from studio.services import notification_channels, notifications
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db

SLACK_URL = "https://hooks.slack.com/services/T00000000/B00000000/secret-token"
TEAMS_URL = (
    "https://prod-01.westus.logic.azure.com/workflows/abc123/"
    "triggers/manual/paths/invoke?api-version=2016-10-01&sp=%2Ftriggers%2Fmanual"
    "%2Frun&sv=1.0&sig=secret-signature"
)


async def test_private_notification_preferences_outbox_digest_and_read_state(
    session_factory,
    settings,
    monkeypatch,
):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            admin_login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert admin_login.status_code == 200, admin_login.text
            reviewer = await client.post(
                "/api/v1/auth/users",
                json={
                    "email": "notify-reviewer@example.test",
                    "password": "notification-reviewer-password",
                    "role": "member",
                    "must_change_password": False,
                },
            )
            assert reviewer.status_code == 201, reviewer.text
            await client.post("/api/v1/auth/logout")
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "notify-reviewer@example.test",
                    "password": "notification-reviewer-password",
                },
            )
            assert login.status_code == 200, login.text
            slack = await client.put(
                "/api/v1/notifications/channels/slack",
                json={"webhook_url": SLACK_URL, "is_active": True},
            )
            assert slack.status_code == 200, slack.text
            assert slack.json()["host"] == "hooks.slack.com"
            assert "secret-token" not in slack.text
            teams = await client.put(
                "/api/v1/notifications/channels/teams",
                json={"webhook_url": TEAMS_URL, "is_active": True},
            )
            assert teams.status_code == 200, teams.text
            assert teams.json()["host"].endswith(".logic.azure.com")
            assert "secret-signature" not in teams.text
            channels = await client.get("/api/v1/notifications/channels")
            assert channels.status_code == 200, channels.text
            assert {item["platform"] for item in channels.json()} == {
                "slack",
                "teams",
            }
            assert all(item["configured"] for item in channels.json())
            preferences = await client.put(
                "/api/v1/notifications/preferences",
                json={
                    "in_app_enabled": True,
                    "email_enabled": True,
                    "slack_enabled": True,
                    "teams_enabled": True,
                    "event_types": list(notifications.EVENT_TYPES),
                    "email_mode": "immediate",
                    "timezone": "America/Chicago",
                    "digest_hour": 9,
                    "mute_own_actions": True,
                },
            )
            assert preferences.status_code == 200, preferences.text
            assert preferences.json()["email_transport_configured"] is False

            await client.post("/api/v1/auth/logout")
            await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            project = await client.post(
                "/api/v1/projects",
                json={"name": "notification-project"},
            )
            project_id = project.json()["id"]
            due_at = datetime.now(UTC) + timedelta(hours=12)
            created = await client.post(
                "/api/v1/reviews",
                json={
                    "project_id": project_id,
                    "title": "Approve episode opening",
                    "state": "needs_review",
                    "assigned_to": "notify-reviewer@example.test",
                    "due_at": due_at.isoformat(),
                },
            )
            assert created.status_code == 201, created.text
            comment = await client.post(
                f"/api/v1/reviews/{created.json()['id']}/comments",
                json={
                    "body": "TOP SECRET COMMENT CONTENT",
                    "mentions": ["notify-reviewer@example.test"],
                },
            )
            assert comment.status_code == 201, comment.text

            await client.post("/api/v1/auth/logout")
            await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "notify-reviewer@example.test",
                    "password": "notification-reviewer-password",
                },
            )
            inbox = await client.get("/api/v1/notifications")
            assert inbox.status_code == 200, inbox.text
            assert inbox.json()["unread_count"] == 2
            assert {
                item["event_type"] for item in inbox.json()["items"]
            } == {"review_assignment", "review_mention"}
            assert "TOP SECRET COMMENT CONTENT" not in inbox.text
            first_id = inbox.json()["items"][0]["id"]
            marked = await client.post(f"/api/v1/notifications/{first_id}/read")
            assert marked.status_code == 200, marked.text
            assert marked.json()["read_at"] is not None

            sent_messages = []

            def fake_send(_settings, message):
                sent_messages.append(message)

            monkeypatch.setattr(notifications, "_send_smtp", fake_send)
            smtp_settings = settings.model_copy(
                update={
                    "email_delivery_mode": "smtp",
                    "smtp_host": "smtp.example.test",
                    "smtp_from_email": "studio@example.test",
                    "notification_public_base_url": "https://studio.example.test",
                }
            )
            dispatcher = notifications.NotificationDispatcher(
                session_factory,
                smtp_settings,
            )
            for _ in range(10):
                if not await dispatcher.deliver_once():
                    break
            assert len(sent_messages) == 3
            rendered = "\n".join(message.as_string() for message in sent_messages)
            assert "TOP SECRET COMMENT CONTENT" not in rendered
            assert "studio.example.test" in rendered

            posted_payloads = []

            async def receive_channel(request: httpx.Request) -> httpx.Response:
                posted_payloads.append((request.url.host, request.content.decode()))
                return httpx.Response(200, text="ok", request=request)

            channel_dispatcher = (
                notification_channels.NotificationChannelDispatcher(
                    session_factory,
                    smtp_settings,
                )
            )
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(receive_channel)
            ) as channel_client:
                for _ in range(20):
                    if not await channel_dispatcher.deliver_once(
                        client=channel_client
                    ):
                        break
            assert len(posted_payloads) == 6
            assert {
                host for host, _ in posted_payloads
            } == {"hooks.slack.com", "prod-01.westus.logic.azure.com"}
            posted = "\n".join(payload for _, payload in posted_payloads)
            assert "TOP SECRET COMMENT CONTENT" not in posted
            assert "studio.example.test" in posted
            assert '"type":"message"' in posted
            assert '"blocks"' in posted

            status = await client.get("/api/v1/notifications/status")
            assert status.status_code == 200
            assert status.json()["pending_email_count"] == 0
            assert status.json()["failed_email_count"] == 0
            assert status.json()["pending_channel_count"] == 0
            assert status.json()["failed_channel_count"] == 0

            removed = await client.delete(
                "/api/v1/notifications/channels/slack"
            )
            assert removed.status_code == 204, removed.text
            channels = await client.get("/api/v1/notifications/channels")
            slack_status = next(
                item for item in channels.json() if item["platform"] == "slack"
            )
            assert slack_status["configured"] is False

    async with session_factory() as session:
        rows = list((await session.execute(sa.select(Notification))).scalars())
        deliveries = list(
            (await session.execute(sa.select(NotificationEmailDelivery))).scalars()
        )
        channel_deliveries = list(
            (
                await session.execute(sa.select(NotificationChannelDelivery))
            ).scalars()
        )
        endpoints = list(
            (
                await session.execute(sa.select(NotificationChannelEndpoint))
            ).scalars()
        )
        assert {row.event_type for row in rows} == {
            "review_assignment",
            "review_mention",
            "due_reminder",
        }
        assert all(delivery.status == "sent" for delivery in deliveries)
        assert len(channel_deliveries) == 6
        assert all(delivery.status == "delivered" for delivery in channel_deliveries)
        assert len(endpoints) == 1
        assert endpoints[0].platform == "teams"
        assert "secret-signature" not in endpoints[0].encrypted_url
