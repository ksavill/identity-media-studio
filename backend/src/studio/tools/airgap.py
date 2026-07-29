"""Create, verify, and install integrity-bound offline dependency/model bundles."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

MANIFEST_NAME = "airgap-manifest.json"
MANIFEST_FORMAT = "identity-media-studio-airgap-v1"
CONTENT_ROOTS = frozenset({"wheels", "models", "images"})
MAX_FILES = 100_000
BUFFER_SIZE = 1024 * 1024


class BundleError(ValueError):
    """An offline bundle failed structural or integrity validation."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(BUFFER_SIZE), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_relative(value: str) -> PurePosixPath:
    relative = PurePosixPath(value)
    if (
        relative.is_absolute()
        or not relative.parts
        or relative.parts[0] not in CONTENT_ROOTS
        or any(part in {"", ".", ".."} for part in relative.parts)
    ):
        raise BundleError(f"unsafe bundle path: {value!r}")
    return relative


def _bundle_files(root: Path) -> list[Path]:
    if not root.is_dir():
        raise BundleError(f"bundle root is not a directory: {root}")
    files: list[Path] = []
    for content_root in sorted(CONTENT_ROOTS):
        base = root / content_root
        if not base.exists():
            continue
        if base.is_symlink() or not base.is_dir():
            raise BundleError(f"bundle content root must be a real directory: {content_root}")
        for path in base.rglob("*"):
            if path.is_symlink():
                raise BundleError(f"symlinks are not allowed in bundles: {path}")
            if path.is_file():
                files.append(path)
                if len(files) > MAX_FILES:
                    raise BundleError(f"bundle exceeds the {MAX_FILES}-file safety limit")
    return sorted(files, key=lambda path: path.relative_to(root).as_posix())


def create_manifest(root: Path) -> dict[str, Any]:
    root = root.resolve()
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in _bundle_files(root):
        relative = path.relative_to(root).as_posix()
        folded = relative.casefold()
        if folded in seen:
            raise BundleError(f"case-conflicting bundle path: {relative}")
        seen.add(folded)
        entries.append(
            {
                "path": relative,
                "size_bytes": path.stat().st_size,
                "sha256": _sha256(path),
            }
        )
    if not entries:
        raise BundleError("bundle has no files under wheels/, models/, or images/")
    return {
        "format": MANIFEST_FORMAT,
        "files": entries,
    }


def write_manifest(root: Path, *, replace: bool = False) -> Path:
    root = root.resolve()
    destination = root / MANIFEST_NAME
    if destination.exists() and not replace:
        raise BundleError(f"{MANIFEST_NAME} already exists; pass --replace to regenerate it")
    payload = create_manifest(root)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        newline="\n",
        dir=root,
        prefix=f".{MANIFEST_NAME}.",
        delete=False,
    ) as temporary:
        json.dump(payload, temporary, indent=2, sort_keys=True)
        temporary.write("\n")
        temporary_path = Path(temporary.name)
    os.replace(temporary_path, destination)
    return destination


