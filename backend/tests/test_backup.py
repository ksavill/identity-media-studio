import hashlib
import io
import json
import tarfile

import pytest

from studio.services import backup
from studio.tools import backup as backup_cli


def test_backup_cli_encrypts_by_default_and_requires_explicit_plaintext_opt_out():
    parser = backup_cli._parser()
    assert parser.parse_args(["create", "archive.backup"]).encrypt is True
    assert (
        parser.parse_args(["create", "archive.backup", "--no-encrypt"]).encrypt
        is False
    )


def test_encrypted_backup_roundtrip_and_wrong_passphrase(tmp_path):
    pytest.importorskip("cryptography")
    from cryptography.exceptions import InvalidTag

    source = tmp_path / "source.tar.gz"
    source.write_bytes((b"backup payload" * 100_000) + b"end")
    encrypted = tmp_path / "source.imsbackup"
    decrypted = tmp_path / "decrypted.tar.gz"

    backup.encrypt_file(source, encrypted, "a sufficiently long test passphrase")
    assert encrypted.read_bytes()[: len(backup._MAGIC)] == backup._MAGIC
    assert source.read_bytes() not in encrypted.read_bytes()
    backup.decrypt_file(
        encrypted,
        decrypted,
        "a sufficiently long test passphrase",
    )
    assert decrypted.read_bytes() == source.read_bytes()

    wrong = tmp_path / "wrong.tar.gz"
    with pytest.raises(InvalidTag):
        backup.decrypt_file(encrypted, wrong, "this passphrase is definitely wrong")


def test_backup_manifest_inspection_and_object_verification(tmp_path):
    payload = b"content addressed object"
    digest = hashlib.sha256(payload).hexdigest()
    manifest = {
        "format": "identity-media-studio-backup/v1",
        "schema_revision": "revision-test",
        "storage_backend": "local",
        "objects": [
            {
                "uri": f"local://{digest}.bin",
                "sha256": digest,
                "size_bytes": len(payload),
                "member": f"assets/{digest}.bin",
            }
        ],
    }
    archive_path = tmp_path / "backup.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        manifest_bytes = json.dumps(manifest).encode()
        manifest_info = tarfile.TarInfo("manifest.json")
        manifest_info.size = len(manifest_bytes)
        archive.addfile(manifest_info, io.BytesIO(manifest_bytes))
        db_info = tarfile.TarInfo("database.dump")
        db_info.size = 2
        archive.addfile(db_info, io.BytesIO(b"db"))
        object_info = tarfile.TarInfo(f"assets/{digest}.bin")
        object_info.size = len(payload)
        archive.addfile(object_info, io.BytesIO(payload))

    assert backup.inspect_backup(archive_path)["schema_revision"] == "revision-test"
    assert backup.verify_backup(archive_path) == {
        "format": "identity-media-studio-backup/v1",
        "schema_revision": "revision-test",
        "verified_objects": 1,
        "status": "verified",
    }


def test_postgres_backup_arguments_do_not_expose_password():
    args, environment = backup._postgres_args(
        "postgresql+asyncpg://studio:secret@example.test:5432/media"
    )
    assert args == [
        "--host",
        "example.test",
        "--port",
        "5432",
        "--username",
        "studio",
        "--dbname",
        "media",
    ]
    assert environment["PGPASSWORD"] == "secret"
    assert "secret" not in " ".join(args)
