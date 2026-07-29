from datetime import UTC, datetime
from uuid import uuid4

import pytest

from studio.core.config import Settings
from studio.services import notification_channels

SLACK_URL = "https://hooks.slack.com/services/T00000000/B00000000/secret-token"
TEAMS_URL = (
    "https://prod-01.westus.logic.azure.com/workflows/abc123/"
    "triggers/manual/paths/invoke?api-version=2016-10-01&sp=%2Ftriggers%2Fmanual"
    "%2Frun&sv=1.0&sig=secret-signature"
)


def channel_item(
    platform: str = "slack",
) -> notification_channels.ChannelDeliveryItem:
    return notification_channels.ChannelDeliveryItem(
        delivery_id=uuid4(),
        notification_id=uuid4(),
        endpoint_id=uuid4(),
        user_id=uuid4(),
        platform=platform,
        attempts=1,
        encrypted_url="unused",
        title="Review assigned: Episode opening",
        body="A teammate assigned you a production review.",
        link_path="/projects/example/reviews",
        event_type="review_assignment",
    )


def test_channel_urls_are_platform_bounded():
    assert (
        notification_channels.validate_destination_url("slack", SLACK_URL)
        == SLACK_URL
    )
    assert (
        notification_channels.validate_destination_url("teams", TEAMS_URL)
        == TEAMS_URL
    )
    with pytest.raises(
        notification_channels.ChannelConfigurationError,
        match=r"hooks\.slack\.com",
    ):
        notification_channels.validate_destination_url(
            "slack",
            "https://example.test/services/T/B/secret",
        )
    with pytest.raises(
        notification_channels.ChannelConfigurationError,
        match="signed Workflows",
    ):
        notification_channels.validate_destination_url(
            "teams",
            "https://prod-01.westus.logic.azure.com/workflows/a/"
            "triggers/manual/paths/invoke",
        )
    with pytest.raises(notification_channels.ChannelConfigurationError):
        notification_channels.validate_destination_url(
            "teams",
            "http://127.0.0.1/workflows/a/triggers/manual/paths/invoke?sig=secret",
        )


def test_channel_destination_encryption_is_bound_to_user_platform_and_key():
    settings = Settings(secret_key="notification-channel-test-secret")
    user_id = uuid4()
    encrypted = notification_channels.encrypt_destination(
        settings,
        user_id=user_id,
        platform="slack",
        url=SLACK_URL,
    )
    assert SLACK_URL not in encrypted
    assert "secret-token" not in encrypted
    assert (
        notification_channels.decrypt_destination(
            settings,
            user_id=user_id,
            platform="slack",
            encrypted_url=encrypted,
        )
        == SLACK_URL
    )
    for wrong_user, wrong_platform, wrong_settings in (
        (uuid4(), "slack", settings),
        (user_id, "teams", settings),
        (user_id, "slack", Settings(secret_key="a-different-secret")),
    ):
        with pytest.raises(
            notification_channels.ChannelConfigurationError,
            match="could not be decrypted",
        ):
            notification_channels.decrypt_destination(
                wrong_settings,
                user_id=wrong_user,
                platform=wrong_platform,
                encrypted_url=encrypted,
            )


def test_channel_payloads_use_plain_bounded_content_and_internal_links():
    settings = Settings(
        notification_public_base_url="https://studio.example.test",
    )
    slack = notification_channels.build_payload(
        "slack",
        settings,
        channel_item("slack"),
    )
    assert slack["blocks"][0]["text"]["type"] == "plain_text"
    assert (
        slack["blocks"][2]["elements"][0]["url"]
        == "https://studio.example.test/projects/example/reviews"
    )
    teams = notification_channels.build_payload(
        "teams",
        settings,
        channel_item("teams"),
    )
    card = teams["attachments"][0]["content"]
    assert teams["type"] == "message"
    assert card["type"] == "AdaptiveCard"
    assert card["version"] == "1.2"
    assert card["actions"][0]["type"] == "Action.OpenUrl"
    assert card["actions"][0]["url"].startswith("https://studio.example.test/")
    assert datetime.now(UTC).tzinfo is UTC
