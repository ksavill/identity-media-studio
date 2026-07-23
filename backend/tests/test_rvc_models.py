import asyncio
import json
import time

import httpx
import sqlalchemy as sa

from studio.core.config import get_settings
from studio.db.models import Asset, AuditEvent, VoiceProfile
from studio.services import rvc_models
from studio.storage import LocalStorage
from tests.conftest import make_test_app, requires_db


@requires_db
async def test_rvc_model_upload_uses_only_content_addressed_storage(
    session_factory, monkeypatch
):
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

            monkeypatch.setattr(rvc_models, "validate_model_files", slow_validate)

            bad = await client.post(
                "/api/v1/rvc/models",
                data={
                    "name": "bad",
                    "consent_type": "self",
                    "consent_reference": "test consent",
                    "attested_by": "Test Admin",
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
                        "consent_type": "owned_content",
                        "consent_reference": "test release 123",
                        "attested_by": "Test Admin",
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

            duplicate = await client.post(
                "/api/v1/rvc/models",
                data={
                    "name": "Duplicate voice",
                    "consent_type": "self",
                    "consent_reference": "same model test",
                    "attested_by": "Test Admin",
                },
                files={"model": ("duplicate.pth", b"model-content")},
            )
            assert duplicate.status_code == 409

    async with session_factory() as session:
        profile = (
            await session.execute(
                sa.select(VoiceProfile).where(VoiceProfile.name == "Uploaded voice")
            )
        ).scalar_one()
        assets = (
            await session.execute(sa.select(Asset).order_by(Asset.created_at))
        ).scalars().all()
        audit = (
            await session.execute(
                sa.select(AuditEvent).where(AuditEvent.action == "rvc_model_uploaded")
            )
        ).scalar_one()

    assert profile.artifacts["rvc_source"] == "uploaded"
    assert profile.artifacts["rvc_model_uri"].startswith("local://")
    assert profile.artifacts["rvc_index_uri"].startswith("local://")
    assert all("source" not in asset.meta for asset in assets)
    assert all("original_name" in asset.meta for asset in assets)
    assert "Programming" not in json.dumps(profile.artifacts)
    assert audit.details["has_index"] is True

    storage = LocalStorage(get_settings().data_dir)
    assert storage.exists(profile.artifacts["rvc_model_uri"])
    assert storage.exists(profile.artifacts["rvc_index_uri"])
