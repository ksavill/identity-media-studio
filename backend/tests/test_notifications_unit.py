from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from studio.core.config import Settings
from studio.services import notifications


def item(**overrides) -> notifications.DeliveryItem:
    values = {
        "delivery_id": __import__("uuid").uuid4(),
        "notification_id": __import__("uuid").uuid4(),
        "recipient_email": "reviewer@example.test",
        "delivery_mode": "immediate",
        "attempts": 1,
        "title": "Review <opening>",
        "body": "A teammate updated the review.",
        "link_path": "/projects/example/reviews",
        "created_at": datetime(2026, 7, 24, tzinfo=UTC),
    }
    return notifications.DeliveryItem(**(values | overrides))


def test_notification_preferences_are_bounded_and_timezone_aware():
    normalized = notifications.normalize_preferences(
        {
            "in_app_enabled": True,
            "email_enabled": True,
            "event_types": ["review_assignment", "due_reminder", "due_reminder"],
            "email_mode": "daily",
            "timezone": "America/Chicago",
            "digest_hour": 9,
            "mute_own_actions": True,
        }
    )
    assert normalized["event_types"] == ["review_assignment", "due_reminder"]
    scheduled = notifications.next_delivery_at(
        normalized,
        datetime(2026, 7, 24, 15, 0, tzinfo=UTC),
    )
    assert scheduled == datetime(2026, 7, 25, 14, 0, tzinfo=UTC)

    with pytest.raises(notifications.NotificationPreferenceError, match="IANA"):
        notifications.normalize_preferences(
            notifications.default_preferences() | {"timezone": "Mars/Olympus"}
        )
    with pytest.raises(notifications.NotificationPreferenceError, match="unsupported"):
        notifications.normalize_preferences(
            notifications.default_preferences() | {"event_types": ["raw_comment_body"]}
        )


def test_email_renderer_escapes_html_and_uses_privacy_bounded_content():
    settings = Settings(
        email_delivery_mode="smtp",
        smtp_host="smtp.example.test",
        smtp_from_email="studio@example.test",
        notification_public_base_url="https://studio.example.test",
    )
    message = notifications.render_message(settings, [item()])
    rendered = message.as_string()
    assert "reviewer@example.test" in rendered
    text_part = message.get_body(preferencelist=("plain",))
    assert text_part is not None
    assert "studio.example.test/projects/example/reviews" in text_part.get_content()
    html_part = message.get_body(preferencelist=("html",))
    assert html_part is not None
    assert "&lt;opening&gt;" in html_part.get_content()
    assert "private evidence" not in rendered.casefold()
    assert "Change email categories" in rendered


def test_smtp_configuration_rejects_insecure_or_incomplete_production():
    with pytest.raises(ValidationError, match="requires STUDIO_SMTP_HOST"):
        Settings(
            email_delivery_mode="smtp",
            smtp_from_email="studio@example.test",
        )
    with pytest.raises(ValidationError, match="requires TLS"):
        Settings(
            environment="prod",
            secret_key="a-real-production-secret",
            initial_admin_password="a-real-production-password",
            email_delivery_mode="smtp",
            smtp_host="smtp.example.test",
            smtp_from_email="studio@example.test",
            smtp_starttls=False,
            smtp_ssl=False,
        )
