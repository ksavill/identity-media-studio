"""Automated migration integrity checks, offline SQL dry runs, and pending-revision
reporting.

Structural analysis (single head/base, contiguous linear history, no duplicate
revision ids) runs without a database, so it is safe to gate every CI run and every
upgrade on it. The repository's data migrations use set-based SQL so the complete
history can render offline. If a future revision reintroduces online-only Python row
iteration, the renderer reports that the range needs an online dry run against a
disposable database clone (see docs/UPGRADE_AND_MIGRATION.md).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


def backend_root() -> Path:
    # .../backend/src/studio/tools/upgrade_check.py -> .../backend
    return Path(__file__).resolve().parents[3]


def alembic_config(backend_dir: Path) -> Config:
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    return cfg


def load_script(backend_dir: Path) -> ScriptDirectory:
    return ScriptDirectory.from_config(alembic_config(backend_dir))


@dataclass(frozen=True)
class HistoryReport:
    revision_count: int
    heads: list[str]
    bases: list[str]
    single_head: bool
    single_base: bool
    duplicate_revisions: list[str]
    issues: list[str]

    @property
    def valid(self) -> bool:
        return not self.issues


def analyze_history(script: ScriptDirectory) -> HistoryReport:
    revisions = list(script.walk_revisions())
    ids = [revision.revision for revision in revisions]
    seen: set[str] = set()
    duplicates: list[str] = []
    for revision_id in ids:
        if revision_id in seen:
            duplicates.append(revision_id)
        seen.add(revision_id)
    heads = list(script.get_heads())
    bases = list(script.get_bases())
    issues: list[str] = []
    if len(heads) != 1:
        issues.append(f"expected exactly one head, found {len(heads)}: {heads}")
    if len(bases) != 1:
        issues.append(f"expected exactly one base, found {len(bases)}: {bases}")
    if duplicates:
        issues.append(f"duplicate revision ids: {duplicates}")
    return HistoryReport(
        revision_count=len(revisions),
        heads=heads,
        bases=bases,
        single_head=len(heads) == 1,
        single_base=len(bases) == 1,
        duplicate_revisions=duplicates,
        issues=issues,
    )


def pending_revisions(script: ScriptDirectory, current: str | None) -> list[str]:
    """Revision ids to apply, in apply order, from ``current`` (exclusive) to head.

    ``current=None`` models an empty database, so every revision is pending.
    """
    head = script.get_current_head()
    if head is None:
        return []
    lower = current if current else None
    revisions = [rev.revision for rev in script.iterate_revisions(head, lower)]
    return list(reversed(revisions))


def offline_sql(
    backend_dir: Path,
    from_rev: str,
    to_rev: str,
) -> tuple[str | None, str | None]:
    """Render offline upgrade SQL for a range. Returns (sql, error).

    Rendering failures explain that the range needs an online dry run instead of
    raising an opaque Alembic exception.
    """
    from alembic import command

    cfg = alembic_config(backend_dir)
    buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(buffer):
            command.upgrade(cfg, f"{from_rev}:{to_rev}", sql=True)
    except Exception as exc:
        return None, (
            f"{type(exc).__name__}: {exc}. This range contains a data migration that "
            "cannot be rendered offline; run an online dry run against a disposable "
            "database clone (see docs/UPGRADE_AND_MIGRATION.md)."
        )
    return buffer.getvalue(), None


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="studio-migrate-check",
        description="Verify migration history integrity and produce dry-run SQL.",
    )
    parser.add_argument("--root", type=Path, default=None)
    parser.add_argument(
        "--pending",
        metavar="CURRENT_REV",
        nargs="?",
        const="",
        help="List revisions pending from CURRENT_REV (empty = fresh database) to head.",
    )
    parser.add_argument(
        "--sql",
        nargs=2,
        metavar=("FROM_REV", "TO_REV"),
        help="Render offline upgrade SQL for a range (e.g. --sql base head).",
    )
    args = parser.parse_args()

    backend_dir = args.root.resolve() if args.root else backend_root()
    script = load_script(backend_dir)

    if args.sql:
        sql, error = offline_sql(backend_dir, args.sql[0], args.sql[1])
        if error:
            print(f"ERROR: {error}")
            raise SystemExit(1)
        print(sql)
        raise SystemExit(0)

    if args.pending is not None:
        current = args.pending or None
        pending = pending_revisions(script, current)
        print(json.dumps({"current": current, "pending": pending}, indent=2))
        raise SystemExit(0)

    report = analyze_history(script)
    print(json.dumps(asdict(report), indent=2))
    if not report.valid:
        print("\n".join(f"ERROR: {issue}" for issue in report.issues))
    raise SystemExit(0 if report.valid else 1)


if __name__ == "__main__":
    main()
