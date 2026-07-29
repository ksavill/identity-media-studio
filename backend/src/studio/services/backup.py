"""Coordinated database-and-asset backups with optional AES-256-GCM encryption."""

import hashlib
import json
import os
import secrets
import subprocess
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import Asset, AuditEvent
from studio.storage import Storage

_MAGIC = b"IMS-BACKUP-1\0"
_SALT_BYTES = 16
_NONCE_BYTES = 12
_TAG_BYTES = 16
_CHUNK = 1024 * 1024


async def record_backup_outcome(
    session: AsyncSession,
    *,
    status: str,
    destination: Path,
    encrypted: bool,
    manifest: dict | None = None,
    archive_bytes: int | None = None,
    error: str | None = None,
) -> AuditEvent:
    """Record a bounded, non-secret backup outcome in the durable audit ledger."""
    if status not in {"succeeded", "failed"}:
        raise ValueError("backup status must be succeeded or failed")
    event = AuditEvent(
        actor="system:backup",
        action=f"backup_{status}",
        entity_type="storage_backend",
        entity_id=(manifest or {}).get("storage_backend"),
        details={
            "destination_name": destination.name[:400],
            "encrypted": encrypted,
            "archive_bytes": archive_bytes,
            "object_count": (manifest or {}).get("object_count"),
            "asset_record_count": (manifest or {}).get("asset_record_count"),
            "schema_revision": (manifest or {}).get("schema_revision"),
            "error": error[:1000] if error else None,
        },
    )
    session.add(event)
    await session.commit()
    await session.refresh(event)
    return event


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _postgres_args(database_url: str) -> tuple[list[str], dict[str, str]]:
    url = make_url(database_url.replace("+asyncpg", ""))
    args: list[str] = []
    if url.host:
        args += ["--host", url.host]
    if url.port:
        args += ["--port", str(url.port)]
    if url.username:
        args += ["--username", url.username]
    if url.database:
        args += ["--dbname", url.database]
    environment = dict(os.environ)
    if url.password:
        environment["PGPASSWORD"] = url.password
    return args, environment


