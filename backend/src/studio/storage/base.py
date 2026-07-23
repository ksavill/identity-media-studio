"""Storage protocol (ADR-5). LocalStorage is the only v1 implementation — by design."""

from pathlib import Path
from typing import Protocol


class Storage(Protocol):
    def put_file(
        self, source: Path, ext: str, *, known_sha256: str | None = None
    ) -> tuple[str, str, int]:
        """Store a file by content hash. Returns (uri, sha256, size_bytes)."""
        ...

    def path_for(self, uri: str) -> Path:
        """Local filesystem path for a stored uri (streaming/processing)."""
        ...

    def exists(self, uri: str) -> bool: ...

    def delete(self, uri: str) -> None: ...