def _load_manifest(root: Path) -> dict[str, Any]:
    manifest_path = root / MANIFEST_NAME
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise BundleError(f"missing regular {MANIFEST_NAME}")
    try:
        payload = json.loads(manifest_path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BundleError(f"cannot read {MANIFEST_NAME}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("format") != MANIFEST_FORMAT:
        raise BundleError("unsupported air-gap manifest format")
    if not isinstance(payload.get("files"), list) or not payload["files"]:
        raise BundleError("air-gap manifest has no files")
    if len(payload["files"]) > MAX_FILES:
        raise BundleError(f"manifest exceeds the {MAX_FILES}-file safety limit")
    return payload


def verify_bundle(root: Path) -> dict[str, Any]:
    root = root.resolve()
    payload = _load_manifest(root)
    expected: set[str] = set()
    expected_folded: set[str] = set()
    for raw in payload["files"]:
        if not isinstance(raw, dict):
            raise BundleError("manifest file record must be an object")
        relative = _safe_relative(raw.get("path") if isinstance(raw.get("path"), str) else "")
        relative_text = relative.as_posix()
        if relative_text in expected or relative_text.casefold() in expected_folded:
            raise BundleError(f"duplicate or case-conflicting manifest path: {relative_text}")
        expected.add(relative_text)
        expected_folded.add(relative_text.casefold())
        size = raw.get("size_bytes")
        digest = raw.get("sha256")
        if not isinstance(size, int) or size < 0:
            raise BundleError(f"invalid size for {relative_text}")
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
        ):
            raise BundleError(f"invalid SHA-256 for {relative_text}")
        source = root.joinpath(*relative.parts)
        if source.is_symlink() or not source.is_file():
            raise BundleError(f"missing regular bundle file: {relative_text}")
        if source.stat().st_size != size:
            raise BundleError(f"size mismatch for {relative_text}")
        if _sha256(source) != digest:
            raise BundleError(f"SHA-256 mismatch for {relative_text}")

    actual = {path.relative_to(root).as_posix() for path in _bundle_files(root)}
    missing = sorted(expected - actual)
    unexpected = sorted(actual - expected)
    if missing:
        raise BundleError(f"bundle is missing manifested files: {', '.join(missing[:5])}")
    if unexpected:
        raise BundleError(f"bundle contains unmanifested files: {', '.join(unexpected[:5])}")
    return payload


def install_models(
    root: Path,
    destination: Path,
    payload: dict[str, Any],
    *,
    replace: bool = False,
) -> tuple[int, int]:
    root = root.resolve()
    destination = destination.resolve()
    installed = 0
    unchanged = 0
    for raw in payload["files"]:
        relative = _safe_relative(raw["path"])
        if relative.parts[0] != "models":
            continue
        model_relative = Path(*relative.parts[1:])
        if not model_relative.parts:
            continue
        source = root.joinpath(*relative.parts)
        target = destination / model_relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if target.is_symlink() or not target.is_file():
                raise BundleError(f"model target is not a regular file: {target}")
            if target.stat().st_size == raw["size_bytes"] and _sha256(target) == raw["sha256"]:
                unchanged += 1
                continue
            if not replace:
                raise BundleError(f"model target differs; pass --replace-models: {target}")
        with tempfile.NamedTemporaryFile(
            "wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            with source.open("rb") as input_file:
                shutil.copyfileobj(input_file, temporary, length=BUFFER_SIZE)
        if (
            temporary_path.stat().st_size != raw["size_bytes"]
            or _sha256(temporary_path) != raw["sha256"]
        ):
            temporary_path.unlink(missing_ok=True)
            raise BundleError(f"copied model failed integrity verification: {model_relative}")
        os.replace(temporary_path, target)
        installed += 1
    return installed, unchanged


def installer_command(
    root: Path,
    *,
    python: Path,
    packages: list[str],
) -> list[str]:
    wheelhouse = root.resolve() / "wheels"
    if not wheelhouse.is_dir() or not any(wheelhouse.glob("*.whl")):
        raise BundleError("verified bundle has no wheels/*.whl dependency wheelhouse")
    uv = shutil.which("uv")
    if uv:
        return [
            uv,
            "pip",
            "install",
            "--python",
            str(python),
            "--offline",
            "--no-index",
            f"--find-links={wheelhouse}",
            *packages,
        ]
    return [
        str(python),
        "-m",
        "pip",
        "install",
        "--no-index",
        f"--find-links={wheelhouse}",
        *packages,
    ]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="studio-airgap",
        description="Integrity-check offline Identity Media Studio dependencies and models.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    manifest = subparsers.add_parser("manifest", help="create the transfer manifest")
    manifest.add_argument("bundle", type=Path)
    manifest.add_argument("--replace", action="store_true")

    verify = subparsers.add_parser("verify", help="verify every manifested bundle byte")
    verify.add_argument("bundle", type=Path)

    install = subparsers.add_parser(
        "install",
        help="verify, then install dependencies and/or model caches without a network",
    )
    install.add_argument("bundle", type=Path)
    install.add_argument("--python", type=Path, default=Path(sys.executable))
    install.add_argument(
        "--package",
        action="append",
        dest="packages",
        default=[],
        help="offline package requirement (repeatable)",
    )
    install.add_argument("--skip-python", action="store_true")
    install.add_argument("--model-root", type=Path)
    install.add_argument("--replace-models", action="store_true")
    install.add_argument("--dry-run", action="store_true")
    return parser


def main() -> None:
    args = _parser().parse_args()
    try:
        if args.command == "manifest":
            destination = write_manifest(args.bundle, replace=args.replace)
            print(f"Wrote {destination}")
            return
        payload = verify_bundle(args.bundle)
        print(f"Verified {len(payload['files'])} files in {args.bundle.resolve()}")
        if args.command == "verify":
            return
        if args.model_root:
            if args.dry_run:
                count = sum(
                    1 for record in payload["files"] if record["path"].startswith("models/")
                )
                print(f"Would install {count} model files into {args.model_root.resolve()}")
            else:
                installed, unchanged = install_models(
                    args.bundle,
                    args.model_root,
                    payload,
                    replace=args.replace_models,
                )
                print(f"Installed {installed} model files; {unchanged} already matched")
        if not args.skip_python:
            packages = args.packages or [
                "studio[engines,object-storage,observability,photo-ai]"
            ]
            command = installer_command(
                args.bundle,
                python=args.python.resolve(),
                packages=packages,
            )
            if args.dry_run:
                print("Would run offline installer:", subprocess.list2cmdline(command))
            else:
                subprocess.run(command, check=True)
    except (BundleError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Air-gap operation failed: {exc}") from exc


if __name__ == "__main__":
    main()
