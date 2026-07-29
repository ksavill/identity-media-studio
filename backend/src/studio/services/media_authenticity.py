"""Conservative metadata-only manipulation indicators for reviewer triage."""

from __future__ import annotations

from pathlib import Path

_EDITING_KEYS = {
    "software",
    "processingsoftware",
    "imagehistory",
    "editstatus",
    "creatortool",
    "documentancestors",
    "derivedfrom",
    "renditionclass",
}
_EDITING_VALUE_MARKERS = {
    "adobe photoshop",
    "adobe lightroom",
    "affinity photo",
    "canva",
    "darktable",
    "gimp",
    "luminar",
    "paint.net",
    "photomator",
    "pixelmator",
    "snapseed",
}
_FORMAT_EXTENSIONS = {
    "JPEG": {".jpg", ".jpeg", ".jpe"},
    "PNG": {".png"},
    "TIFF": {".tif", ".tiff"},
    "WEBP": {".webp"},
    "HEIF": {".heif", ".heic"},
    "AVIF": {".avif"},
    "GIF": {".gif"},
    "BMP": {".bmp"},
}


def _walk(value: object, path: tuple[str, ...] = ()):
    stack = [(path, value, 0)]
    visited = 0
    while stack and visited < 2_000:
        current_path, current, depth = stack.pop()
        visited += 1
        if isinstance(current, dict) and depth < 8:
            children = list(current.items())[:200]
            stack.extend(
                (
                    (*current_path, str(key)),
                    item,
                    depth + 1,
                )
                for key, item in reversed(children)
            )
        elif isinstance(current, list) and depth < 8:
            stack.extend(
                (
                    (*current_path, str(index)),
                    item,
                    depth + 1,
                )
                for index, item in reversed(list(enumerate(current[:100])))
            )
        elif not isinstance(current, dict | list):
            yield current_path, current


def _safe_value(value: object) -> str:
    text = " ".join(str(value).split())
    return text[:160]


def metadata_manipulation_indicators(
    metadata: dict,
    *,
    original_filename: str | None,
) -> dict:
    """Return review evidence, never an authenticity or spoof classification."""
    signals: list[dict] = []
    seen: set[tuple[str, str]] = set()
    substantive_fields = 0
    for path, raw_value in _walk(metadata):
        if raw_value is None or raw_value == "":
            continue
        substantive_fields += 1
        key = path[-1].casefold().replace(":", "").replace("_", "") if path else ""
        value = _safe_value(raw_value)
        value_folded = value.casefold()
        editing_key = any(marker in key for marker in _EDITING_KEYS)
        editing_value = any(marker in value_folded for marker in _EDITING_VALUE_MARKERS)
        if not editing_key and not editing_value:
            continue
        identity = ("editing_metadata", ".".join(path))
        if identity in seen:
            continue
        seen.add(identity)
        signals.append(
            {
                "code": "editing_metadata",
                "severity": "review",
                "field": ".".join(path)[:300],
                "value": value,
                "explanation": (
                    "Metadata names an editing/derivation tool or history field. "
                    "Legitimate processing commonly produces this signal."
                ),
            }
        )

    image = metadata.get("image")
    image_format = str(image.get("format") or "").upper() if isinstance(image, dict) else ""
    suffix = Path(original_filename or "").suffix.casefold()
    expected = _FORMAT_EXTENSIONS.get(image_format)
    if expected and suffix and suffix not in expected:
        signals.append(
            {
                "code": "container_extension_mismatch",
                "severity": "review",
                "field": "image.format",
                "value": f"{image_format} content in {suffix} filename",
                "explanation": (
                    "The decoded image container differs from its filename extension. "
                    "Renaming is common; verify source lineage if material."
                ),
            }
        )

    signals = sorted(
        signals,
        key=lambda row: (str(row["code"]), str(row["field"]), str(row["value"])),
    )[:50]
    status = (
        "review_recommended"
        if signals
        else ("inconclusive" if substantive_fields == 0 else "no_metadata_indicators")
    )
    return {
        "schema": "identity-media-studio.advisory-authenticity.v1",
        "status": status,
        "method": "metadata_provenance_heuristics_v1",
        "scope": "embedded_metadata_and_container_name",
        "signal_count": len(signals),
        "signals": signals,
        "limitations": [
            "Metadata can be absent, stripped, forged, or changed by ordinary workflows.",
            "No pixel-level, liveness, deepfake, or spoof model was run.",
            "A clean result does not prove authenticity; a signal does not prove manipulation.",
        ],
        "disposition": (
            "Treat as advisory review evidence and compare source custody, originals, "
            "Content Credentials, and human context before deciding."
        ),
    }
