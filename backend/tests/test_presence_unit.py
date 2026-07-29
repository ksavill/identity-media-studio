import pytest

from studio.services import presence


@pytest.mark.parametrize(
    ("surface", "state"),
    (
        ("editor", "viewing"),
        ("editor", "editing"),
        ("review", "viewing"),
        ("review", "reviewing"),
    ),
)
def test_presence_surface_state_contract(surface, state):
    assert presence.validate_surface_state(surface, state) == (surface, state)


@pytest.mark.parametrize(
    ("surface", "state", "message"),
    (
        ("project", "viewing", "surface"),
        ("editor", "reviewing", "editor presence state"),
        ("review", "editing", "review presence state"),
    ),
)
def test_presence_rejects_unsupported_or_misleading_states(
    surface,
    state,
    message,
):
    with pytest.raises(presence.PresenceError, match=message):
        presence.validate_surface_state(surface, state)


def test_presence_is_short_lived_and_session_bounded():
    assert 30 <= presence.LEASE_SECONDS <= 120
    assert 1 <= presence.MAX_ACTIVE_LEASES_PER_SESSION <= 50
