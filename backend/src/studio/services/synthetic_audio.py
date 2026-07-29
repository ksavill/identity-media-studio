"""Authenticated disclosure and Studio-native in-band marking for synthetic audio.

The signal is deliberately provider-independent: a low-level, secret-derived broadband
pattern is repeated through every channel.  Detection is blind to the source material and
searches all pattern phases so ordinary leading trims do not erase the declaration.

This is a Studio-native disclosure control, not a claim that arbitrary third-party
synthetic audio can be identified.  A signed claim binds the human-readable disclosure
and generation context; the signal only proves that the Studio marker is present.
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
import soundfile as sf

SCHEMA = "identity-media-studio.synthetic-audio.v1"
DETECTION_SCHEMA = "identity-media-studio.synthetic-audio-detection.v1"
SCHEME = "studio-spread-spectrum-v1"
KEY_VERSION = 1
PATTERN_SAMPLES = 512
MIN_ANALYSIS_FRAMES = PATTERN_SAMPLES * 12
DETECTION_Z_THRESHOLD = 6.0
DETECTION_CORRELATION_THRESHOLD = 0.11
DEFAULT_DISCLOSURE = (
    "This media contains synthetic or identity-transformed speech created with "
    "Identity Media Studio."
)


class SyntheticAudioError(ValueError):
    """Raised when a watermark cannot be embedded or inspected safely."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _derived_key(secret: str) -> bytes:
    if not secret:
        raise SyntheticAudioError("a non-empty signing secret is required")
    return hmac.new(
        secret.encode("utf-8"),
        b"identity-media-studio:synthetic-audio:v1",
        hashlib.sha256,
    ).digest()


