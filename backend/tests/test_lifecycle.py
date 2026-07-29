from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from studio.db.models import Asset, AssetKind, IntegrityStatus
from studio.services import storage_maintenance
from tests.conftest import requires_db

pytestmark = requires_db


async def _add_asset(session, storage, *, kind, uri, days_old):
    session.add(
        Asset(
            kind=kind,
            uri=uri,
            storage_backend=storage.backend,
            integrity_status=IntegrityStatus.VERIFIED,
            sha256=uri.rsplit("/", 1)[-1].split(".")[0].ljust(64, "0")[:64],
            size_bytes=10,
            created_at=datetime.now(UTC) - timedelta(days=days_old),
        )
    )


async def test_lifecycle_report_and_reclaim_are_tier_and_reference_aware(
    session_factory, storage, settings
):
    settings = settings.model_copy(
        update={"lifecycle_proxy_retention_days": 30, "lifecycle_cache_retention_days": 7}
    )
    digest = "a" * 64
    async with session_factory() as session:
        # A shared content-addressed digest used by BOTH an original and a proxy.
        await _add_asset(session, storage, kind=AssetKind.SOURCE, uri=f"local://{digest}.wav", days_old=999)
        await _add_asset(session, storage, kind=AssetKind.PROXY_WAV, uri=f"local://{digest}.wav", days_old=999)
        # Reclaimable regenerable derivatives past retention.
        await _add_asset(session, storage, kind=AssetKind.PROXY_WAV, uri=f"local://{'b' * 64}.wav", days_old=40)
        await _add_asset(session, storage, kind=AssetKind.THUMBNAIL, uri=f"local://{'c' * 64}.jpg", days_old=40)
        await _add_asset(session, storage, kind=AssetKind.PHOTO_ANALYSIS, uri=f"local://{'d' * 64}.json", days_old=8)
        # Within retention -> kept.
        await _add_asset(session, storage, kind=AssetKind.PROXY_WAV, uri=f"local://{'e' * 64}.wav", days_old=5)
        await session.commit()

        report = await storage_maintenance.lifecycle_report(
            session, settings, backend=storage.backend
        )

    assert report["enabled"] is True
    reclaimable = {c["uri"] for c in report["candidates"]}
    # The shared original digest is still referenced; the fresh proxy is within retention.
    assert reclaimable == {
        f"local://{'b' * 64}.wav",
        f"local://{'c' * 64}.jpg",
        f"local://{'d' * 64}.json",
    }
    assert report["candidates_by_tier"] == {"proxy": 2, "cache": 1}

    async with session_factory() as session:
        result = await storage_maintenance.reclaim_lifecycle(
            session, storage, settings, actor="admin@studio.test"
        )
        await session.commit()
    assert result["reclaimed_asset_rows"] == 3

    async with session_factory() as session:
        remaining_kinds = set(
            (await session.execute(sa.select(Asset.kind))).scalars()
        )
        # The original, the shared proxy digest, and the fresh proxy remain.
        assert AssetKind.SOURCE in remaining_kinds
        assert AssetKind.THUMBNAIL not in remaining_kinds
        assert AssetKind.PHOTO_ANALYSIS not in remaining_kinds
