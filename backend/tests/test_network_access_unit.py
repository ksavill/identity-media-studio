import pytest
from pydantic import SecretStr

from studio.api.network_access import (
    NetworkAccessPolicy,
    NetworkGuardMiddleware,
    derive_client_ip,
    parse_cidrs,
    permits,
)
from studio.core.config import Settings


def _settings(**overrides) -> Settings:
    return Settings(
        _env_file=None,
        secret_key=SecretStr("unit-test-network-secret"),
        initial_admin_password=SecretStr("unit-test-admin-password"),
        **overrides,
    )


def test_derive_client_ip_ignores_forwarded_header_from_untrusted_peer():
    trusted = parse_cidrs(["10.0.0.0/8"])
    # Peer is not a trusted proxy: the forwarded header must be ignored (anti-spoof).
    assert derive_client_ip("203.0.113.9", "1.2.3.4", trusted) == "203.0.113.9"


def test_derive_client_ip_walks_forwarded_chain_through_trusted_proxies():
    trusted = parse_cidrs(["10.0.0.0/8"])
    # Direct peer 10.0.0.2 is trusted; the outermost untrusted hop is the client.
    assert derive_client_ip("10.0.0.2", "203.0.113.7, 10.0.0.9", trusted) == "203.0.113.7"
    # All forwarded hops trusted -> outermost forwarded value wins.
    assert derive_client_ip("10.0.0.2", "10.0.0.5, 10.0.0.9", trusted) == "10.0.0.5"


def test_derive_client_ip_handles_missing_and_malformed_values():
    trusted = parse_cidrs(["10.0.0.0/8"])
    assert derive_client_ip(None, "1.2.3.4", trusted) is None
    assert derive_client_ip("10.0.0.2", None, trusted) == "10.0.0.2"


def test_permits_open_when_no_rules_configured():
    assert permits("203.0.113.1", (), ()) is True
    assert permits(None, (), ()) is True


def test_permits_allowlist_and_denylist_and_loopback():
    allow = parse_cidrs(["192.168.0.0/16"])
    deny = parse_cidrs(["192.168.5.0/24"])
    assert permits("192.168.1.10", allow, deny) is True
    assert permits("192.168.5.10", allow, deny) is False  # denied wins
    assert permits("203.0.113.1", allow, deny) is False  # outside allowlist
    assert permits("127.0.0.1", allow, deny) is True  # loopback always allowed
    # Restrictions configured but client unknown/unparseable fails closed.
    assert permits(None, allow, deny) is False
    assert permits("not-an-ip", allow, deny) is False


def test_policy_active_and_restricted_flags():
    inert = NetworkAccessPolicy.from_settings(_settings())
    assert inert.active is False
    assert inert.restricted is False

    proxied = NetworkAccessPolicy.from_settings(
        _settings(network_trusted_proxy_cidrs=["10.0.0.0/8"])
    )
    assert proxied.active is True
    assert proxied.restricted is False  # normalization only, no allow/deny

    guarded = NetworkAccessPolicy.from_settings(
        _settings(network_allow_cidrs=["192.168.0.0/16"])
    )
    assert guarded.active is True
    assert guarded.restricted is True


def test_private_deployment_requires_allowlist():
    with pytest.raises(ValueError, match="PRIVATE_DEPLOYMENT"):
        _settings(private_deployment=True)
    # With an allowlist it validates.
    settings = _settings(private_deployment=True, network_allow_cidrs=["10.0.0.0/8"])
    assert settings.private_deployment is True


def test_invalid_cidr_is_rejected_at_settings_construction():
    with pytest.raises(ValueError, match="not a valid CIDR"):
        _settings(network_allow_cidrs=["not-a-cidr"])


async def _run_guard(policy, scope):
    seen: dict[str, object] = {}
    sent: list[dict] = []

    async def downstream(inner_scope, receive, send):
        seen["scope"] = inner_scope
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await NetworkGuardMiddleware(downstream, policy)(scope, receive, send)
    return seen, sent


async def test_guard_blocks_disallowed_client():
    policy = NetworkAccessPolicy.from_settings(
        _settings(network_allow_cidrs=["192.168.0.0/16"])
    )
    scope = {
        "type": "http",
        "client": ("203.0.113.9", 5000),
        "headers": [],
        "path": "/api/v1/health",
    }
    seen, sent = await _run_guard(policy, scope)
    assert "scope" not in seen  # request never reached downstream
    assert sent[0]["status"] == 403


async def test_guard_normalizes_trusted_proxy_client_and_scheme():
    policy = NetworkAccessPolicy.from_settings(
        _settings(
            network_allow_cidrs=["203.0.113.0/24"],
            network_trusted_proxy_cidrs=["10.0.0.0/8"],
        )
    )
    scope = {
        "type": "http",
        "scheme": "http",
        "client": ("10.0.0.2", 5000),
        "headers": [
            (b"x-forwarded-for", b"203.0.113.7, 10.0.0.9"),
            (b"x-forwarded-proto", b"https"),
        ],
        "path": "/api/v1/health",
    }
    seen, sent = await _run_guard(policy, scope)
    inner = seen["scope"]
    assert inner["client"][0] == "203.0.113.7"  # real client, allowlisted
    assert inner["scheme"] == "https"  # forwarded proto honored for HSTS
    assert sent[0]["status"] == 200
