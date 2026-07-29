"""S3-compatible content-addressed storage with a local working cache."""

import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from studio.storage.local import sha256_file

_URI_RE = re.compile(
    r"^s3://([A-Za-z0-9][A-Za-z0-9._-]{1,254})/(.+/)?"
    r"([0-9a-f]{64})(\.[A-Za-z0-9]{1,10})?$"
)
_QUARANTINE_URI_RE = re.compile(
    r"^s3-quarantine://([A-Za-z0-9][A-Za-z0-9._-]{1,254})/"
    r"(.+)/([0-9a-f]{64})(\.[A-Za-z0-9]{1,10})?$"
)


class S3Storage:
    backend = "s3"

    def __init__(
        self,
        data_dir: Path,
        *,
        bucket: str,
        prefix: str = "identity-media-studio",
        region: str | None = None,
        endpoint_url: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        server_side_encryption: str = "none",
        kms_key_id: str | None = None,
        client: Any | None = None,
    ):
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self.root = Path(data_dir) / "object-cache"
        self.tmp = Path(data_dir) / "tmp"
        self.root.mkdir(parents=True, exist_ok=True)
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.server_side_encryption = server_side_encryption
        self.kms_key_id = kms_key_id
        self.encrypted = server_side_encryption != "none"
        self.encryption_key_id = (
            kms_key_id
            if server_side_encryption == "aws:kms"
            else server_side_encryption
            if self.encrypted
            else None
        )
        if client is None:
            try:
                import boto3
            except ImportError:
                raise RuntimeError(
                    "S3 storage requires boto3; install the object-storage extra"
                ) from None
            client = boto3.client(
                "s3",
                region_name=region,
                endpoint_url=endpoint_url,
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
            )
        self.client = client

    def check_ready(self) -> None:
        if not self.tmp.is_dir() or not self.root.is_dir():
            raise RuntimeError("S3 working cache is unavailable")
        self.client.head_bucket(Bucket=self.bucket)

    def _key(self, digest: str, ext: str) -> str:
        path = f"{digest[:2]}/{digest}{ext}"
        return f"{self.prefix}/{path}" if self.prefix else path

    def _uri(self, key: str) -> str:
        return f"s3://{self.bucket}/{key}"

    def _parse(self, uri: str) -> tuple[str, str, str]:
        match = _URI_RE.match(uri)
        if not match or match.group(1) != self.bucket:
            raise ValueError(f"invalid S3 storage uri: {uri!r}")
        prefix = match.group(2) or ""
        digest = match.group(3)
        ext = match.group(4) or ""
        key = f"{prefix}{digest}{ext}"
        if self.prefix and not key.startswith(f"{self.prefix}/"):
            raise ValueError("S3 uri is outside the configured prefix")
        return key, digest, ext

    def _cache_path(self, digest: str, ext: str) -> Path:
        return self.root / digest[:2] / f"{digest}{ext}"

    def _encryption_args(self) -> dict[str, str]:
        if self.server_side_encryption == "none":
            return {}
        args = {"ServerSideEncryption": self.server_side_encryption}
        if self.server_side_encryption == "aws:kms" and self.kms_key_id:
            args["SSEKMSKeyId"] = self.kms_key_id
        return args

    def put_file(
        self, source: Path, ext: str, *, known_sha256: str | None = None
    ) -> tuple[str, str, int]:
        ext = ext if ext.startswith(".") else f".{ext}"
        if not re.fullmatch(r"\.[A-Za-z0-9]{1,10}", ext):
            raise ValueError(f"invalid extension: {ext!r}")
        digest = known_sha256 or sha256_file(source)
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("known_sha256 must be a lowercase SHA-256 digest")
        key = self._key(digest, ext)
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
        except Exception:
            self.client.upload_file(
                str(source),
                self.bucket,
                key,
                ExtraArgs={
                    "Metadata": {"sha256": digest},
                    **self._encryption_args(),
                },
            )
        return self._uri(key), digest, source.stat().st_size

    def path_for(self, uri: str) -> Path:
        key, digest, ext = self._parse(uri)
        cached = self._cache_path(digest, ext)
        if cached.exists() and sha256_file(cached) == digest:
            return cached
        cached.parent.mkdir(parents=True, exist_ok=True)
        temporary = cached.with_name(f".{cached.name}.{uuid.uuid4().hex}.part")
        try:
            self.client.download_file(self.bucket, key, str(temporary))
            if sha256_file(temporary) != digest:
                raise RuntimeError(f"S3 object digest mismatch: {uri}")
            temporary.replace(cached)
        finally:
            temporary.unlink(missing_ok=True)
        return cached

    def exists(self, uri: str) -> bool:
        key, _, _ = self._parse(uri)
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False

    def size(self, uri: str) -> int:
        key, _, _ = self._parse(uri)
        return int(self.client.head_object(Bucket=self.bucket, Key=key)["ContentLength"])

    def delete(self, uri: str) -> None:
        key, digest, ext = self._parse(uri)
        self.client.delete_object(Bucket=self.bucket, Key=key)
        self._cache_path(digest, ext).unlink(missing_ok=True)

    def verify(self, uri: str, expected_sha256: str) -> bool:
        temporary = self.tmp / f"verify-{uuid.uuid4().hex}.part"
        try:
            key, _, _ = self._parse(uri)
            self.client.download_file(self.bucket, key, str(temporary))
            return sha256_file(temporary) == expected_sha256
        except (OSError, RuntimeError, ValueError):
            return False
        finally:
            temporary.unlink(missing_ok=True)

    def iter_uris(self) -> list[str]:
        prefix = f"{self.prefix}/" if self.prefix else ""
        uris: list[str] = []
        token: str | None = None
        while True:
            args: dict[str, Any] = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                args["ContinuationToken"] = token
            response = self.client.list_objects_v2(**args)
            for item in response.get("Contents", []):
                key = str(item["Key"])
                if any(marker in f"/{key}" for marker in ("/.quarantine/", "/.uploads/")):
                    continue
                uri = self._uri(key)
                if _URI_RE.match(uri):
                    uris.append(uri)
            if not response.get("IsTruncated"):
                return sorted(uris)
            token = response.get("NextContinuationToken")

    def presigned_upload(
        self,
        *,
        digest: str,
        ext: str,
        size_bytes: int,
        content_type: str,
        upload_id: str,
        expires_seconds: int = 900,
    ) -> dict:
        ext = ext if ext.startswith(".") else f".{ext}"
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("digest must be a lowercase SHA-256 value")
        if not re.fullmatch(r"\.[A-Za-z0-9]{1,10}", ext):
            raise ValueError(f"invalid extension: {ext!r}")
        if size_bytes <= 0:
            raise ValueError("size_bytes must be positive")
        if not re.fullmatch(r"[0-9a-f]{32}", upload_id):
            raise ValueError("upload_id must be a lowercase UUID hex value")
        staging_path = f".uploads/{upload_id}/{digest}{ext}"
        key = f"{self.prefix}/{staging_path}" if self.prefix else staging_path
        fields = {
            "x-amz-meta-sha256": digest,
            "Content-Type": content_type,
        }
        encryption = self._encryption_args()
        if encryption.get("ServerSideEncryption"):
            fields["x-amz-server-side-encryption"] = encryption["ServerSideEncryption"]
        if encryption.get("SSEKMSKeyId"):
            fields["x-amz-server-side-encryption-aws-kms-key-id"] = encryption["SSEKMSKeyId"]
        result = self.client.generate_presigned_post(
            Bucket=self.bucket,
            Key=key,
            Fields=fields,
            Conditions=[
                *[{key: value} for key, value in fields.items()],
                ["content-length-range", size_bytes, size_bytes],
            ],
            ExpiresIn=expires_seconds,
        )
        return {**result, "uri": self._uri(key)}

    def finalize_presigned_upload(self, staged_uri: str) -> str:
        staged_key, digest, ext = self._parse(staged_uri)
        if "/.uploads/" not in f"/{staged_key}":
            raise ValueError("object is not in the upload staging namespace")
        final_key = self._key(digest, ext)
        try:
            self.client.head_object(Bucket=self.bucket, Key=final_key)
        except Exception:
            self.client.copy_object(
                Bucket=self.bucket,
                Key=final_key,
                CopySource={"Bucket": self.bucket, "Key": staged_key},
                MetadataDirective="COPY",
                **self._encryption_args(),
            )
        self.client.delete_object(Bucket=self.bucket, Key=staged_key)
        return self._uri(final_key)

    def clear_cache(self) -> None:
        if self.root.exists():
            shutil.rmtree(self.root)
        self.root.mkdir(parents=True, exist_ok=True)

    def quarantine(self, uri: str, quarantine_id: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{32}", quarantine_id):
            raise ValueError("quarantine_id must be a lowercase UUID hex value")
        key, digest, ext = self._parse(uri)
        relative = key.removeprefix(f"{self.prefix}/") if self.prefix else key
        quarantine_key = (
            f"{self.prefix}/.quarantine/{quarantine_id}/{relative}"
            if self.prefix
            else f".quarantine/{quarantine_id}/{relative}"
        )
        self.client.copy_object(
            Bucket=self.bucket,
            Key=quarantine_key,
            CopySource={"Bucket": self.bucket, "Key": key},
            **self._encryption_args(),
        )
        self.client.delete_object(Bucket=self.bucket, Key=key)
        self._cache_path(digest, ext).unlink(missing_ok=True)
        return f"s3-quarantine://{self.bucket}/{quarantine_key}"

    def _parse_quarantined(self, uri: str) -> tuple[str, str, str]:
        match = _QUARANTINE_URI_RE.match(uri)
        if not match or match.group(1) != self.bucket:
            raise ValueError(f"invalid S3 quarantine uri: {uri!r}")
        digest = match.group(3)
        ext = match.group(4) or ""
        key = f"{match.group(2)}/{digest}{ext}"
        expected_prefix = f"{self.prefix}/.quarantine/" if self.prefix else ".quarantine/"
        if not key.startswith(expected_prefix):
            raise ValueError("S3 quarantine uri is outside the configured prefix")
        return key, digest, ext

    def restore(self, quarantined_uri: str, original_uri: str) -> None:
        quarantine_key, quarantined_digest, quarantined_ext = self._parse_quarantined(
            quarantined_uri
        )
        original_key, original_digest, original_ext = self._parse(original_uri)
        if (quarantined_digest, quarantined_ext) != (
            original_digest,
            original_ext,
        ):
            raise ValueError("quarantine and original URIs identify different content")
        self.client.copy_object(
            Bucket=self.bucket,
            Key=original_key,
            CopySource={"Bucket": self.bucket, "Key": quarantine_key},
            **self._encryption_args(),
        )
        self.client.delete_object(Bucket=self.bucket, Key=quarantine_key)

    def delete_quarantined(self, quarantined_uri: str) -> None:
        key, _, _ = self._parse_quarantined(quarantined_uri)
        self.client.delete_object(Bucket=self.bucket, Key=key)
