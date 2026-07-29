import asyncio
import hashlib
import io
import json
import time
import zipfile

import httpx
import sqlalchemy as sa

from studio.core.config import get_settings
from studio.db.models import Asset, AuditEvent, VoiceProfile
from studio.rvc_native.checkpoint import CheckpointInfo
from studio.services import rvc_models
from studio.storage import LocalStorage
from tests.conftest import make_test_app, requires_db


@requires_db
async def test_rvc_model_upload_uses_only_content_addressed_storage(session_factory, monkeypatch):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text
            assert (await client.get("/api/v1/rvc/status")).status_code == 200

            def slow_validate(*_args):
                time.sleep(0.15)
                return CheckpointInfo(
                    version="v2",
                    sample_rate=40_000,
                    pitch_guidance=True,
                    vocoder="HiFi-GAN",
                    speakers=1,
                    config=(),
                )

            monkeypatch.setattr(rvc_models, "validate_model_files", slow_validate)

            bad = await client.post(
                "/api/v1/rvc/models",
                data={
                    "name": "bad",
                },
                files={"model": ("bad.txt", b"not-a-model")},
            )
            assert bad.status_code == 400

            upload_task = asyncio.create_task(
                client.post(
                    "/api/v1/rvc/models",
                    data={
                        "name": "Uploaded voice",
                        "description": "Native upload test",
                    },
                    files={
                        "model": ("alice.pth", b"model-content"),
                        "index": ("alice.index", b"index-content"),
                    },
                )
            )
            await asyncio.sleep(0.02)
            assert not upload_task.done()
            assert (await client.get("/api/v1/health")).status_code == 200
            response = await upload_task
            assert response.status_code == 201, response.text
            assert response.json()["engine_id"] == "rvc-native"
            assert response.json()["status"] == "ready"
            profile_id = response.json()["id"]

            exported = await client.get(f"/api/v1/voice-profiles/{profile_id}/export")
            assert exported.status_code == 200, exported.text
            assert exported.headers["content-type"] == "application/zip"
            assert exported.headers["x-studio-rvc-bundle-schema"] == rvc_models.EXPORT_SCHEMA
            assert (
                hashlib.sha256(exported.content).hexdigest()
                == exported.headers["x-studio-content-sha256"]
            )
            with zipfile.ZipFile(io.BytesIO(exported.content)) as bundle:
                assert set(bundle.namelist()) == {
                    "manifest.json",
                    "model/model.pth",
                    "index/model.index",
                    "checksums.sha256",
                    "README.txt",
                }
                assert bundle.read("model/model.pth") == b"model-content"
                assert bundle.read("index/model.index") == b"index-content"
                manifest = json.loads(bundle.read("manifest.json"))
                assert manifest["schema"] == rvc_models.EXPORT_SCHEMA
                assert manifest["compatibility"] == {
                    "rvc_version": "v2",
                    "sample_rate": 40_000,
                    "pitch_guidance": True,
                    "vocoder": "HiFi-GAN",
                    "speaker_count": 1,
                }
                checksums = bundle.read("checksums.sha256").decode()
                for member in (
                    "manifest.json",
                    "model/model.pth",
                    "index/model.index",
                    "README.txt",
                ):
                    expected = hashlib.sha256(bundle.read(member)).hexdigest()
                    assert f"{expected}  {member}" in checksums
                serialized = json.dumps(manifest)
                assert "local://" not in serialized
                assert "Programming" not in serialized

            duplicate = await client.post(
                "/api/v1/rvc/models",
                data={
                    "name": "Duplicate voice",
                },
                files={"model": ("duplicate.pth", b"model-content")},
            )
            assert duplicate.status_code == 409

            reference_only = await client.post(
                "/api/v1/voice-profiles",
                json={"name": "Reference only", "description": ""},
            )
            assert reference_only.status_code == 201
            unavailable = await client.get(
                f"/api/v1/voice-profiles/{reference_only.json()['id']}/export"
            )
            assert unavailable.status_code == 409
            assert "does not contain an exportable RVC model" in unavailable.text

    async with session_factory() as session:
        profile = (
            await session.execute(
                sa.select(VoiceProfile).where(VoiceProfile.name == "Uploaded voice")
            )
        ).scalar_one()
        assets = (
            (await session.execute(sa.select(Asset).order_by(Asset.created_at))).scalars().all()
        )
        audit = (
            await session.execute(
                sa.select(AuditEvent).where(AuditEvent.action == "rvc_model_uploaded")
            )
        ).scalar_one()
        export_audit = (
            await session.execute(
                sa.select(AuditEvent).where(AuditEvent.action == "rvc_model_exported")
            )
        ).scalar_one()

    assert profile.artifacts["rvc_source"] == "uploaded"
    assert profile.artifacts["rvc_model_uri"].startswith("local://")
    assert profile.artifacts["rvc_index_uri"].startswith("local://")
    assert all("source" not in asset.meta for asset in assets)
    assert all("original_name" in asset.meta for asset in assets)
    assert "Programming" not in json.dumps(profile.artifacts)
    assert audit.details["has_index"] is True
    assert export_audit.details["has_index"] is True
    assert export_audit.details["schema"] == rvc_models.EXPORT_SCHEMA

    storage = LocalStorage(get_settings().data_dir)
    assert storage.exists(profile.artifacts["rvc_model_uri"])
    assert storage.exists(profile.artifacts["rvc_index_uri"])
