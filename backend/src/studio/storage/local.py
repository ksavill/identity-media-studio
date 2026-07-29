"""Content-addressed local storage (ADR-2/ADR-5).

Files live at data/store/<sha256[:2]>/<sha256><ext>. User-supplied strings never
become filesystem paths (V2's path-traversal lesson): callers hold opaque `local://`
URIs and only this module maps them to paths, after validating the hash format.
"""

import hashlib
import os
import re
import shutil
import uuid
from pathlib import Path

_URI_RE = re.compile(r"^local://([0-9a-f]{64})(\.[A-Za-z0-9]{1,10})?$")
_QUARANTINE_URI_RE = re.compile(
    r"^local-quarantine://([0-9a-f]{32})/([0-9a-f]{64})(\.[A-Za-z0-9]{1,10})?$"
)
_CHUNK = 1024 * 1024


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            h.update(chunk)
    return h.hexdigest()


class LocalStorage:
    backend = "local"
    encrypted = False
    encryption_key_id = None

    def __init__(self, data_dir: Path):
        self.root = Path(data_dir) / "store"
        self.tmp = Path(data_dir) / "tmp"
        self.quarantine_root = Path(data_dir) / "quarantine"
        self.root.mkdir(parents=True, exist_ok=True)
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.quarantine_root.mkdir(parents=True, exist_ok=True)

    def check_ready(self) -> None:
        for path in (self.root, self.tmp, self.quarantine_root):
            if not path.is_dir() or not os.access(path, os.R_OK | os.W_OK):
                raise RuntimeError(f"local storage path is unavailable: {path}")

    def put_file(
        self, source: Path, ext: str, *, known_sha256: str | None = None
    ) -> tuple[str, str, int]:
        ext = ext if ext.startswith(".") else f".{ext}"
        if not re.fullmatch(r"\.[A-Za-z0-9]{1,10}", ext):
            raise ValueError(f"invalid extension: {ext!r}")
        if known_sha256 is not None and not re.fullmatch(r"[0-9a-f]{64}", known_sha256):
            raise ValueError("known_sha256 must be a lowercase SHA-256 digest")
        digest = known_sha256 or sha256_file(source)
        size = source.stat().st_size
        dest = self.root / digest[:2] / f"{digest}{ext}"
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp_dest = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.part")
            try:
                try:
                    # Upload staging and the content store normally share a volume.
                    # A hard link makes finalization atomic without copying gigabytes.
                    os.link(source, tmp_dest)
                except OSError:
                    shutil.copyfile(source, tmp_dest)
                tmp_dest.replace(dest)
            finally:
                tmp_dest.unlink(missing_ok=True)
        return f"local://{digest}{ext}", digest, size

    def _parse(self, uri: str) -> Path:
        m = _URI_RE.match(uri)
        if not m:
            raise ValueError(f"invalid storage uri: {uri!r}")
        digest, ext = m.group(1), m.group(2) or ""
        return self.root / digest[:2] / f"{digest}{ext}"

    def path_for(self, uri: str) -> Path:
        path = self._parse(uri)
        if not path.exists():
            raise FileNotFoundError(uri)
        return path

    def exists(self, uri: str) -> bool:
        return self._parse(uri).exists()

    def size(self, uri: str) -> int:
        return self.path_for(uri).stat().st_size

    def delete(self, uri: str) -> None:
        self._parse(uri).unlink(missing_ok=True)

    def verify(self, uri: str, expected_sha256: str) -> bool:
        path = self._parse(uri)
        return path.is_file() and sha256_file(path) == expected_sha256

    def iter_uris(self) -> list[str]:
        uris: list[str] = []
        for path in self.root.glob("*/*"):
            if not path.is_file():
                continue
            match = re.fullmatch(r"([0-9a-f]{64})(\.[A-Za-z0-9]{1,10})?", path.name)
            if match:
                uris.append(f"local://{path.name}")
        return sorted(uris)

    def _parse_quarantined(self, uri: str) -> tuple[Path, str, str]:
        match = _QUARANTINE_URI_RE.match(uri)
        if not match:
            raise ValueError(f"invalid quarantine uri: {uri!r}")
        token, digest, ext = match.group(1), match.group(2), match.group(3) or ""
        return self.quarantine_root / token / f"{digest}{ext}", digest, ext

    def quarantine(self, uri: str, quarantine_id: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{32}", quarantine_id):
            raise ValueError("quarantine_id must be a lowercase UUID hex value")
        source = self._parse(uri)
        if not source.exists():
            raise FileNotFoundError(uri)
        target = self.quarantine_root / quarantine_id / source.name
        target.parent.mkdir(parents=True, exist_ok=False)
        source.replace(target)
        return f"local-quarantine://{quarantine_id}/{source.name}"

    def restore(self, quarantined_uri: str, original_uri: str) -> None:
        source, quarantined_digest, quarantined_ext = self._parse_quarantined(quarantined_uri)
        target = self._parse(original_uri)
        match = _URI_RE.match(original_uri)
        assert match is not None
        if (quarantined_digest, quarantined_ext) != (
            match.group(1),
            match.group(2) or "",
        ):
            raise ValueError("quarantine and original URIs identify different content")
        if not source.exists():
            raise FileNotFoundError(quarantined_uri)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if sha256_file(target) != quarantined_digest:
                raise FileExistsError(original_uri)
            source.unlink()
        else:
            source.replace(target)
        source.parent.rmdir()

    def delete_quarantined(self, quarantined_uri: str) -> None:
        path, _, _ = self._parse_quarantined(quarantined_uri)
        if not path.exists():
            raise FileNotFoundError(quarantined_uri)
        path.unlink()
        path.parent.rmdir()
