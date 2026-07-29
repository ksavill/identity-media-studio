"""Validated delivery loudness presets for deterministic two-pass rendering."""

import math
from typing import Any

PRESETS: dict[str, dict[str, float]] = {
    "streaming": {
        "integrated_lufs": -14.0,
        "true_peak_dbfs": -1.0,
        "loudness_range_lu": 11.0,
    },
    "broadcast": {
        "integrated_lufs": -23.0,
        "true_peak_dbfs": -2.0,
        "loudness_range_lu": 7.0,
    },
    "dialogue": {
        "integrated_lufs": -18.0,
        "true_peak_dbfs": -1.5,
        "loudness_range_lu": 9.0,
    },
}

_BOUNDS = {
    "integrated_lufs": (-30.0, -10.0),
    "true_peak_dbfs": (-9.0, -0.1),
    "loudness_range_lu": (1.0, 20.0),
}
_ALLOWED = {"preset", *tuple(_BOUNDS)}


def _finite_number(name: str, value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    minimum, maximum = _BOUNDS[name]
    if not minimum <= number <= maximum:
        raise ValueError(f"{name} must be between {minimum:g} and {maximum:g}")
    return number


def preset_targets(preset: str, *, channels: int) -> dict[str, float]:
    if not 1 <= channels <= 32:
        raise ValueError("channels must be between 1 and 32")
    if preset == "podcast":
        return {
            "integrated_lufs": -19.0 if channels == 1 else -16.0,
            "true_peak_dbfs": -1.0,
            "loudness_range_lu": 11.0,
        }
    try:
        return dict(PRESETS[preset])
    except KeyError:
        available = ", ".join(["podcast", *PRESETS, "custom"])
        raise ValueError(f"unknown loudness preset {preset!r}; choose {available}") from None


def normalize_params(params: dict | None, *, channels: int) -> dict[str, float | str]:
    values = dict(params or {})
    unknown = sorted(set(values) - _ALLOWED)
    if unknown:
        raise ValueError(f"unknown loudness parameter(s): {', '.join(unknown)}")
    preset = str(values.pop("preset", "podcast")).strip().lower()
    if preset == "custom":
        missing = sorted(set(_BOUNDS) - set(values))
        if missing:
            raise ValueError(
                "custom loudness requires " + ", ".join(missing)
            )
        targets: dict[str, float] = {}
    else:
        targets = preset_targets(preset, channels=channels)
    for name, value in values.items():
        targets[name] = _finite_number(name, value)
    return {"preset": preset, **targets}
