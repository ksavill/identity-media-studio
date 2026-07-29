"""Authenticated disclosure and Studio-native invisible marking for synthetic images.

Like the synthetic-audio marker, this is provider-independent: a low-amplitude,
secret-derived block spread-spectrum pattern is added to the blue channel. The pattern is
constant within each 8x8 block so it survives JPEG's 8x8 DCT and mild rescaling; detection
correlates per-block blue means against the key-derived pattern, which is uncorrelated with
image content. A signed claim binds the human-readable disclosure and generation context.

This is a Studio-native disclosure control, not a claim that arbitrary third-party
synthetic imagery can be identified, and it complements — does not replace — the persistent
visible disclosure and the robust cryptographic C2PA provenance.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

SCHEMA = "identity-media-studio.synthetic-image.v1"
DETECTION_SCHEMA = "identity-media-studio.synthetic-image-detection.v1"
SCHEME = "studio-block-spread-spectrum-v1"
KEY_VERSION = 1
BLOCK = 8
DEFAULT_STRENGTH = 6.0
MIN_DIMENSION = 128
MIN_BLOCKS = 256
DETECTION_Z_THRESHOLD = 6.0
DEFAULT_DISCLOSURE = (
    "This image contains a synthetic or identity-replaced face created with "
    "Identity Media Studio."
)


class SyntheticImageError(ValueError):
    """Raised when a watermark cannot be embedded or inspected safely."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _derived_key(secret: str) -> bytes:
    if not secret:
        raise SyntheticImageError("a non-empty signing secret is required")
    return hmac.new(
        secret.encode("utf-8"),
        b"identity-media-studio:synthetic-image:v1",
        hashlib.sha256,
    ).digest()


def _block_pattern(secret: str, grid_h: int, grid_w: int) -> np.ndarray:
    seed_bytes = hmac.new(
        _derived_key(secret),
        f"pattern:{grid_h}:{grid_w}:{BLOCK}".encode(),
        hashlib.sha256,
    ).digest()[:8]
    rng = np.random.default_rng(int.from_bytes(seed_bytes, "big"))
    return rng.choice(np.asarray([-1.0, 1.0]), size=(grid_h, grid_w))


def _context_digest(context: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(context)).hexdigest()


def _signed_claim(
    *,
    secret: str,
    disclosure: str,
    context: dict[str, Any],
    signal: dict[str, Any],
    watermark_id: uuid.UUID | None = None,
    created_at: datetime | None = None,
) -> dict[str, Any]:
    text = " ".join(disclosure.split())
    if len(text) < 10 or len(text) > 500:
        raise SyntheticImageError("synthetic-image disclosure must be 10 to 500 characters")
    claim: dict[str, Any] = {
        "schema": SCHEMA,
        "scheme": SCHEME,
        "watermark_id": str(watermark_id or uuid.uuid4()),
        "key_version": KEY_VERSION,
        "created_at": (created_at or datetime.now(UTC)).isoformat(),
        "disclosure": text,
        "context_sha256": _context_digest(context),
        "signal": signal,
    }
    claim["signature"] = hmac.new(
        _derived_key(secret),
        _canonical(claim),
        hashlib.sha256,
    ).hexdigest()
    return claim