def _run_database_dump(database_url: str, destination: Path) -> None:
    args, environment = _postgres_args(database_url)
    try:
        subprocess.run(
            [
                "pg_dump",
                *args,
                "--format=custom",
                "--no-owner",
                "--file",
                str(destination),
            ],
            check=True,
            env=environment,
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise RuntimeError(
            "pg_dump is required; install PostgreSQL client tools or run the "
            "backup command in the Studio container"
        ) from None


def _run_database_restore(database_url: str, source: Path) -> None:
    args, environment = _postgres_args(database_url)
    try:
        subprocess.run(
            [
                "pg_restore",
                *args,
                "--clean",
                "--if-exists",
                "--no-owner",
                "--exit-on-error",
                str(source),
            ],
            check=True,
            env=environment,
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise RuntimeError(
            "pg_restore is required; install PostgreSQL client tools or run the "
            "restore command in the Studio container"
        ) from None


def encrypt_file(source: Path, destination: Path, passphrase: str) -> None:
    if len(passphrase) < 12:
        raise ValueError("backup passphrase must be at least 12 characters")
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError:
        raise RuntimeError("encrypted backups require the backup dependency extra") from None
    salt = secrets.token_bytes(_SALT_BYTES)
    nonce = secrets.token_bytes(_NONCE_BYTES)
    key = hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=2**15,
        r=8,
        p=1,
        dklen=32,
        maxmem=128 * 1024 * 1024,
    )
    encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    with source.open("rb") as plain, destination.open("xb") as encrypted:
        encrypted.write(_MAGIC + salt + nonce)
        while chunk := plain.read(_CHUNK):
            encrypted.write(encryptor.update(chunk))
        encrypted.write(encryptor.finalize())
        encrypted.write(encryptor.tag)


def decrypt_file(source: Path, destination: Path, passphrase: str) -> None:
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError:
        raise RuntimeError("encrypted backups require the backup dependency extra") from None
    header_size = len(_MAGIC) + _SALT_BYTES + _NONCE_BYTES
    total_size = source.stat().st_size
    if total_size <= header_size + _TAG_BYTES:
        raise ValueError("encrypted backup is truncated")
    with source.open("rb") as encrypted:
        if encrypted.read(len(_MAGIC)) != _MAGIC:
            raise ValueError("not an encrypted Identity Media Studio backup")
        salt = encrypted.read(_SALT_BYTES)
        nonce = encrypted.read(_NONCE_BYTES)
        encrypted.seek(-_TAG_BYTES, os.SEEK_END)
        tag = encrypted.read(_TAG_BYTES)
        ciphertext_bytes = total_size - header_size - _TAG_BYTES
        encrypted.seek(header_size)
        key = hashlib.scrypt(
            passphrase.encode("utf-8"),
            salt=salt,
            n=2**15,
            r=8,
            p=1,
            dklen=32,
            maxmem=128 * 1024 * 1024,
        )
        decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
        remaining = ciphertext_bytes
        with destination.open("xb") as plain:
            while remaining:
                chunk = encrypted.read(min(_CHUNK, remaining))
                if not chunk:
                    raise ValueError("encrypted backup is truncated")
                remaining -= len(chunk)
                plain.write(decryptor.update(chunk))
            plain.write(decryptor.finalize())


def _archive_member(asset: Asset) -> str:
    suffix = Path(asset.uri.split("?", 1)[0]).suffix
    return f"assets/{asset.sha256}{suffix}"


async def create_backup(
    session: AsyncSession,
    storage: Storage,
    *,
    database_url: str,
    destination: Path,
    passphrase: str | None = None,
) -> dict:
    """Create a coordinated full-workspace backup without overwriting a destination."""
    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError(destination)
    assets = list(
        (await session.execute(sa.select(Asset).order_by(Asset.created_at, Asset.id))).scalars()
    )
    version = await session.scalar(sa.text("SELECT version_num FROM alembic_version"))
    unique_assets: dict[str, Asset] = {}
    for asset in assets:
        unique_assets.setdefault(asset.uri, asset)

    with tempfile.TemporaryDirectory(prefix="studio-backup-") as temporary:
        staging = Path(temporary)
        database_dump = staging / "database.dump"
        _run_database_dump(database_url, database_dump)
        manifest = {
            "format": "identity-media-studio-backup/v1",
            "created_at": datetime.now(UTC).isoformat(),
            "schema_revision": version,
            "storage_backend": storage.backend,
            "asset_record_count": len(assets),
            "object_count": len(unique_assets),
            "objects": [],
        }
        archive_path = staging / "backup.tar.gz"
        with tarfile.open(archive_path, "w:gz") as archive:
            archive.add(database_dump, arcname="database.dump")
            for asset in unique_assets.values():
                source = storage.path_for(asset.uri)
                digest = _sha256(source)
                if digest != asset.sha256 or source.stat().st_size != asset.size_bytes:
                    raise RuntimeError(f"asset failed backup verification: {asset.uri}")
                member = _archive_member(asset)
                archive.add(source, arcname=member)
                manifest["objects"].append(
                    {
                        "uri": asset.uri,
                        "sha256": asset.sha256,
                        "size_bytes": asset.size_bytes,
                        "member": member,
                    }
                )
            manifest_path = staging / "manifest.json"
            manifest_path.write_text(
                json.dumps(manifest, indent=2, sort_keys=True),
                "utf-8",
            )
            archive.add(manifest_path, arcname="manifest.json")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if passphrase is None:
            archive_path.replace(destination)
        else:
            encrypt_file(archive_path, destination, passphrase)
    return manifest


@contextmanager
def opened_archive(
    source: Path,
    *,
    passphrase: str | None = None,
) -> Iterator[Path]:
    source = source.resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    with tempfile.TemporaryDirectory(prefix="studio-backup-open-") as temporary:
        with source.open("rb") as backup_file:
            encrypted = backup_file.read(len(_MAGIC)) == _MAGIC
        if encrypted:
            if passphrase is None:
                raise ValueError("backup is encrypted; provide a passphrase")
            archive = Path(temporary) / "decrypted.tar.gz"
            decrypt_file(source, archive, passphrase)
            yield archive
        else:
            yield source


def _safe_extract(archive: tarfile.TarFile, destination: Path) -> None:
    root = destination.resolve()
    for member in archive.getmembers():
        if not (member.isfile() or member.isdir()):
            raise ValueError(f"unsupported backup member type: {member.name}")
        target = (destination / member.name).resolve()
        if not target.is_relative_to(root):
            raise ValueError(f"unsafe backup member: {member.name}")
    archive.extractall(destination, filter="data")


def inspect_backup(source: Path, *, passphrase: str | None = None) -> dict:
    with (
        opened_archive(source, passphrase=passphrase) as archive_path,
        tarfile.open(archive_path, "r:gz") as archive,
    ):
        member = archive.extractfile("manifest.json")
        if member is None:
            raise ValueError("backup has no manifest")
        return json.load(member)


def verify_backup(source: Path, *, passphrase: str | None = None) -> dict:
    with (
        opened_archive(source, passphrase=passphrase) as archive_path,
        tempfile.TemporaryDirectory(prefix="studio-backup-verify-") as temporary,
    ):
        destination = Path(temporary)
        with tarfile.open(archive_path, "r:gz") as archive:
            _safe_extract(archive, destination)
        manifest = json.loads((destination / "manifest.json").read_text("utf-8"))
        checked = 0
        for item in manifest["objects"]:
            path = destination / item["member"]
            if path.stat().st_size != item["size_bytes"]:
                raise ValueError(f"backup object size mismatch: {item['uri']}")
            digest = _sha256(path)
            if digest != item["sha256"]:
                raise ValueError(f"backup object digest mismatch: {item['uri']}")
            checked += 1
        if not (destination / "database.dump").is_file():
            raise ValueError("backup has no database dump")
        return {
            "format": manifest["format"],
            "schema_revision": manifest["schema_revision"],
            "verified_objects": checked,
            "status": "verified",
        }


def restore_backup(
    source: Path,
    storage: Storage,
    *,
    database_url: str,
    passphrase: str | None = None,
) -> dict:
    verification = verify_backup(source, passphrase=passphrase)
    with (
        opened_archive(source, passphrase=passphrase) as archive_path,
        tempfile.TemporaryDirectory(prefix="studio-backup-restore-") as temporary,
    ):
        destination = Path(temporary)
        with tarfile.open(archive_path, "r:gz") as archive:
            _safe_extract(archive, destination)
        manifest = json.loads((destination / "manifest.json").read_text("utf-8"))
        if manifest["storage_backend"] != storage.backend:
            raise ValueError(
                "restore backend differs from the backup; use the documented "
                "storage migration procedure first"
            )
        _run_database_restore(database_url, destination / "database.dump")
        for item in manifest["objects"]:
            member = destination / item["member"]
            extension = Path(item["member"]).suffix.lstrip(".") or "bin"
            uri, digest, size = storage.put_file(
                member,
                extension,
                known_sha256=item["sha256"],
            )
            if uri != item["uri"] or digest != item["sha256"] or size != item["size_bytes"]:
                raise RuntimeError(f"restored object identity mismatch: {item['uri']}")
    return verification | {"status": "restored"}
