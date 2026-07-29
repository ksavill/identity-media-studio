"""Create, inspect, verify, and explicitly restore coordinated Studio backups."""

import argparse
import asyncio
import contextlib
import json
import os
from pathlib import Path

from studio.core.config import get_settings
from studio.db.session import build_engine, build_session_factory
from studio.services import backup
from studio.storage import build_storage

_PASSPHRASE_ENV = "STUDIO_BACKUP_PASSPHRASE"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create")
    create.add_argument("destination", type=Path)
    create.add_argument(
        "--encrypt",
        action="store_true",
        dest="encrypt",
        help=argparse.SUPPRESS,
    )
    create.add_argument(
        "--no-encrypt",
        action="store_false",
        dest="encrypt",
        help="explicitly create a plaintext backup (not recommended)",
    )
    create.set_defaults(encrypt=True)

    for name in ("inspect", "verify"):
        command = commands.add_parser(name)
        command.add_argument("source", type=Path)
        command.add_argument(
            "--encrypted",
            action="store_true",
            help=f"read the passphrase from {_PASSPHRASE_ENV}",
        )

    restore = commands.add_parser("restore")
    restore.add_argument("source", type=Path)
    restore.add_argument("--encrypted", action="store_true")
    restore.add_argument(
        "--confirm-restore",
        choices=["replace-database-and-assets"],
        required=True,
        help="required acknowledgement that the target database will be replaced",
    )
    return parser


def _passphrase(required: bool) -> str | None:
    if not required:
        return None
    value = os.environ.get(_PASSPHRASE_ENV)
    if not value:
        raise SystemExit(f"{_PASSPHRASE_ENV} is required")
    return value


async def _create(destination: Path, encrypted: bool) -> dict:
    settings = get_settings()
    engine = build_engine()
    factory = build_session_factory(engine)
    try:
        async with factory() as session:
            try:
                result = await backup.create_backup(
                    session,
                    build_storage(settings),
                    database_url=settings.database_url,
                    destination=destination,
                    passphrase=_passphrase(encrypted),
                )
            except Exception as exc:
                await session.rollback()
                with contextlib.suppress(Exception):
                    await backup.record_backup_outcome(
                        session,
                        status="failed",
                        destination=destination,
                        encrypted=encrypted,
                        error=f"{type(exc).__name__}: {exc}",
                    )
                raise
            tracking = "recorded"
            try:
                await backup.record_backup_outcome(
                    session,
                    status="succeeded",
                    destination=destination,
                    encrypted=encrypted,
                    manifest=result,
                    archive_bytes=destination.stat().st_size,
                )
            except Exception:
                tracking = "unavailable"
            return result | {"operations_tracking": tracking}
    finally:
        await engine.dispose()


def main() -> None:
    args = _parser().parse_args()
    if args.command == "create":
        result = asyncio.run(_create(args.destination, args.encrypt))
    elif args.command == "inspect":
        result = backup.inspect_backup(
            args.source,
            passphrase=_passphrase(args.encrypted),
        )
    elif args.command == "verify":
        result = backup.verify_backup(
            args.source,
            passphrase=_passphrase(args.encrypted),
        )
    else:
        settings = get_settings()
        result = backup.restore_backup(
            args.source,
            build_storage(settings),
            database_url=settings.database_url,
            passphrase=_passphrase(args.encrypted),
        )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
