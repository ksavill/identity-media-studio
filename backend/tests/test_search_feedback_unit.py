import uuid
from datetime import UTC, datetime, timedelta

import pytest

from studio.services import search_feedback


def test_feedback_tokens_are_actor_bound_tamper_evident_and_expiring():
    now = datetime(2026, 7, 24, 12, tzinfo=UTC)
    user_id = uuid.uuid4()
    token = search_feedback.sign_token(
        "test-secret",
        query_event_id=uuid.uuid4(),
        user_id=user_id,
        result_kind="transcript",
        result_entity_id=str(uuid.uuid4()),
        rank=7,
        now=now,
    )
    parsed = search_feedback.verify_token(
        "test-secret",
        token,
        user_id=user_id,
        now=now + timedelta(days=1),
    )
    assert parsed.user_id == user_id
    assert parsed.result_kind == "transcript"
    assert parsed.rank == 7

    with pytest.raises(search_feedback.FeedbackTokenError, match="another user"):
        search_feedback.verify_token(
            "test-secret",
            token,
            user_id=uuid.uuid4(),
            now=now,
        )
    with pytest.raises(search_feedback.FeedbackTokenError, match="signature"):
        search_feedback.verify_token(
            "test-secret",
            f"{token[:-1]}{'A' if token[-1] != 'A' else 'B'}",
            user_id=user_id,
            now=now,
        )
    with pytest.raises(search_feedback.FeedbackTokenError, match="expired"):
        search_feedback.verify_token(
            "test-secret",
            token,
            user_id=user_id,
            now=now + search_feedback.TOKEN_TTL + timedelta(seconds=1),
        )


def test_retained_query_digest_is_keyed_and_not_the_public_query_hash():
    public_hash = "a" * 64
    first = search_feedback.query_digest("first-deployment", public_hash)
    second = search_feedback.query_digest("second-deployment", public_hash)
    assert len(first) == 64
    assert first != public_hash
    assert first != second
    assert first == search_feedback.query_digest("first-deployment", public_hash)

    with pytest.raises(ValueError, match="hexadecimal"):
        search_feedback.query_digest("secret", "z" * 64)
