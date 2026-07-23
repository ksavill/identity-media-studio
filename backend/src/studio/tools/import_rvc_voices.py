"""Bulk-upload pre-trained RVC voice models as Studio-owned profiles.

This optional administration command uses the same validation and content-addressed
storage path as the web upload. Supplied directories are command inputs, never persisted
runtime roots.

Usage:
  uv run python -m studio.tools.import_rvc_voices <weights_dir> [--logs <logs_dir>]
      [--consent self|written_consent|owned_content] [--by <name>]
"""

import argparse
import asyncio
from pathlib import Path

from studio.core.config import get_settings
from studio.core.logging import configure_logging, get_logger
from studio.db.models import ConsentType
from studio.db.session import build_engine, build_session_factory
from studio.services import rvc_models
from studio.storage import LocalStorage

log = get_logger("studio.import_rvc")


def _find_index(name: str, weights_dir: Path, logs_dir: Path | None) -> Path | None:
    candidates: list[Path] = []
    for base in filter(None, (logs_dir, weights_dir, weights_dir.parent)):
        candidates += list(base.glob(f"**/*{name}*.index"))
        candidates += list((base / name).glob("*.index")) if (base / name).is_dir() else []
    # Prefer "added_" indexes (RVC's inference index) and the largest file.
    candidates = [c for c in candidates if c.is_file()]
    if not candidates:
        return None
    return sorted(candidates, key=lambda p: ("added" not in p.name, -p.stat().st_size))[0]


async def _import(weights_dir: Path, logs_dir: Path | None, consent: ConsentType, by: str) -> None:
    settings = get_settings()
    storage = LocalStorage(settings.data_dir)
    factory = build_session_factory(build_engine())

    pths = sorted(weights_dir.glob("*.pth"))
    if not pths:
        log.warning("no .pth files found", dir=str(weights_dir))
        return

    async with factory() as session:
        imported = 0
        for pth in pths:
            name = pth.stem
            index = _find_index(name, weights_dir, logs_dir)
            try:
                await rvc_models.import_uploaded_model(
                    session,
                    storage,
                    model_path=pth,
                    model_filename=pth.name,
                    index_path=index,
                    index_filename=index.name if index is not None else None,
                    profile_name=name,
                    description="Bulk-uploaded RVC voice",
                    consent_type=consent,
                    consent_reference=f"pre-existing model ({pth.name})",
                    attested_by=by,
                    actor=by,
                )
            except FileExistsError:
                log.info("skip (exists)", name=name)
                continue
            imported += 1
            log.info("imported", name=name, index=bool(index is not None))
        log.info("done", imported=imported)


def main() -> None:
    configure_logging()
    ap = argparse.ArgumentParser()
    ap.add_argument("weights_dir", type=Path)
    ap.add_argument("--logs", type=Path, default=None)
    ap.add_argument("--consent", default="owned_content")
    ap.add_argument("--by", default="local-import")
    args = ap.parse_args()
    asyncio.run(
        _import(args.weights_dir, args.logs, ConsentType(args.consent), args.by)
    )


if __name__ == "__main__":
    main()
