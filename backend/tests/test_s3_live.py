"""Live S3-compatible object-storage contract.

Skipped unless a real endpoint is configured, so CI stays hermetic. Point it at MinIO or
AWS S3 to qualify the backend end to end:

    STUDIO_S3_TEST_ENDPOINT=http://localhost:9000   # omit for real AWS
    STUDIO_S3_TEST_BUCKET=studio-media
    STUDIO_S3_TEST_ACCESS_KEY_ID=...
    STUDIO_S3_TEST_SECRET_ACCESS_KEY=...
    STUDIO_S3_TEST_REGION=us-east-1

See docs/OBJECT_STORAGE_QUALIFICATION.md.
"""

import hashlib
import os
import tempfile
import uuid

import httpx
import pytest

from studio.storage.s3 import S3Storage

_BUCKET = os.environ.get("STUDIO_S3_TEST_BUCKET")
_ACCESS_KEY = os.environ.get("STUDIO_S3_TEST_ACCESS_KEY_ID")
_SECRET_KEY = os.environ.get("STUDIO_S3_TEST_SECRET_ACCESS_KEY")

requires_s3 = pytest.mark.skipif(
    not (_BUCKET and _ACCESS_KEY and _SECRET_KEY),
    reason="live S3 endpoint not configured (set STUDIO_S3_TEST_* to run)",
)

pytestmark = requires_s3


def _storage() -> S3Storage:
    return S3Storage(
        tempfile.mkdtemp(prefix="studio-s3-live-"),
        bucket=_BUCKET,
        prefix="studio-live-test",
        region=os.environ.get("STUDIO_S3_TEST_REGION", "us-east-1"),
        endpoint_url=os.environ.get("STUDIO_S3_TEST_ENDPOINT"),
        access_key_id=_ACCESS_KEY,
        secret_access_key=_SECRET_KEY,
    )


def test_live_s3_put_verify_quarantine_restore_roundtrip(tmp_path):
    storage = _storage()
    storage.check_ready()  # HeadBucket
    payload = os.urandom(4096)
    source = tmp_path / "live.bin"
    source.write_bytes(payload)
    uri, digest, size = storage.put_file(source, "bin")
    quarantined = ""
    try:
        assert size == len(payload)
        assert storage.verify(uri, digest)
        quarantine_id = uuid.uuid4().hex
        quarantined = storage.quarantine(uri, quarantine_id)
        assert not storage.exists(uri)
        storage.restore(quarantined, uri)
        quarantined = ""
        assert storage.verify(uri, digest)
    finally:
        if quarantined:
            storage.delete_quarantined(quarantined)
        else:
            storage.delete(uri)


def test_live_s3_presigned_browser_upload_roundtrip():
    storage = _storage()
    payload = b"presigned browser upload contract " * 64
    digest = hashlib.sha256(payload).hexdigest()
    post = storage.presigned_upload(
        digest=digest,
        ext="mp4",
        size_bytes=len(payload),
        content_type="video/mp4",
        upload_id=uuid.uuid4().hex,
    )
    response = httpx.post(
        post["url"],
        data=post["fields"],
        files={"file": ("upload.mp4", payload, "video/mp4")},
    )
    assert response.status_code in (200, 201, 204), response.text
    final_uri = storage.finalize_presigned_upload(post["uri"])
    try:
        assert storage.verify(final_uri, digest)
    finally:
        storage.delete(final_uri)
