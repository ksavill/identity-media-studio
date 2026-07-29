import hashlib
import hmac
import io
import json
import uuid
import zipfile

import httpx
import pytest
from PIL import Image

from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


def _image() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (320, 240), (50, 95, 145)).save(output, "PNG")
    return output.getvalue()


@pytest.fixture
async def api():
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            yield client


async def test_project_identity_appearance_bundle_is_reproducible(
    api,
    settings,
):
    client = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": f"appearance-report-{uuid.uuid4()}"},
    )
    project_id = project.json()["id"]
    upload = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": ("appearance.png", _image(), "image/png")},
    )
    assert upload.status_code == 201, upload.text
    media_id = upload.json()["id"]
    detail = (await client.get(f"/api/v1/media/{media_id}")).json()
    source = next(asset for asset in detail["assets"] if asset["kind"] == "source")
    identity = await client.post(
        "/api/v1/identities",
        json={
            "display_name": "Report Subject",
            "scope": "restricted",
            "tags": ["cast"],
        },
    )
    identity_id = identity.json()["id"]
    observation = await client.post(
        "/api/v1/identity-observations",
        json={
            "identity_id": identity_id,
            "project_id": project_id,
            "media_file_id": media_id,
            "asset_id": source["id"],
            "modality": "photo_face",
            "region": {
                "normalized": {
                    "x": 0.2,
                    "y": 0.1,
                    "width": 0.5,
                    "height": 0.6,
                }
            },
            "quality_score": 0.91,
            "engine_id": "human-reviewed",
            "engine_version": "1",
        },
    )
    assert observation.status_code == 201, observation.text

    created = await client.post(
        f"/api/v1/identities/{identity_id}/appearance-report",
        json={"project_id": project_id, "maximum_contact_sheet_items": 50},
    )
    assert created.status_code == 201, created.text
    asset = created.json()
    assert asset["kind"] == "export_bundle"
    assert asset["meta"]["report_type"] == "identity_appearance"
    assert asset["meta"]["manifest"]["appearance_count"] == 1
    assert asset["meta"]["package"]["files"] == [
        "contact-sheet.jpg",
        "appearances.json",
        "appearances.csv",
        "manifest.json",
    ]

    download = await client.get(f"/api/v1/assets/{asset['id']}/download")
    assert download.status_code == 200, download.text
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        assert set(archive.namelist()) == {
            "contact-sheet.jpg",
            "appearances.json",
            "appearances.csv",
            "manifest.json",
        }
        appearances = json.loads(archive.read("appearances.json"))
        assert appearances["identity"]["display_name"] == "Report Subject"
        assert appearances["appearances"][0]["observation_id"] == observation.json()["id"]
        assert appearances["appearances"][0]["media_name"] == "appearance.png"
        assert b"human-reviewed" in archive.read("appearances.csv")
        with Image.open(io.BytesIO(archive.read("contact-sheet.jpg"))) as contact_sheet:
            assert contact_sheet.width == 1200
            assert not contact_sheet.getexif()
        manifest = json.loads(archive.read("manifest.json"))
        integrity = manifest.pop("integrity")
        canonical = json.dumps(
            manifest,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
        digest = hashlib.sha256(canonical).hexdigest()
        assert digest == integrity["payload_sha256"]
        assert hmac.compare_digest(
            integrity["signature"],
            hmac.new(
                settings.secret_key.get_secret_value().encode(),
                digest.encode("ascii"),
                hashlib.sha256,
            ).hexdigest(),
        )