def _pattern(secret: str, sample_rate: int) -> np.ndarray:
    if sample_rate < 8_000:
        raise SyntheticAudioError("synthetic-audio watermarking requires at least 8 kHz audio")
    seed_bytes = hmac.new(
        _derived_key(secret),
        f"pattern:{sample_rate}:{PATTERN_SAMPLES}".encode(),
        hashlib.sha256,
    ).digest()[:8]
    rng = np.random.default_rng(int.from_bytes(seed_bytes, "big"))
    pattern = rng.choice(np.asarray([-1.0, 1.0], dtype=np.float32), PATTERN_SAMPLES)
    # Remove DC and soften single-sample edges without turning the marker into a tone.
    pattern = (
        pattern
        + np.roll(pattern, 1) * 0.5
        - np.roll(pattern, 2) * 0.25
    ).astype(np.float32)
    pattern -= np.mean(pattern)
    norm = float(np.sqrt(np.mean(np.square(pattern))))
    if norm <= 0:
        raise SyntheticAudioError("could not derive a watermark pattern")
    return pattern / norm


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
        raise SyntheticAudioError("synthetic-audio disclosure must be 10 to 500 characters")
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
    expected = hmac.new(
        _derived_key(secret),
        _canonical(unsigned),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(signature, expected)


def embed(
    path: Path,
    *,
    secret: str,
    disclosure: str = DEFAULT_DISCLOSURE,
    context: dict[str, Any],
) -> dict[str, Any]:
    """Add the in-band signal to a WAV in place and return its signed disclosure claim."""
    try:
        audio, sample_rate = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception as exc:  # pragma: no cover - backend-specific decoder text
        raise SyntheticAudioError(f"could not read watermark input: {type(exc).__name__}") from exc
    if audio.shape[0] < MIN_ANALYSIS_FRAMES:
        raise SyntheticAudioError(
            "synthetic audio is too short for a reliably detectable Studio watermark"
        )
    if not np.all(np.isfinite(audio)):
        raise SyntheticAudioError("synthetic audio contains non-finite samples")

    pattern = _pattern(secret, int(sample_rate))
    mono_rms = float(np.sqrt(np.mean(np.square(audio.astype(np.float64)))))
    strength = float(np.clip(mono_rms * 0.02, 0.0006, 0.0025))
    repeated = np.resize(pattern, audio.shape[0]).astype(np.float32)
    # Use the same marker in all channels so downmixing preserves it.
    marked = np.clip(audio + repeated[:, None] * strength, -1.0, 1.0)
    sf.write(str(path), marked, int(sample_rate), subtype="PCM_16")

    detected = detect(path, secret=secret)
    if not detected["signal_detected"]:
        raise SyntheticAudioError("post-write synthetic-audio watermark verification failed")
    signal = {
        "embedded": True,
        "sample_rate": int(sample_rate),
        "channels": int(audio.shape[1]),
        "frames": int(audio.shape[0]),
        "strength": round(strength, 8),
        "post_write_correlation": detected["correlation"],
        "post_write_z_score": detected["z_score"],
        "phase": detected["phase"],
    }
    return _signed_claim(
        secret=secret,
        disclosure=disclosure,
        context=context,
        signal=signal,
    )


class StreamingWatermarker:
    """Stateful PCM16 marker for realtime mono/stereo streams."""

    def __init__(self, *, secret: str, sample_rate: int, channels: int = 1):
        if channels < 1 or channels > 8:
            raise SyntheticAudioError("streaming watermark channels must be between 1 and 8")
        self.secret = secret
        self.sample_rate = sample_rate
        self.channels = channels
        self.pattern = _pattern(secret, sample_rate)
        self.phase = 0
        self.frames_marked = 0

    def process_pcm16(self, frame: bytes) -> bytes:
        if len(frame) % (2 * self.channels):
            raise SyntheticAudioError("PCM16 watermark frame is not channel-aligned")
        pcm = np.frombuffer(frame, dtype="<i2")
        if pcm.size == 0:
            return frame
        audio = pcm.astype(np.float32).reshape(-1, self.channels) / 32768.0
        frame_count = audio.shape[0]
        indexes = (np.arange(frame_count) + self.phase) % PATTERN_SAMPLES
        repeated = self.pattern[indexes]
        rms = float(np.sqrt(np.mean(np.square(audio.astype(np.float64)))))
        strength = float(np.clip(rms * 0.02, 0.0006, 0.0025))
        marked = np.clip(audio + repeated[:, None] * strength, -1.0, 1.0)
        self.phase = (self.phase + frame_count) % PATTERN_SAMPLES
        self.frames_marked += frame_count
        return np.rint(marked * 32767.0).astype("<i2").tobytes()

    def claim(
        self,
        *,
        context: dict[str, Any],
        disclosure: str = (
            "This live stream contains identity-transformed synthetic speech created "
            "with Identity Media Studio."
        ),
    ) -> dict[str, Any]:
        return _signed_claim(
            secret=self.secret,
            disclosure=disclosure,
            context=context,
            signal={
                "embedded": True,
                "mode": "continuous_pcm16_stream",
                "sample_rate": self.sample_rate,
                "channels": self.channels,
                "adaptive_strength": {
                    "rms_ratio": 0.02,
                    "minimum": 0.0006,
                    "maximum": 0.0025,
                },
            },
        )


def _signal_metrics(audio: np.ndarray, sample_rate: int, secret: str) -> dict[str, Any]:
    mono = audio.mean(axis=1, dtype=np.float64)
    frame_count = int(mono.shape[0])
    if frame_count < MIN_ANALYSIS_FRAMES:
        return {
            "signal_detected": False,
            "correlation": 0.0,
            "z_score": 0.0,
            "phase": None,
            "analysis_frames": frame_count,
            "reason": "audio_too_short",
        }
    pattern = _pattern(secret, sample_rate).astype(np.float64)
    folded_sum = np.zeros(PATTERN_SAMPLES, dtype=np.float64)
    folded_count = np.zeros(PATTERN_SAMPLES, dtype=np.float64)
    phases = np.arange(frame_count) % PATTERN_SAMPLES
    np.add.at(folded_sum, phases, mono)
    np.add.at(folded_count, phases, 1.0)
    folded = folded_sum / np.maximum(folded_count, 1.0)
    folded -= float(np.mean(folded))
    folded_norm = float(np.linalg.norm(folded))
    pattern_norm = float(np.linalg.norm(pattern))
    if folded_norm <= 1e-12:
        correlations = np.zeros(PATTERN_SAMPLES, dtype=np.float64)
    else:
        correlations = np.fft.ifft(
            np.fft.fft(folded) * np.conj(np.fft.fft(pattern))
        ).real / (folded_norm * pattern_norm)
    phase = int(np.argmax(correlations))
    peak = float(correlations[phase])
    baseline = float(np.median(correlations))
    spread = float(np.median(np.abs(correlations - baseline)) * 1.4826)
    z_score = (peak - baseline) / max(spread, 1e-9)
    detected = bool(
        peak >= DETECTION_CORRELATION_THRESHOLD
        and z_score >= DETECTION_Z_THRESHOLD
    )
    return {
        "signal_detected": detected,
        "correlation": round(peak, 6),
        "z_score": round(z_score, 3),
        "phase": phase,
        "analysis_frames": frame_count,
        "reason": None if detected else "studio_signal_not_detected",
    }


def detect(
    path: Path,
    *,
    secret: str,
    claim: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Detect Studio's marker and independently verify an optional signed claim."""
    try:
        audio, sample_rate = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception as exc:  # pragma: no cover - backend-specific decoder text
        raise SyntheticAudioError(f"could not decode audio for detection: {type(exc).__name__}") from exc
    if audio.size == 0 or not np.all(np.isfinite(audio)):
        raise SyntheticAudioError("audio is empty or contains non-finite samples")
    metrics = _signal_metrics(audio, int(sample_rate), secret)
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
        else round(float(np.clip(1.0 - math.exp(-max(0.0, z_score - 3.0) / 4.0), 0, 1)), 4)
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
        "phase": metrics["phase"],
        "analysis_frames": metrics["analysis_frames"],
        "sample_rate": int(sample_rate),
        "channels": int(audio.shape[1]),
        "reason": metrics["reason"],
        "watermark_id": claim.get("watermark_id") if declared else None,
        "disclosure": claim.get("disclosure") if declared else None,
        "limitations": [
            "Detection covers only the Studio-native watermark scheme.",
            "Heavy filtering, destructive edits, or re-synthesis can remove an in-band marker.",
            "No marker is not evidence that media is authentic or human-created.",
        ],
    }
