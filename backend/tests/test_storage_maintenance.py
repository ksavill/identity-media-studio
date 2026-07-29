import hashlib
import uuid

import httpx
import pytest
import sqlalchemy as sa

from studio.db.models import (
    Asset,
    AuditEvent,
    IntegrityStatus,
    StorageQuarantine,
)
from studio.storage.s3 import S3Storage
from tests.conftest import make_test_app, requires_db
from tests.test_storage_and_dsp import FakeS3Client

pytestmark = requires_db


@pytest.fixture
async def api(session_factory):
    del session_factory
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            yield client, application


async def test_storage_quota_integrity_and_recoverable_gc(api, session_factory, tmp_path):
    client, application = api
    project_response = await client.post(
        "/api/v1/projects",
        json={"name": f"storage-{uuid.uuid4().hex}"},
    )
    assert project_response.status_code == 201
    project_id = project_response.json()["id"]

    quota = await client.put(
        f"/api/v1/projects/{project_id}/storage-quota",
        json={"quota_bytes": 4},
    )
    assert quota.status_code == 200
    rejected = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": ("too-large.bin", b"12345", "application/octet-stream")},
    )
    assert rejected.status_code == 413
    assert "project storage quota exceeded" in rejected.text

    await client.put(
        f"/api/v1/projects/{project_id}/storage-quota",
        json={"quota_bytes": 1024},
    )
    upload = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={
            "file": (
                f"{uuid.uuid4().hex}.bin",
                uuid.uuid4().bytes,
                "application/octet-stream",
            )
        },
    )
    assert upload.status_code == 201, upload.text
    media_id = upload.json()["id"]

    async with session_factory() as session:
        source = await session.scalar(
            sa.select(Asset).where(Asset.media_file_id == uuid.UUID(media_id))
        )
        assert source is not None
        source_uri = source.uri

    report = await client.get(
        "/api/v1/storage/report",
        params={"project_id": project_id},
    )
    assert report.status_code == 200, report.text
    report_body = report.json()
    assert report_body["source_asset_count"] == 1
    assert report_body["quota_bytes"] == 1024

    cannot_quarantine = await client.post(
        "/api/v1/storage/quarantine",
        json={"uris": [source_uri], "reason": "must remain referenced"},
    )
    assert cannot_quarantine.status_code == 409
    assert application.state.storage.exists(source_uri)

    application.state.storage.path_for(source_uri).write_bytes(b"corrupt")
    verification = await client.post("/api/v1/storage/integrity/verify")
    assert verification.status_code == 200
    assert verification.json()["results"]["corrupt"] == 1
    async with session_factory() as session:
        source = await session.scalar(sa.select(Asset).where(Asset.uri == source_uri))
        assert source is not None
        assert source.integrity_status == IntegrityStatus.CORRUPT

    orphan_source = tmp_path / "orphan.bin"
    orphan_source.write_bytes(uuid.uuid4().bytes)
    orphan_uri, _, _ = application.state.storage.put_file(orphan_source, "bin")
    orphans = await client.get("/api/v1/storage/orphans")
    assert orphans.status_code == 200
    assert orphan_uri in {item["uri"] for item in orphans.json()}

    quarantined = await client.post(
        "/api/v1/storage/quarantine",
        json={"uris": [orphan_uri], "reason": "contract test orphan"},
    )
    assert quarantined.status_code == 201, quarantined.text
    first_record_id = quarantined.json()[0]["id"]
    assert not application.state.storage.exists(orphan_uri)

    restored = await client.post(f"/api/v1/storage/quarantine/{first_record_id}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["status"] == "restored"
    assert application.state.storage.exists(orphan_uri)

    quarantined_again = await client.post(
        "/api/v1/storage/quarantine",
        json={"uris": [orphan_uri], "reason": "ready for permanent cleanup"},
    )
    assert quarantined_again.status_code == 201
    second_record_id = quarantined_again.json()[0]["id"]
    deleted = await client.post(
        f"/api/v1/storage/quarantine/{second_record_id}/delete",
        json={
            "reason": "verified disposable test object",
            "confirmation": "permanently-delete",
        },
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["status"] == "deleted"
    assert not application.state.storage.exists(orphan_uri)

    async with session_factory() as session:
        records = list((await session.execute(sa.select(StorageQuarantine))).scalars())
        actions = set(
            (
                await session.execute(
                    sa.select(AuditEvent.action).where(AuditEvent.action.like("storage_%"))
                )
            ).scalars()
        )
    assert {record.status.value for record in records} == {"restored", "deleted"}
    assert {
        "storage_integrity_verified",
        "storage_orphans_quarantined",
        "storage_quarantine_restored",
        "storage_quarantine_deleted",
    } <= actions


async def test_direct_presigned_object_upload_is_verified_before_registration(
    api,
    session_factory,
    tmp_path,
):
    client, application = api
    fake_client = FakeS3Client()
    application.state.storage = S3Storage(
        tmp_path / "s3",
        bucket="studio-test",
        prefix="workspace",
        server_side_encryption="AES256",
        client=fake_client,
    )
    project = await client.post(
        "/api/v1/projects",
        json={"name": f"direct-object-{uuid.uuid4().hex}"},
    )
    project_id = project.json()["id"]
    payload = b"direct browser upload"
    digest = hashlib.sha256(payload).hexdigest()

    initiated = await client.post(
        f"/api/v1/projects/{project_id}/media/object-uploads",
        json={
            "display_name": "Direct upload",
            "filename": "direct.bin",
            "content_type": "application/octet-stream",
            "size_bytes": len(payload),
            "sha256": digest,
        },
    )
    assert initiated.status_code == 201, initiated.text
    upload = initiated.json()
    key = upload["upload_fields"]["key"]
    fake_client.objects[("studio-test", key)] = {
        "body": payload,
        "metadata": {"sha256": digest},
        "extra": {},
    }

    completed = await client.post(f"/api/v1/media/object-uploads/{upload['id']}/complete")
    assert completed.status_code == 201, completed.text
    media_id = uuid.UUID(completed.json()["id"])
    async with session_factory() as session:
        asset = await session.scalar(sa.select(Asset).where(Asset.media_file_id == media_id))
    assert asset is not None
    assert asset.storage_backend == "s3"
    assert asset.encrypted is True
    assert asset.encryption_key_id == "AES256"
    assert asset.uri.endswith(f"/{digest[:2]}/{digest}.bin")
    assert "/.uploads/" not in asset.uri
