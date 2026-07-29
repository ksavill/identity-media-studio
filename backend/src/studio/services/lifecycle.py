"""Storage lifecycle policies for proxy, cache, original, and archival media.

Assets fall into lifecycle tiers by kind:

- ``original``  — the authoritative bytes (uploaded source, ingest master). Never
  auto-deleted; only ever archived.
- ``proxy``     — regenerable browser/review derivatives (proxies, thumbnails, previews,
  peaks, filmstrips). Cheap to recompute, so old ones may be reclaimed by policy.
- ``cache``     — regenerable analysis artifacts (probes, analyses, keyframe/scene data).
- ``retained``  — non-regenerable outputs and provenance. Never reclaimed automatically.

Lifecycle policy adds *time-based* reclamation for the two regenerable tiers on top of the
reference-aware garbage collector: a proxy/cache asset older than its configured retention
whose bytes are not otherwise referenced and not legally held is a candidate for
reclamation. Originals and retained assets are always excluded, and reclaim remains
reference-checked.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from studio.db.models import AssetKind

ORIGINAL = "original"
PROXY = "proxy"
CACHE = "cache"
RETAINED = "retained"

# Regenerable browser/review derivatives.
_PROXY_KINDS = {
    AssetKind.PROXY_WAV,
    AssetKind.AUDIO_CHANNEL,
    AssetKind.PEAKS,
    AssetKind.PHOTO_PREVIEW,
    AssetKind.THUMBNAIL,
}
# Regenerable analysis artifacts.
_CACHE_KINDS = {
    AssetKind.AUDIO_EVENT_ANALYSIS,
    AssetKind.PHOTO_ANALYSIS,
}
# Authoritative source bytes — never lifecycle-reclaimed.
_ORIGINAL_KINDS = {
    AssetKind.SOURCE,
    AssetKind.MASTER_WAV,
    AssetKind.VOICE_LAB_SOURCE,
}


def tier_for_kind(kind: AssetKind) -> str:
    """Lifecycle tier for an asset kind. Anything not explicitly regenerable or original
    is treated as ``retained`` and excluded from reclamation."""
    if kind in _ORIGINAL_KINDS:
        return ORIGINAL
    if kind in _PROXY_KINDS:
        return PROXY
    if kind in _CACHE_KINDS:
        return CACHE
    return RETAINED


@dataclass(frozen=True)
class LifecyclePolicy:
    proxy_retention_days: int
    cache_retention_days: int

    @classmethod
    def from_settings(cls, settings) -> LifecyclePolicy:
        return cls(
            proxy_retention_days=int(settings.lifecycle_proxy_retention_days),
            cache_retention_days=int(settings.lifecycle_cache_retention_days),
        )

    def retention_days(self, tier: str) -> int:
        if tier == PROXY:
            return self.proxy_retention_days
        if tier == CACHE:
            return self.cache_retention_days
        return 0  # originals/retained: no time-based reclamation

    @property
    def enabled(self) -> bool:
        return self.proxy_retention_days > 0 or self.cache_retention_days > 0


@dataclass(frozen=True)
class LifecycleAsset:
    uri: str
    kind: AssetKind
    created_at: datetime
    legal_hold: bool = False


@dataclass(frozen=True)
class LifecycleCandidate:
    uri: str
    tier: str
    age_days: float
    retention_days: int


def lifecycle_candidates(
    assets: Iterable[LifecycleAsset],
    policy: LifecyclePolicy,
    *,
    referenced_uris: set[str],
    now: datetime | None = None,
) -> list[LifecycleCandidate]:
    """Regenerable proxy/cache assets past their retention that are safe to reclaim.

    An asset is a candidate only when its tier has a positive retention, it is older than
    that retention, it is not legally held, and its bytes are not referenced by any asset
    that must be kept (``referenced_uris``). Originals and retained assets are never
    returned.
    """
    current = now or datetime.now(UTC)
    candidates: list[LifecycleCandidate] = []
    for asset in assets:
        tier = tier_for_kind(asset.kind)
        if tier not in (PROXY, CACHE):
            continue
        retention = policy.retention_days(tier)
        if retention <= 0 or asset.legal_hold:
            continue
        if asset.uri in referenced_uris:
            continue
        age = (current - asset.created_at).total_seconds() / 86400.0
        if age < retention:
            continue
        candidates.append(
            LifecycleCandidate(
                uri=asset.uri,
                tier=tier,
                age_days=round(age, 3),
                retention_days=retention,
            )
        )
    return candidates


def retention_cutoffs(policy: LifecyclePolicy, now: datetime | None = None) -> dict[str, datetime | None]:
    """Per-tier cutoff instants (assets created before are past retention)."""
    current = now or datetime.now(UTC)
    return {
        PROXY: current - timedelta(days=policy.proxy_retention_days)
        if policy.proxy_retention_days > 0
        else None,
        CACHE: current - timedelta(days=policy.cache_retention_days)
        if policy.cache_retention_days > 0
        else None,
    }
