"""Content-addressed storage protocol shared by local and object backends."""

from pathlib import Path
from typing import Protocol


class Storage(Protocol):
    backend: str
    encrypted: bool
    encryption_key_id: str | None
    tmp: Path

    def check_ready(self) -> None:
        """Raise when the configured storage backend cannot serve new work."""
        ...

    def put_file(
        self, source: Path, ext: str, *, known_sha256: str | None = None
    ) -> tuple[str, str, int]:
        """Store a file by content hash. Returns (uri, sha256, size_bytes)."""
        ...

    def path_for(self, uri: str) -> Path:
        """Local filesystem path for a stored uri (streaming/processing)."""
        ...

    def exists(self, uri: str) -> bool: ...

    def size(self, uri: str) -> int:
        """Return the stored object's byte size without materializing it when possible."""
        ...

    def delete(self, uri: str) -> None: ...

    def verify(self, uri: str, expected_sha256: str) -> bool:
        """Verify content availability and digest."""
        ...

    def iter_uris(self) -> list[str]:
        """List content objects owned by this backend for integrity/GC tooling."""
        ...

    def quarantine(self, uri: str, quarantine_id: str) -> str:
        """Move an object out of the live namespace and return its quarantine URI."""
        ...

    def restore(self, quarantined_uri: str, original_uri: str) -> None:
        """Restore a quarantined object to its exact original URI."""
        ...

    def delete_quarantined(self, quarantined_uri: str) -> None:
        """Permanently delete an object from quarantine."""
        ...