def verify_claim(claim: dict[str, Any] | None, secret: str) -> bool:
    if not isinstance(claim, dict) or claim.get("schema") != SCHEMA:
        return False
    signature = claim.get("signature")
    if not isinstance(signature, str) or len(signature) != 64:
        return False
    unsigned = {key: value for key, value in claim.items() if key != "signature"}
    expected = hmac.new(_derived_key(secret), _canonical(unsigned), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def _grid_dims(height: int, width: int) -> tuple[int, int]:
    return height // BLOCK, width // BLOCK


def embed_array(rgb: np.ndarray, *, secret: str, strength: float = DEFAULT_STRENGTH) -> np.ndarray:
    """Return a copy of an HxWx3 uint8 array with the blue-channel marker added."""
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise SyntheticImageError("watermarking requires an HxWx3 RGB image")
    height, width = rgb.shape[:2]
    if min(height, width) < MIN_DIMENSION:
        raise SyntheticImageError(
            f"image is too small for a reliably detectable marker (min {MIN_DIMENSION}px)"
        )
    grid_h, grid_w = _grid_dims(height, width)
    if grid_h * grid_w < MIN_BLOCKS:
        raise SyntheticImageError("image has too few 8x8 blocks for a reliable marker")
    pattern = _block_pattern(secret, grid_h, grid_w)
    full = np.repeat(np.repeat(pattern, BLOCK, axis=0), BLOCK, axis=1)
    marked = rgb.astype(np.float64).copy()
    blue = marked[: grid_h * BLOCK, : grid_w * BLOCK, 2]
    blue += strength * full
    marked[: grid_h * BLOCK, : grid_w * BLOCK, 2] = np.clip(blue, 0.0, 255.0)
    return np.clip(np.rint(marked), 0, 255).astype(np.uint8)


def _detect_metrics(rgb: np.ndarray, secret: str) -> dict[str, Any]:
    height, width = rgb.shape[:2]
    grid_h, grid_w = _grid_dims(height, width)
    if grid_h * grid_w < MIN_BLOCKS:
        return {"signal_detected": False, "correlation": 0.0, "z_score": 0.0, "blocks": grid_h * grid_w}
    blue = rgb[: grid_h * BLOCK, : grid_w * BLOCK, 2].astype(np.float64)
    block_means = blue.reshape(grid_h, BLOCK, grid_w, BLOCK).mean(axis=(1, 3))
    pattern = _block_pattern(secret, grid_h, grid_w)
    x = block_means - block_means.mean()
    p = pattern - pattern.mean()
    x_norm = float(np.linalg.norm(x))
    p_norm = float(np.linalg.norm(p))
    if x_norm <= 1e-9 or p_norm <= 1e-9:
        correlation = 0.0
    else:
        correlation = float(np.sum(x * p) / (x_norm * p_norm))
    blocks = grid_h * grid_w
    # Under the null (content uncorrelated with the key-derived pattern) the Pearson
    # correlation has std ~ 1/sqrt(blocks); z = r * sqrt(blocks).
    z_score = correlation * math.sqrt(blocks)
    detected = bool(z_score >= DETECTION_Z_THRESHOLD)
    return {
        "signal_detected": detected,
        "correlation": round(correlation, 6),
        "z_score": round(z_score, 3),
        "blocks": blocks,
    }


def detect_array(rgb: np.ndarray, *, secret: str) -> dict[str, Any]:
    """Public block-correlation metrics for an in-memory RGB array."""
    return _detect_metrics(rgb, secret)


def sign_claim(
    *,
    secret: str,
    disclosure: str,
    context: dict[str, Any],
    signal: dict[str, Any],
) -> dict[str, Any]:
    """Public signed-claim builder for callers that manage their own encoding."""
    return _signed_claim(secret=secret, disclosure=disclosure, context=context, signal=signal)


def _load_rgb(path: Path) -> np.ndarray:
    with Image.open(path) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGB")
        return np.asarray(image, dtype=np.uint8)


def embed(
    source: Path,
    destination: Path,
    *,
    secret: str,
    disclosure: str = DEFAULT_DISCLOSURE,
    context: dict[str, Any],
    strength: float = DEFAULT_STRENGTH,
    format: str = "PNG",
) -> dict[str, Any]:
    """Embed the invisible marker and return the signed disclosure claim."""
    rgb = _load_rgb(source)
    marked = embed_array(rgb, secret=secret, strength=strength)
    destination.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(marked, "RGB").save(destination, format)
    metrics = _detect_metrics(_load_rgb(destination), secret)
    if not metrics["signal_detected"]:
        raise SyntheticImageError("post-write synthetic-image watermark verification failed")
    signal = {
        "embedded": True,
        "block": BLOCK,
        "strength": round(strength, 6),
        "height": int(rgb.shape[0]),
        "width": int(rgb.shape[1]),
        "post_write_correlation": metrics["correlation"],
        "post_write_z_score": metrics["z_score"],
    }
    return _signed_claim(secret=secret, disclosure=disclosure, context=context, signal=signal)


def detect(path: Path, *, secret: str, claim: dict[str, Any] | None = None) -> dict[str, Any]:
    """Detect Studio's invisible marker and independently verify an optional claim."""
    rgb = _load_rgb(path)
    metrics = _detect_metrics(rgb, secret)
    declared = isinstance(claim, dict)
    claim_valid = verify_claim(claim, secret) if declared else None
    signal_detected = bool(metrics["signal_detected"])
    if declared and claim_valid and signal_detected:
        status = "verified"
    elif declared and not claim_valid and signal_detected:
        status = "signal_detected_invalid_claim"
    elif declared and claim_valid and not signal_detected:
        status = "declared_marker_missing"
    elif declared:
        status = "invalid_claim"
    elif signal_detected:
        status = "signal_detected_unclaimed"
    else:
        status = "no_marker"
    z_score = float(metrics["z_score"])
    confidence = (
        0.0
        if not signal_detected
        else round(float(np.clip(1.0 - math.exp(-max(0.0, z_score - 3.0) / 6.0), 0, 1)), 4)
    )
    return {
        "schema": DETECTION_SCHEMA,
        "scheme": SCHEME,
        "status": status,
        "studio_scheme_only": True,
        "declared": declared,
        "claim_valid": claim_valid,
        "signal_detected": signal_detected,
        "confidence": confidence,
        "correlation": metrics["correlation"],
        "z_score": metrics["z_score"],
        "blocks": metrics["blocks"],
        "watermark_id": claim.get("watermark_id") if declared else None,
        "disclosure": claim.get("disclosure") if declared else None,
        "limitations": [
            "Detection covers only the Studio-native invisible watermark scheme.",
            "Heavy re-compression, cropping, or re-synthesis can remove an in-band marker.",
            "No marker is not evidence that an image is authentic or human-created.",
        ],
    }
