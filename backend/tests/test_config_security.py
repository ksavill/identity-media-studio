import pytest
from pydantic import ValidationError

from studio.core.config import Settings


def test_default_initial_administrator_uses_username(monkeypatch):
    monkeypatch.delenv("STUDIO_INITIAL_ADMIN_EMAIL")

    settings = Settings(
        _env_file=None,
        secret_key="test-signing-secret",
        initial_admin_password="test-admin-password",
    )

    assert settings.initial_admin_email == "admin"


def test_signing_secret_and_initial_admin_password_are_required(monkeypatch):
    monkeypatch.delenv("STUDIO_SECRET_KEY")
    monkeypatch.delenv("STUDIO_INITIAL_ADMIN_PASSWORD")

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    errors = {tuple(error["loc"]) for error in exc_info.value.errors()}
    assert ("secret_key",) in errors
    assert ("initial_admin_password",) in errors


@pytest.mark.parametrize(
    ("secret_key", "initial_admin_password"),
    [
        ("", "long-enough-password"),
        ("long-enough-secret", ""),
        ("short", "long-enough-password"),
        ("long-enough-secret", "short"),
    ],
)
def test_security_credentials_reject_blank_or_trivially_short_values(
    secret_key,
    initial_admin_password,
):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            secret_key=secret_key,
            initial_admin_password=initial_admin_password,
        )
