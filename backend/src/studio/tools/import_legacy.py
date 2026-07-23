"""Import V2 filesystem projects or a V3 database into Studio V4."""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from dataclasses import asdict
from pathlib import Path

from studio.core.config import get_settings
from studio.db.session import build_engine, build_session_factory
from studio.services.legacy_import import import_v2_projects, import_v3_database
from studio.storage import LocalStorage


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="version", required=True)
    v2 = subparsers.add_parser("v2", help="import V2's projects directory")
    v2.add_argument("projects_root", type=Path)
    v3 = subparsers.add_parser("v3", help="import V3 recordings from its Postgres database")
    v3.add_argument("source_database_url", help="V3 postgresql+asyncpg:// URL")
    v3.add_argument("--storage-root", type=Path, help="base for relative legacy storage paths")
    v3.add_argument("--tenant-id", type=uuid.UUID, help="only import one V3 tenant")
    return parser


async def _run(args: argparse.Namespace) -> None:
    settings = get_settings()
    if args.version == "v3" and args.source_database_url == settings.database_url:
        raise SystemExit("source and V4 target database URLs must differ")
    engine = build_engine()
    factory = build_session_factory(engine)
    storage = LocalStorage(settings.data_dir)
    try:
        async with factory() as session:
            if args.version == "v2":
                stats = await import_v2_projects(session, storage, args.projects_root)
            else:
                stats = await import_v3_database(
                    session,
                    storage,
                    args.source_database_url,
                    storage_root=args.storage_root,
                    tenant_id=args.tenant_id,
                )
        print(json.dumps(asdict(stats), indent=2))
    finally:
        await engine.dispose()


def main() -> None:
    asyncio.run(_run(_parser().parse_args()))


if __name__ == "__main__":
    main()
