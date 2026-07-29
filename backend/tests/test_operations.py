from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from studio.db.models import (
    Asset,
    AssetKind,
    IntegrityStatus,
    Job,
    JobStatus,
    JobType,
    Lane,
)
from studio.services import backup
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


async def test_operational_status_metrics_and_backup_alerts(
    session_factory,
    tmp_path,
):
    now = datetime.now(UTC)
    application = make_test_app()
    async with application.router.lifespan_context(application):
        source = tmp_path / "operations-source.bin"
        source.write_bytes(b"operational storage evidence")
        uri, digest, size = application.state.storage.put_file(source, "bin")
        async with session_factory() as session:
            session.add(
                Asset(
                    kind=AssetKind.SOURCE,
                    uri=uri,
                    storage_backend=application.state.storage.backend,
                    integrity_status=IntegrityStatus.VERIFIED,
                    last_verified_at=now,
                    sha256=digest,
                    size_bytes=size,
                    created_at=now - timedelta(minutes=10),
                )
            )
            session.add_all(
                [
                    Job(
                        type=JobType.INGEST,
                        status=JobStatus.RUNNING,
                        lane=Lane.CPU,
                        queued_at=now - timedelta(minutes=20),
                        available_at=now - timedelta(minutes=20),
                        started_at=now - timedelta(minutes=19),
                        heartbeat_at=now - timedelta(minutes=10),
                        attempts=1,
                    ),
                    Job(
                        type=JobType.REDACT_PHOTO,
                        status=JobStatus.FAILED,
                        lane=Lane.CPU,
                        queued_at=now - timedelta(minutes=5),
                        available_at=now - timedelta(minutes=5),
                        started_at=now - timedelta(minutes=4),
                        finished_at=now - timedelta(minutes=3),
                        error_code="access_denied",
                        attempts=1,
                    ),
                ]
            )
            await session.commit()
            await backup.record_backup_outcome(
                session,
                status="failed",
                destination=Path("/private/backups/nightly.imsbackup"),
                encrypted=True,
                error="pg_dump exited with status 1",
            )

        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            unauthorized = await client.get("/api/v1/storage/operations")
            assert unauthorized.status_code == 401
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            response = await client.get(
                "/api/v1/storage/operations",
                params={"refresh": "true"},
            )
            assert response.status_code == 200, response.text
            body = response.json()
            metrics = await client.get("/api/v1/metrics")

    assert body["storage"]["physical_referenced_bytes"] == size
    assert body["storage"]["growth_24h_bytes"] == size
    assert body["storage"]["growth_7d_bytes"] == size
    assert body["backup"]["latest_attempt_status"] == "failed"
    assert body["backup"]["destination_name"] == "nightly.imsbackup"
    assert "/private/" not in str(body["backup"])
    assert body["stuck_job_count"] == 1
    alert_codes = {alert["code"] for alert in body["alerts"]}
    assert {
        "stuck_jobs",
        "failed_backup",
        "backup_missing",
    } <= alert_codes

    assert metrics.status_code == 200, metrics.text
    assert 'studio_storage_growth_bytes{window="24h"}' in metrics.text
    assert 'studio_backup_last_attempt_status{status="failed"} 1' in metrics.text
    assert (
        'studio_active_alerts{code="stuck_jobs",severity="critical"} 1'
        in metrics.text
    )
