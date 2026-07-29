"""Verify the release capability ledger against repository and registry evidence."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from studio.engines.base import EngineTask
from studio.engines.registry import build_default_registry

ALLOWED_STATUSES = {"production", "beta", "partial", "unavailable"}
REQUIRED_CAPABILITIES = {
    "speaker_diarization",
    "diarized_transcript_export",
    "speaker_audio_export",
    "native_rvc",
    "realtime_voice_conversion",
    "realtime_voice_conversation",
    "photo_face_detection",
    "video_face_tracking",
    "face_track_export",
    "face_replacement",
    "full_body_masks",
}


class CapabilityLedgerError(ValueError):
    """The checked-in capability ledger is incomplete or contradicts production code."""


def _load(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CapabilityLedgerError(f"capability ledger is missing: {path}") from None
    except json.JSONDecodeError as exc:
        raise CapabilityLedgerError(
            f"capability ledger is invalid JSON at line {exc.lineno}: {exc.msg}"
        ) from None
    if not isinstance(value, dict):
        raise CapabilityLedgerError("capability ledger root must be an object")
    return value


def verify(root: Path) -> list[str]:
    root = root.resolve()
    ledger_path = root / "docs" / "capabilities.json"
    ledger = _load(ledger_path)
    if ledger.get("schema_version") != 1:
        raise CapabilityLedgerError("capability ledger schema_version must be 1")
    rows = ledger.get("capabilities")
    if not isinstance(rows, list):
        raise CapabilityLedgerError("capabilities must be an array")

    registry = build_default_registry()
    seen: set[str] = set()
    messages: list[str] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise CapabilityLedgerError(f"capability row {index} must be an object")
        capability_id = str(row.get("id") or "").strip()
        if not capability_id:
            raise CapabilityLedgerError(f"capability row {index} has no id")
        if capability_id in seen:
            raise CapabilityLedgerError(f"duplicate capability id: {capability_id}")
        seen.add(capability_id)

        status = str(row.get("status") or "")
        if status not in ALLOWED_STATUSES:
            raise CapabilityLedgerError(
                f"{capability_id}: status must be one of {sorted(ALLOWED_STATUSES)}"
            )
        evidence = row.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise CapabilityLedgerError(f"{capability_id}: evidence must be a non-empty array")
        for relative in evidence:
            if not isinstance(relative, str) or not relative.strip():
                raise CapabilityLedgerError(f"{capability_id}: evidence paths must be strings")
            path = (root / relative).resolve()
            if root not in path.parents:
                raise CapabilityLedgerError(
                    f"{capability_id}: evidence escapes repository root: {relative}"
                )
            if not path.is_file():
                raise CapabilityLedgerError(
                    f"{capability_id}: evidence path does not exist: {relative}"
                )

        task_name = row.get("registry_task")
        if task_name is not None:
            try:
                task = EngineTask(str(task_name))
            except ValueError:
                raise CapabilityLedgerError(
                    f"{capability_id}: unknown registry task {task_name!r}"
                ) from None
            implementations = registry.for_task(task)
            if status == "unavailable" and implementations:
                names = ", ".join(engine.id for engine in implementations)
                raise CapabilityLedgerError(
                    f"{capability_id}: marked unavailable but production registry has {names}"
                )
            if status != "unavailable" and not implementations:
                raise CapabilityLedgerError(
                    f"{capability_id}: marked {status} but production registry has no "
                    f"{task.value} implementation"
                )
        messages.append(f"{capability_id}: {status}")

    missing = REQUIRED_CAPABILITIES - seen
    if missing:
        raise CapabilityLedgerError(
            f"capability ledger is missing required rows: {', '.join(sorted(missing))}"
        )
    return messages


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        messages = verify(args.root)
    except CapabilityLedgerError as exc:
        raise SystemExit(f"capability verification failed: {exc}") from None
    print(f"verified {len(messages)} capability rows")
    for message in messages:
        print(f"- {message}")


if __name__ == "__main__":
    main()
