"""Native RVC model-cache paths; no source checkout or working-directory assumptions."""

from __future__ import annotations

import os
from pathlib import Path


def model_root() -> Path:
    configured = os.environ.get("STUDIO_RVC_MODEL_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path(__file__).resolve().parents[4] / "data" / "models" / "rvc").resolve()


def contentvec_dir() -> Path:
    return model_root() / "contentvec"


def predictor_path(name: str = "rmvpe") -> Path:
    if name not in {"rmvpe", "fcpe"}:
        raise ValueError(f"unsupported RVC predictor {name!r}")
    return model_root() / "predictors" / f"{name}.pt"


def pretrained_dir(vocoder: str, sample_rate: int) -> Path:
    return model_root() / "pretrained" / vocoder.lower() / str(sample_rate)

