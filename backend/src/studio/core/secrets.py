"""Pluggable secret resolution for vault/KMS-backed and file-mounted secrets.

A configured secret value (from the environment or a database Setting) may be a literal
or a reference resolved at read time:

- ``env://NAME``            -> the value of environment variable ``NAME``
- ``file:///abs/path``      -> the contents of a mounted secret file (Docker/Kubernetes
                              secret mounts, or a file written by a Vault/KMS sidecar)
- ``<literal>``             -> returned unchanged (backward compatible)

External systems (HashiCorp Vault, AWS Secrets Manager, cloud KMS) integrate by
registering a :class:`SecretProvider` for their scheme; see docs/SECRETS_AND_KMS.md. Only
recognized schemes are resolved. An unrecognized ``scheme://`` prefix is treated as a
literal so an ordinary secret that happens to contain ``://`` is never mangled, while a
reference to a *registered* provider that fails to resolve returns ``None`` (fail closed)
rather than leaking the reference string as if it were the secret.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from studio.core.logging import get_logger

log = get_logger("studio.secrets")

SecretProvider = Callable[[str], str | None]

# Cap defensive file reads; secret material is small.
_MAX_SECRET_FILE_BYTES = 1 * 1024 * 1024


def _env_provider(reference: str) -> str | None:
    value = os.environ.get(reference.strip())
    return value or None


def _file_provider(reference: str) -> str | None:
    path = Path(reference)
    if not path.is_absolute() or not path.is_file():
        log.warning("secret_file_unavailable")
        return None
    if path.stat().st_size > _MAX_SECRET_FILE_BYTES:
        log.warning("secret_file_too_large")
        return None
    value = path.read_text(encoding="utf-8").strip()
    return value or None


def default_providers() -> dict[str, SecretProvider]:
    return {"env": _env_provider, "file": _file_provider}


class SecretResolver:
    """Resolves literal-or-reference secret values through registered providers."""

    def __init__(self, providers: dict[str, SecretProvider] | None = None) -> None:
        self._providers = providers if providers is not None else default_providers()

    def register(self, scheme: str, provider: SecretProvider) -> None:
        self._providers[scheme.strip().lower()] = provider

    def resolve(self, raw: str | None) -> str | None:
        if raw is None:
            return None
        value = raw.strip()
        if not value:
            return None
        scheme, separator, reference = value.partition("://")
        if not separator:
            return value  # plain literal
        provider = self._providers.get(scheme.strip().lower())
        if provider is None:
            # Unrecognized scheme: treat as a literal so real secrets containing "://"
            # are preserved. Registered-but-failing providers still fail closed above.
            return value
        try:
            return provider(reference)
        except Exception:
            log.exception("secret_provider_failed", scheme=scheme.strip().lower())
            return None


_default_resolver = SecretResolver()


def resolve_secret_value(raw: str | None) -> str | None:
    """Resolve a single secret using the process-default resolver."""
    return _default_resolver.resolve(raw)


def default_resolver() -> SecretResolver:
    return _default_resolver
