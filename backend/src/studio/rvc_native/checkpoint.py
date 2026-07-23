"""Safe parsing and validation for imported and Studio-trained RVC checkpoints."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

SUPPORTED_SAMPLE_RATES = {24_000, 32_000, 40_000, 48_000}
SUPPORTED_VERSIONS = {"v1", "v2"}
SUPPORTED_VOCODERS = {"HiFi-GAN", "RefineGAN"}


@dataclass(frozen=True)
class CheckpointInfo:
    version: str
    sample_rate: int
    pitch_guidance: bool
    vocoder: str
    speakers: int
    config: tuple[Any, ...]


def inspect_payload(payload: Any) -> CheckpointInfo:
    if not isinstance(payload, dict):
        raise ValueError("checkpoint root must be a mapping")
    weights = payload.get("weight")
    config = payload.get("config")
    if not isinstance(weights, dict) or not weights:
        raise ValueError("checkpoint has no RVC inference weights")
    if not isinstance(config, (list, tuple)) or len(config) < 3:
        raise ValueError("checkpoint has no valid RVC model configuration")
    emb = weights.get("emb_g.weight")
    shape = getattr(emb, "shape", None)
    if shape is None or len(shape) < 1 or int(shape[0]) < 1:
        raise ValueError("checkpoint has no valid speaker embedding weights")
    version = str(payload.get("version", "v1"))
    if version not in SUPPORTED_VERSIONS:
        raise ValueError(f"unsupported RVC checkpoint version {version!r}")
    try:
        sample_rate = int(config[-1])
    except (TypeError, ValueError):
        raise ValueError("checkpoint sample rate is invalid") from None
    if sample_rate not in SUPPORTED_SAMPLE_RATES:
        raise ValueError(f"unsupported RVC sample rate {sample_rate}")
    vocoder = str(payload.get("vocoder", "HiFi-GAN"))
    if vocoder not in SUPPORTED_VOCODERS:
        raise ValueError(f"unsupported RVC vocoder {vocoder!r}")
    normalized = list(config)
    normalized[-3] = int(shape[0])
    return CheckpointInfo(
        version=version,
        sample_rate=sample_rate,
        pitch_guidance=bool(payload.get("f0", 1)),
        vocoder=vocoder,
        speakers=int(shape[0]),
        config=tuple(normalized),
    )


def load_checkpoint(path: Path) -> tuple[dict, CheckpointInfo]:
    try:
        import torch
    except ImportError:
        raise RuntimeError("native RVC requires the Studio engines extra") from None
    try:
        payload = torch.load(path, map_location="cpu", weights_only=True)
    except Exception as exc:
        raise ValueError(f"unable to safely read RVC checkpoint: {exc}") from None
    info = inspect_payload(payload)
    return payload, info

