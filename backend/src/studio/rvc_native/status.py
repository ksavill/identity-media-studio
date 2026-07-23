"""Readiness reporting for the Studio-native RVC runtime."""

from __future__ import annotations

import importlib.util
from functools import lru_cache

from studio.rvc_native import ENGINE_ID, RUNTIME_VERSION
from studio.rvc_native.models import MODEL_FILES, ready

REQUIRED_MODULES = ("torch", "torchaudio", "transformers", "faiss", "librosa", "scipy")


@lru_cache(maxsize=1)
def runtime_status() -> dict[str, object]:
    missing = [
        f"Python dependency: {name}"
        for name in REQUIRED_MODULES
        if importlib.util.find_spec(name) is None
    ]
    missing.extend(
        f"model asset: {item.key}"
        for item in MODEL_FILES
        if item.size_class == "inference" and not ready(item)
    )
    return {
        "installed": not missing,
        "kind": ENGINE_ID,
        "runtime_version": RUNTIME_VERSION,
        "missing": missing,
    }


def is_installed() -> bool:
    return bool(runtime_status()["installed"])
