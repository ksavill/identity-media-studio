"""Bulk or watched-folder media ingestion through Studio's normal lineage path."""

import argparse
import asyncio
import json
import uuid
from pathlib import Path

from studio.core.config import get_settings
from studio.db.models import PrivacyMode
from studio.db.session import build_engine, build_session_factory
from studio.services import media_import
from studio.storage import build_storage


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_id", type=uuid.UUID)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--no-recursive", action="store_true")
    parser.add_argument("--no-sidecars", action="store_true")
    parser.add_argument("--discard-video", action="store_true")
    parser.add_argument(
        "--privacy-mode",
        choices=[mode.value for mode in PrivacyMode],
        default=PrivacyMode.PRESERVE.value,
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval", type=float, default=5.0)
    return parser


async def _import_once(args, factory, storage, settings, seen: set[Path]) -> int:
    files = media_import.discover_files(
        args.folder,
        recursive=not args.no_recursive,
    )
    imported = 0
    for path in files:
        resolved = path.resolve()
        if resolved in seen:
            continue
        if args.dry_run:
            print(
                json.dumps(
                    {
                        "path": str(path),
                        "status": "would_import",
                        "sidecars": [str(item) for item in media_import.discover_sidecars(path)],
                    }
                )
            )
            seen.add(resolved)
            continue
        try:
            async with factory() as session:
                _media, result = await media_import.import_media_path(
                    session,
                    storage,
                    project_id=args.project_id,
                    path=path,
                    actor="cli:bulk-ingest",
                    settings=settings,
                    privacy_mode=PrivacyMode(args.privacy_mode),
                    keep_video=not args.discard_video,
                    include_sidecars=not args.no_sidecars,
                )
            imported += result["status"] == "imported"
        except Exception as exc:
            result = {
                "path": str(path),
                "status": "failed",
                "error_type": type(exc).__name__,
                "error": str(exc),
                "remediation": (
                    "Verify format support, scanner availability, quota, and "
                    "filesystem permissions, then rerun the importer."
                ),
            }
        print(json.dumps(result))
        seen.add(resolved)
    return imported


async def _run(args) -> None:
    args.folder = args.folder.resolve()
    if not args.folder.is_dir():
        raise SystemExit(f"folder does not exist: {args.folder}")
    if args.interval < 1:
        raise SystemExit("--interval must be at least one second")
    settings = get_settings()
    engine = build_engine()
    factory = build_session_factory(engine)
    storage = build_storage(settings)
    seen: set[Path] = set()
    total = 0
    try:
        while True:
            total += await _import_once(args, factory, storage, settings, seen)
            if not args.watch:
                break
            await asyncio.sleep(args.interval)
    finally:
        await engine.dispose()
    print(json.dumps({"status": "complete", "imported": total}))


def main() -> None:
    with asyncio.Runner() as runner:
        runner.run(_run(_parser().parse_args()))


if __name__ == "__main__":
    main()
