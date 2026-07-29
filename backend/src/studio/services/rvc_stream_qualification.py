"""Continuity and deadline evidence for framed realtime RVC output."""

from __future__ import annotations

import math
from itertools import pairwise
from typing import Any

import numpy as np


def build_report(
    output_blocks: list[np.ndarray],
    conversion_seconds: list[float],
    *,
    sample_rate: int,
    block_ms: int,
    load_seconds: float,
    model_context: dict[str, Any],
    max_p95_block_rtf: float = 1.0,
    max_late_block_fraction: float = 0.05,
    max_boundary_jump: float = 0.5,
    min_output_rms: float = 0.001,
) -> dict[str, Any]:
    if sample_rate <= 0 or block_ms <= 0:
        raise ValueError("sample_rate and block_ms must be positive")
    if not output_blocks or len(output_blocks) != len(conversion_seconds):
        raise ValueError("one elapsed value is required for every output block")
    expected_samples = sample_rate * block_ms // 1000
    if expected_samples <= 0:
        raise ValueError("block duration produces no samples")
    if any(seconds < 0 or not math.isfinite(seconds) for seconds in conversion_seconds):
        raise ValueError("conversion timings must be finite and non-negative")

    normalized = []
    issues = []
    for index, block in enumerate(output_blocks):
        values = np.asarray(block, dtype=np.float32).reshape(-1)
        if values.size != expected_samples:
            issues.append(
                {
                    "code": "block_size",
                    "block": index,
                    "value": int(values.size),
                    "limit": expected_samples,
                }
            )
        if not np.isfinite(values).all():
            issues.append({"code": "non_finite_output", "block": index})
        normalized.append(np.nan_to_num(values))
    joined = np.concatenate(normalized)
    block_seconds = block_ms / 1000
    rtfs = np.asarray(conversion_seconds, dtype=np.float64) / block_seconds
    p95_rtf = float(np.percentile(rtfs, 95))
    late_fraction = float(np.mean(rtfs > 1))
    boundary_jumps = [
        abs(float(right[0]) - float(left[-1]))
        for left, right in pairwise(normalized)
        if left.size and right.size
    ]
    maximum_boundary_jump = max(boundary_jumps, default=0.0)
    p95_boundary_jump = float(np.percentile(boundary_jumps, 95)) if boundary_jumps else 0.0
    rms = float(np.sqrt(np.mean(np.square(joined)))) if joined.size else 0.0
    peak = float(np.max(np.abs(joined))) if joined.size else 0.0
    clipped_fraction = (
        float(np.count_nonzero(np.abs(joined) >= 0.999) / joined.size) if joined.size else 0.0
    )
    if p95_rtf > max_p95_block_rtf:
        issues.append(
            {
                "code": "p95_block_rtf",
                "value": round(p95_rtf, 6),
                "limit": max_p95_block_rtf,
            }
        )
    if late_fraction > max_late_block_fraction:
        issues.append(
            {
                "code": "late_block_fraction",
                "value": round(late_fraction, 6),
                "limit": max_late_block_fraction,
            }
        )
    if maximum_boundary_jump > max_boundary_jump:
        issues.append(
            {
                "code": "boundary_jump",
                "value": round(maximum_boundary_jump, 8),
                "limit": max_boundary_jump,
            }
        )
    if rms < min_output_rms:
        issues.append(
            {
                "code": "silent_output",
                "value": round(rms, 8),
                "limit": min_output_rms,
            }
        )
    return {
        "schema": "identity-media-studio.rvc-stream-qualification.v1",
        "passed": not issues,
        "qualification_context": model_context,
        "summary": {
            "sample_rate": sample_rate,
            "block_ms": block_ms,
            "block_count": len(normalized),
            "audio_seconds": round(len(normalized) * block_seconds, 6),
            "load_seconds": round(load_seconds, 6),
            "p50_block_ms": round(float(np.percentile(conversion_seconds, 50)) * 1000, 3),
            "p95_block_ms": round(float(np.percentile(conversion_seconds, 95)) * 1000, 3),
            "p95_block_rtf": round(p95_rtf, 6),
            "late_block_fraction": round(late_fraction, 6),
            "maximum_boundary_jump": round(maximum_boundary_jump, 8),
            "p95_boundary_jump": round(p95_boundary_jump, 8),
            "output_rms": round(rms, 8),
            "output_peak": round(peak, 8),
            "clipped_fraction": round(clipped_fraction, 8),
        },
        "thresholds": {
            "max_p95_block_rtf": max_p95_block_rtf,
            "max_late_block_fraction": max_late_block_fraction,
            "max_boundary_jump": max_boundary_jump,
            "min_output_rms": min_output_rms,
        },
        "issues": issues,
        "limitations": [
            "This exercises the managed SOLA sidecar but not browser capture, playback, or network RTT.",
            "The production GPU coordinator intentionally admits one GPU owner at a time.",
            "Voice quality, intelligibility, and speaker similarity are evaluated separately.",
        ],
    }
