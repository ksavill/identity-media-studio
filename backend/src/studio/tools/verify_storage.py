"""Run a non-destructive write/read/quarantine contract against configured storage."""

import json
import secrets
import tempfile
import uuid
from pathlib import Path

from studio.core.config import get_settings
from studio.storage import Storage, build_storage


def verify_backend(storage: Storage, work_dir: Path) -> dict:
    payload = secrets.token_bytes(4096)
    source = work_dir / "storage-contract.bin"
    source.write_bytes(payload)
    uri = ""
    quarantined_uri = ""
    try:
        uri, digest, size = storage.put_file(source, "bin")
        if size != len(payload) or not storage.verify(uri, digest):
            raise RuntimeError("stored object failed size or digest verification")
        if storage.path_for(uri).read_bytes() != payload:
            raise RuntimeError("stored object did not round-trip exactly")
        quarantine_id = uuid.uuid4().hex
        quarantined_uri = storage.quarantine(uri, quarantine_id)
        if storage.exists(uri):
            raise RuntimeError("object remained live after quarantine")
        storage.restore(quarantined_uri, uri)
        quarantined_uri = ""
        if not storage.verify(uri, digest):
            raise RuntimeError("restored object failed digest verification")
        return {
            "backend": storage.backend,
            "status": "verified",
            "sha256": digest,
            "size_bytes": size,
        }
    finally:
        if quarantined_uri:
            storage.delete_quarantined(quarantined_uri)
        elif uri:
            storage.delete(uri)


def main() -> None:
    storage = build_storage(get_settings())
    with tempfile.TemporaryDirectory(prefix="studio-storage-contract-") as temporary:
        result = verify_backend(storage, Path(temporary))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
