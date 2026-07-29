from datetime import UTC, datetime

import pytest
from pydantic import SecretStr

from studio.core.config import Settings
from studio.db.models import Project
from studio.services.processing_quotas import (
    ProcessingQuotaExceeded,
    quota_limits,
    quota_overrides,
)
from studio.services.rate_limits import (
    fixed_window,
    network_scope_value,
    opaque_scope_hash,
)


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        secret_key=SecretStr("unit-test-rate-limit-secret"),
        initial_admin_password=SecretStr("unit-test-admin-password"),
    )


def test_fixed_window_and_retry_boundary_are_deterministic():
    instant = datetime(2026, 7, 24, 12, 34, 56, tzinfo=UTC)
    start, reset = fixed_window(instant.timestamp(), 60)
    assert datetime.fromtimestamp(start, UTC) == datetime(
        2026,
        7,
        24,
        12,
        34,
        tzinfo=UTC,
    )
    assert reset - start == 60
    with pytest.raises(ValueError):
        fixed_window(instant.timestamp(), 0)


def test_rate_limit_scopes_are_stable_private_and_namespaced():
    settings = _settings()
    account = opaque_scope_hash(settings, "login-account", "Person@Example.com")
    same_account = opaque_scope_hash(settings, "login-account", " person@example.com ")
    network = opaque_scope_hash(settings, "login-network", "person@example.com")
    assert account == same_account
    assert account != network
    assert len(account) == 64
    assert "person" not in account
    assert network_scope_value("2001:0db8::1") == "2001:db8::1"
    assert network_scope_value(None) == "unknown"


def test_project_processing_quota_overrides_are_bounded_and_fail_safe():
    settings = _settings()
    project = Project(
        name="quota",
        settings={
            "processing_quota": {
                "max_active_submissions": 3,
                "max_daily_submissions": 20,
            }
        },
    )
    assert quota_limits(project, settings) == (3, 20)
    project.settings = {
        "processing_quota": {
            "max_active_submissions": True,
            "max_daily_submissions": -1,
        }
    }
    assert quota_limits(project, settings) == (
        settings.processing_max_active_submissions,
        settings.processing_max_daily_submissions,
    )
    assert quota_overrides(project) == (None, None)


def test_processing_quota_exception_preserves_machine_readable_evidence():
    error = ProcessingQuotaExceeded(
        dimension="daily submissions",
        limit=10,
        current=10,
        retry_after_seconds=0,
        project_id=None,
    )
    assert error.dimension == "daily submissions"
    assert error.retry_after_seconds == 1
