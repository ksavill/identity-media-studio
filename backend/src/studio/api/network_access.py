"""Network-level access controls and trusted reverse-proxy normalization.

Two deployment-hardening concerns share one ASGI guard:

- **Trusted proxy normalization.** When the direct peer is a configured reverse
  proxy, derive the real client address from ``X-Forwarded-For`` (walking outward
  and only past addresses that are themselves trusted proxies, so a client cannot
  spoof the header) and honor ``X-Forwarded-Proto`` so HSTS and rate-limit network
  scoping see the true client and scheme.
- **IP allow/deny and private-only deployments.** An optional CIDR allowlist and
  denylist decide whether a client may reach the API at all. Loopback is always
  permitted so an in-container health probe keeps working, and the guard fails
  closed when restrictions are configured but the client cannot be determined.

The guard is inert unless an allowlist, denylist, or trusted proxy is configured,
so existing deployments are unaffected.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from fastapi.responses import JSONResponse

from studio.core.config import Settings
from studio.core.logging import get_logger

log = get_logger("studio.api.network")

_Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_cidrs(values: list[str]) -> tuple[_Network, ...]:
    """Parse CIDR strings, tolerating bare host addresses (``strict=False``)."""
    networks: list[_Network] = []
    for value in values:
        text = value.strip()
        if not text:
            continue
        networks.append(ipaddress.ip_network(text, strict=False))
    return tuple(networks)


def _in_any(address: ipaddress._BaseAddress, networks: tuple[_Network, ...]) -> bool:
    # ``address in network`` is False across IPv4/IPv6 versions rather than raising.
    return any(address in network for network in networks)


def derive_client_ip(
    peer: str | None,
    forwarded_for: str | None,
    trusted_proxies: tuple[_Network, ...],
) -> str | None:
    """Real client address, trusting ``X-Forwarded-For`` only via trusted proxies.

    If the direct peer is not a trusted proxy the forwarded header is ignored,
    preventing a client from spoofing its apparent address.
    """
    if peer is None:
        return None
    try:
        peer_address = ipaddress.ip_address(peer.strip())
    except ValueError:
        return peer.strip() or None
    if not forwarded_for or not _in_any(peer_address, trusted_proxies):
        return peer_address.compressed
    hops = [hop.strip() for hop in forwarded_for.split(",") if hop.strip()]
    candidate = peer_address.compressed
    while hops:
        try:
            current = ipaddress.ip_address(candidate)
        except ValueError:
            break
        if not _in_any(current, trusted_proxies):
            break
        candidate = hops.pop()
    return candidate


def permits(
    client_ip: str | None,
    allow: tuple[_Network, ...],
    deny: tuple[_Network, ...],
) -> bool:
    """Allow/deny decision. Loopback is always permitted; unknown fails closed."""
    if not allow and not deny:
        return True
    if client_ip is None:
        return False
    try:
        address = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    if address.is_loopback:
        return True
    if _in_any(address, deny):
        return False
    if allow:
        return _in_any(address, allow)
    return True


@dataclass(frozen=True)
class NetworkAccessPolicy:
    allow: tuple[_Network, ...]
    deny: tuple[_Network, ...]
    trusted_proxies: tuple[_Network, ...]

    @classmethod
    def from_settings(cls, settings: Settings) -> NetworkAccessPolicy:
        return cls(
            allow=parse_cidrs(settings.network_allow_cidrs),
            deny=parse_cidrs(settings.network_deny_cidrs),
            trusted_proxies=parse_cidrs(settings.network_trusted_proxy_cidrs),
        )

    @property
    def restricted(self) -> bool:
        return bool(self.allow or self.deny)

    @property
    def active(self) -> bool:
        return bool(self.allow or self.deny or self.trusted_proxies)

    def client_ip(self, peer: str | None, forwarded_for: str | None) -> str | None:
        return derive_client_ip(peer, forwarded_for, self.trusted_proxies)

    def permits(self, client_ip: str | None) -> bool:
        return permits(client_ip, self.allow, self.deny)

    def peer_is_trusted(self, peer: str | None) -> bool:
        if peer is None or not self.trusted_proxies:
            return False
        try:
            address = ipaddress.ip_address(peer.strip())
        except ValueError:
            return False
        return _in_any(address, self.trusted_proxies)


def _header(scope: dict[str, Any], name: bytes) -> str | None:
    for key, value in scope.get("headers", ()):
        if key == name:
            return value.decode("latin-1")
    return None


class NetworkGuardMiddleware:
    """Normalize trusted-proxy client/scheme, then enforce IP allow/deny."""

    def __init__(
        self,
        app: Callable[..., Awaitable[None]],
        policy: NetworkAccessPolicy,
    ) -> None:
        self.app = app
        self.policy = policy

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[..., Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if scope["type"] not in ("http", "websocket") or not self.policy.active:
            await self.app(scope, receive, send)
            return

        client = scope.get("client")
        peer = client[0] if client else None
        peer_is_trusted = self.policy.peer_is_trusted(peer)
        forwarded_for = _header(scope, b"x-forwarded-for") if peer_is_trusted else None
        client_ip = self.policy.client_ip(peer, forwarded_for)

        if peer_is_trusted:
            scope = dict(scope)
            if client_ip is not None:
                scope["client"] = (client_ip, 0)
            forwarded_proto = _header(scope, b"x-forwarded-proto")
            if forwarded_proto:
                first = forwarded_proto.split(",")[0].strip().lower()
                if first in ("http", "https"):
                    scope["scheme"] = first

        if self.policy.restricted and not self.policy.permits(client_ip):
            log.warning("network_access_denied", path=scope.get("path"))
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            response = JSONResponse(
                {
                    "detail": {
                        "code": "network_access_denied",
                        "message": "Access from your network is not permitted.",
                    }
                },
                status_code=403,
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
