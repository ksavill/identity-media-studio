import asyncio
import hashlib
import shutil
import time

import numpy as np
import pytest

from studio.db.models import AssetKind
from studio.media import dsp, peaks
from studio.services import assets as assets_svc
from studio.storage import local as local_storage
from studio.storage.s3 import S3Storage
from studio.tools.verify_storage import verify_backend


class FakeS3Client:
    def __init__(self):
        self.objects: dict[tuple[str, str], dict] = {}
        self.uploads = 0

    def head_object(self, *, Bucket, Key):
        try:
            item = self.objects[(Bucket, Key)]
        except KeyError:
            raise FileNotFoundError(Key) from None
        return {
            "ContentLength": len(item["body"]),
            "Metadata": item["metadata"],
        }

    def upload_file(self, Filename, Bucket, Key, ExtraArgs):
        self.uploads += 1
        with open(Filename, "rb") as source:
            body = source.read()
        self.objects[(Bucket, Key)] = {
            "body": body,
            "metadata": ExtraArgs.get("Metadata", {}),
            "extra": ExtraArgs,
        }

    def download_file(self, Bucket, Key, Filename):
        with open(Filename, "wb") as output:
            output.write(self.objects[(Bucket, Key)]["body"])

    def delete_object(self, *, Bucket, Key):
        self.objects.pop((Bucket, Key), None)

    def copy_object(self, *, Bucket, Key, CopySource, **kwargs):
        source = self.objects[(CopySource["Bucket"], CopySource["Key"])]
        self.objects[(Bucket, Key)] = {
            "body": source["body"],
            "metadata": source["metadata"],
            "extra": kwargs,
        }

    def list_objects_v2(self, *, Bucket, Prefix, ContinuationToken=None):
        del ContinuationToken
        return {
            "Contents": [
                {"Key": key}
                for bucket, key in self.objects
                if bucket == Bucket and key.startswith(Prefix)
            ],
            "IsTruncated": False,
        }

    def generate_presigned_post(self, *, Bucket, Key, Fields, Conditions, ExpiresIn):
        return {
            "url": f"https://objects.example/{Bucket}",
            "fields": {"key": Key, **Fields},
            "conditions": Conditions,
            "expires_in": ExpiresIn,
        }


def test_storage_roundtrip_and_dedupe(storage, tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(b"hello studio")
    uri, sha, size = storage.put_file(f, "txt")
    assert uri.startswith("local://") and uri.endswith(".txt")
    assert size == 12
    assert storage.exists(uri)
    assert storage.path_for(uri).read_bytes() == b"hello studio"
    uri2, sha2, _ = storage.put_file(f, "txt")
    assert (uri2, sha2) == (uri, sha)
    assert storage.verify(uri, sha)
    assert storage.iter_uris() == [uri]
    quarantined_uri = storage.quarantine(uri, "1" * 32)
    assert quarantined_uri.startswith("local-quarantine://")
    assert not storage.exists(uri)
    storage.restore(quarantined_uri, uri)
    assert storage.verify(uri, sha)
    quarantined_uri = storage.quarantine(uri, "2" * 32)
    storage.delete_quarantined(quarantined_uri)
    assert not storage.exists(uri)


def test_storage_accepts_preverified_digest_without_rehash(storage, tmp_path, monkeypatch):
    source = tmp_path / "known.bin"
    source.write_bytes(b"known content")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    def unexpected_hash(_path):
        raise AssertionError("preverified uploads must not be hashed twice")

    monkeypatch.setattr(local_storage, "sha256_file", unexpected_hash)
    uri, stored_digest, _size = storage.put_file(source, "bin", known_sha256=digest)
    assert stored_digest == digest
    assert storage.path_for(uri).read_bytes() == b"known content"


async def test_asset_storage_runs_off_event_loop(tmp_path):
    class SlowStorage:
        def put_file(self, source, ext, *, known_sha256=None):
            del source, ext, known_sha256
            time.sleep(0.15)
            return f"local://{'a' * 64}.bin", "a" * 64, 1

    class FakeResult:
        def scalar_one_or_none(self):
            return None

        def scalars(self):
            return []

    class FakeSession:
        def add(self, _asset):
            pass

        async def flush(self):
            pass

        async def execute(self, *_args, **_kwargs):
            return FakeResult()

    source = tmp_path / "source.bin"
    source.write_bytes(b"x")
    task = asyncio.create_task(
        assets_svc.add_asset(
            FakeSession(),
            SlowStorage(),
            project_id=None,
            media_file_id=None,
            kind=AssetKind.SOURCE,
            src=source,
            ext="bin",
        )
    )
    await asyncio.sleep(0.02)
    assert not task.done()
    await task


def test_storage_rejects_bad_uris(storage):
    for bad in (
        "local://../../etc/passwd",
        "local://zz",
        "file://x",
        "local://" + "a" * 64 + ".e!e",
    ):
        with pytest.raises((ValueError, FileNotFoundError)):
            storage.path_for(bad)


def test_storage_verification_command_contract(storage, tmp_path):
    result = verify_backend(storage, tmp_path)
    assert result["backend"] == "local"
    assert result["status"] == "verified"
    assert storage.iter_uris() == []


def test_s3_storage_contract_and_presigned_upload(tmp_path):
    client = FakeS3Client()
    storage = S3Storage(
        tmp_path,
        bucket="studio-test",
        prefix="tenant/media",
        server_side_encryption="aws:kms",
        kms_key_id="kms-key",
        client=client,
    )
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"example video bytes")

    uri, digest, size = storage.put_file(source, "mp4")
    assert size == len(b"example video bytes")
    assert uri == f"s3://studio-test/tenant/media/{digest[:2]}/{digest}.mp4"
    assert client.uploads == 1
    stored = next(iter(client.objects.values()))
    assert stored["metadata"] == {"sha256": digest}
    assert stored["extra"]["ServerSideEncryption"] == "aws:kms"
    assert stored["extra"]["SSEKMSKeyId"] == "kms-key"

    duplicate_uri, duplicate_digest, _ = storage.put_file(source, ".mp4")
    assert (duplicate_uri, duplicate_digest) == (uri, digest)
    assert client.uploads == 1
    assert storage.exists(uri)
    assert storage.iter_uris() == [uri]
    assert storage.verify(uri, digest)
    assert storage.path_for(uri).read_bytes() == source.read_bytes()

    shutil.rmtree(storage.root)
    assert storage.path_for(uri).read_bytes() == source.read_bytes()

    presigned = storage.presigned_upload(
        digest=digest,
        ext="mp4",
        size_bytes=size,
        content_type="video/mp4",
        upload_id="5" * 32,
    )
    assert "/.uploads/" in presigned["uri"]
    assert presigned["fields"]["x-amz-meta-sha256"] == digest
    assert presigned["fields"]["x-amz-server-side-encryption"] == "aws:kms"
    staged_key = presigned["fields"]["key"]
    client.objects[("studio-test", staged_key)] = stored
    assert storage.finalize_presigned_upload(presigned["uri"]) == uri
    assert ("studio-test", staged_key) not in client.objects

    quarantined_uri = storage.quarantine(uri, "3" * 32)
    assert quarantined_uri.startswith("s3-quarantine://studio-test/")
    assert not storage.exists(uri)
    assert storage.iter_uris() == []
    storage.restore(quarantined_uri, uri)
    assert storage.verify(uri, digest)
    quarantined_uri = storage.quarantine(uri, "4" * 32)
    storage.delete_quarantined(quarantined_uri)
    storage.delete(uri)
    assert not storage.exists(uri)


