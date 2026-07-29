from datetime import UTC, datetime, timedelta

from pydantic import SecretStr

from studio.core.config import Settings
from studio.db.models import AssetKind
from studio.services import lifecycle


def _settings(**overrides) -> Settings:
    return Settings(
        _env_file=None,
        secret_key=SecretStr("unit-test-lifecycle"),
        initial_admin_password=SecretStr("unit-test-admin-password"),
        **overrides,
    )


def test_tier_classification():
    assert lifecycle.tier_for_kind(AssetKind.SOURCE) == lifecycle.ORIGINAL
    assert lifecycle.tier_for_kind(AssetKind.MASTER_WAV) == lifecycle.ORIGINAL
    assert lifecycle.tier_for_kind(AssetKind.PROXY_WAV) == lifecycle.PROXY
    assert lifecycle.tier_for_kind(AssetKind.THUMBNAIL) == lifecycle.PROXY
    assert lifecycle.tier_for_kind(AssetKind.PHOTO_ANALYSIS) == lifecycle.CACHE
    # Non-regenerable outputs are retained and never lifecycle-reclaimed.
    assert lifecycle.tier_for_kind(AssetKind.VOICE_LAB_OUTPUT) == lifecycle.RETAINED


def test_policy_from_settings_and_enabled():
    disabled = lifecycle.LifecyclePolicy.from_settings(_settings())
    assert disabled.enabled is False
    enabled = lifecycle.LifecyclePolicy.from_settings(
        _settings(lifecycle_proxy_retention_days=30)
    )
    assert enabled.enabled is True
    assert enabled.retention_days(lifecycle.PROXY) == 30
    assert enabled.retention_days(lifecycle.ORIGINAL) == 0


def _asset(kind, days_old, uri="u", now=None, legal_hold=False):
    now = now or datetime(2026, 7, 26, tzinfo=UTC)
    return lifecycle.LifecycleAsset(
        uri=uri, kind=kind, created_at=now - timedelta(days=days_old), legal_hold=legal_hold
    )


def test_candidates_respect_tier_retention_and_age():
    now = datetime(2026, 7, 26, tzinfo=UTC)
    policy = lifecycle.LifecyclePolicy(proxy_retention_days=30, cache_retention_days=7)
    assets = [
        _asset(AssetKind.PROXY_WAV, 40, uri="proxy-old", now=now),  # past 30d -> candidate
        _asset(AssetKind.PROXY_WAV, 10, uri="proxy-new", now=now),  # within retention
        _asset(AssetKind.PHOTO_ANALYSIS, 8, uri="cache-old", now=now),  # past 7d -> candidate
        _asset(AssetKind.SOURCE, 999, uri="orig", now=now),  # original never reclaimed
        _asset(AssetKind.VOICE_LAB_OUTPUT, 999, uri="output", now=now),  # retained
    ]
    candidates = lifecycle.lifecycle_candidates(
        assets, policy, referenced_uris=set(), now=now
    )
    assert {c.uri for c in candidates} == {"proxy-old", "cache-old"}


def test_candidates_never_reclaim_shared_or_held_bytes():
    now = datetime(2026, 7, 26, tzinfo=UTC)
    policy = lifecycle.LifecyclePolicy(proxy_retention_days=30, cache_retention_days=30)
    assets = [
        _asset(AssetKind.PROXY_WAV, 40, uri="shared", now=now),
        _asset(AssetKind.THUMBNAIL, 40, uri="held", now=now, legal_hold=True),
    ]
    # "shared" bytes are also referenced by a kept original -> excluded.
    candidates = lifecycle.lifecycle_candidates(
        assets, policy, referenced_uris={"shared"}, now=now
    )
    assert candidates == []


def test_disabled_policy_yields_no_candidates():
    now = datetime(2026, 7, 26, tzinfo=UTC)
    policy = lifecycle.LifecyclePolicy(proxy_retention_days=0, cache_retention_days=0)
    assets = [_asset(AssetKind.PROXY_WAV, 999, now=now)]
    assert lifecycle.lifecycle_candidates(assets, policy, referenced_uris=set(), now=now) == []