def test_s3_storage_rejects_foreign_or_malformed_uris(tmp_path):
    storage = S3Storage(
        tmp_path,
        bucket="studio-test",
        prefix="tenant/media",
        client=FakeS3Client(),
    )
    bad_uris = (
        f"s3://other-bucket/tenant/media/aa/{'a' * 64}.mp4",
        f"s3://studio-test/other/aa/{'a' * 64}.mp4",
        "s3://studio-test/tenant/media/not-a-digest.mp4",
    )
    for uri in bad_uris:
        with pytest.raises(ValueError):
            storage.path_for(uri)


def test_plan_spans_merges_pads_and_drops():
    spans, skipped = dsp.plan_spans(
        [(1000, 2000), (2100, 3000), (5000, 5100), (8000, 9000)],
        total_ms=10_000,
        merge_gap_ms=250,
        pad_ms=200,
        min_span_ms=300,
    )
    assert spans == [(800, 3200), (7800, 9200)]
    assert skipped == [(5000, 5100)]


def test_plan_spans_clamps_to_bounds():
    spans, _ = dsp.plan_spans([(0, 500), (9500, 10_000)], total_ms=10_000)
    assert spans[0][0] == 0
    assert spans[-1][1] == 10_000


def test_find_overlaps():
    spans = [(0, 1000), (2000, 3000)]
    others = [(900, 1200)]
    assert dsp.find_overlaps(spans, others) == [(0, 1000)]


def test_splice_crossfade_changes_span_only():
    sr = 16000
    base = np.ones((sr * 3, 1), dtype=np.float32) * 0.5
    replacement = np.ones((sr, 1), dtype=np.float32) * -0.5
    dsp.splice_with_crossfade(base, replacement, sr, fade_samples=160)
    assert np.allclose(base[: sr - 1], 0.5)
    assert np.allclose(base[2 * sr + 1 :], 0.5)
    mid = base[sr + sr // 2]
    assert abs(mid - (-0.5)) < 1e-5


def test_match_rms():
    quiet = np.ones((1000, 1), dtype=np.float32) * 0.1
    scaled = dsp.match_rms(quiet, target_rms=0.4)
    assert abs(dsp.rms(scaled) - 0.4) < 1e-3


def test_peaks_shape(wav_factory, tmp_path):
    wav = wav_factory("p.wav", duration_s=4.0)
    out = tmp_path / "peaks.json"
    data = peaks.write_peaks(wav, out)
    assert out.exists()
    assert data["sample_rate"] == 16000
    assert abs(data["duration_ms"] - 4000) <= 5
    assert [lv["spb"] for lv in data["levels"]] == [256, 2048, 16384]
    finest = data["levels"][0]
    assert len(finest["min"]) == len(finest["max"]) > 0
    assert max(finest["max"]) <= 127 and min(finest["min"]) >= -127


def test_concatenate_wav_slices_reads_requested_ranges_only(wav_factory, tmp_path):
    source = wav_factory("slices.wav", duration_s=10.0)
    output = tmp_path / "selected.wav"
    sample_rate, frames = dsp.concatenate_wav_slices(
        [(source, 1000, 2000), (source, 7000, 8500)], output
    )
    selected, selected_rate = dsp.read_wav(output)
    assert selected_rate == sample_rate
    assert frames == selected.shape[0] == int(2.5 * sample_rate)
