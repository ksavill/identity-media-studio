"""Deterministic technical qualification evidence for real native-RVC outputs."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf


def inspect_audio(path: Path) -> dict[str, int | float | bool]:
    audio, sample_rate = sf.read(str(path), dtype="float32", always_2d=True)
    frames = int(audio.shape[0])
    finite = bool(np.isfinite(audio).all())
    safe = np.nan_to_num(audio, copy=False)
    absolute = np.abs(safe)
    return {
        "frames": frames,
        "sample_rate": int(sample_rate),
        "channels": int(audio.shape[1]),
        "duration_seconds": round(frames / sample_rate, 6) if sample_rate else 0.0,
        "finite": finite,
        "peak": round(float(absolute.max()), 8) if absolute.size else 0.0,
        "rms": round(float(np.sqrt(np.mean(np.square(safe)))), 8) if safe.size else 0.0,
        "dc_offset": round(float(np.mean(safe)), 8) if safe.size else 0.0,
        "clipped_fraction": (
            round(float(np.count_nonzero(absolute >= 0.999) / absolute.size), 8)
            if absolute.size
            else 0.0
        ),
        "silence_fraction": (
            round(float(np.count_nonzero(absolute < 0.0001) / absolute.size), 8)
            if absolute.size
            else 1.0
        ),
    }


def build_report(
    pairs: list[tuple[Path, Path]],
    *,
    cold_elapsed_seconds: float,
    warm_elapsed_seconds: float,
    warm_elapsed_runs_seconds: list[float] | None = None,
    peak_memory_mb: float | None = None,
    device: str,
    model_loads: int,
    max_warm_rtf: float = 1.0,
    max_duration_drift_ms: float = 30.0,
    max_clipped_fraction: float = 0.01,
    min_output_rms: float = 0.001,
) -> dict[str, Any]:
    if not pairs:
        raise ValueError("RVC qualification needs at least one input/output pair")
    warm_runs = list(warm_elapsed_runs_seconds or [warm_elapsed_seconds])
    if (
        cold_elapsed_seconds < 0
        or warm_elapsed_seconds < 0
        or not warm_runs
        or any(value < 0 or not math.isfinite(value) for value in warm_runs)
    ):
        raise ValueError("RVC qualification elapsed time cannot be negative")
    if peak_memory_mb is not None and (peak_memory_mb < 0 or not math.isfinite(peak_memory_mb)):
        raise ValueError("RVC qualification peak memory must be finite and non-negative")
    if max_warm_rtf <= 0:
        raise ValueError("max_warm_rtf must be positive")

    files = []
    issues: list[dict[str, Any]] = []
    total_seconds = 0.0
    for source_path, output_path in pairs:
        source = inspect_audio(source_path)
        output = inspect_audio(output_path)
        source_duration = float(source["duration_seconds"])
        output_duration = float(output["duration_seconds"])
        total_seconds += source_duration
        duration_drift_ms = round(abs(output_duration - source_duration) * 1000, 3)
        row = {
            "input": source_path.name,
            "output": output_path.name,
            "source": source,
            "converted": output,
            "duration_drift_ms": duration_drift_ms,
        }
        files.append(row)

        checks = (
            (
                bool(output["finite"]),
                "non_finite_output",
                output["finite"],
                True,
            ),
            (
                int(output["frames"]) > 0,
                "empty_output",
                output["frames"],
                "> 0",
            ),
            (
                duration_drift_ms <= max_duration_drift_ms,
                "duration_drift",
                duration_drift_ms,
                max_duration_drift_ms,
            ),
            (
                float(output["clipped_fraction"]) <= max_clipped_fraction,
                "excessive_clipping",
                output["clipped_fraction"],
                max_clipped_fraction,
            ),
            (
                float(output["rms"]) >= min_output_rms,
                "silent_output",
                output["rms"],
                min_output_rms,
            ),
        )
        for passed, code, value, limit in checks:
            if not passed:
                issues.append(
                    {
                        "code": code,
                        "file": output_path.name,
                        "value": value,
                        "limit": limit,
                    }
                )

    if total_seconds <= 0 or not math.isfinite(total_seconds):
        raise ValueError("RVC qualification inputs contain no finite audio duration")
    cold_rtf = cold_elapsed_seconds / total_seconds
    mean_warm_elapsed = sum(warm_runs) / len(warm_runs)
    p95_warm_elapsed = float(np.percentile(warm_runs, 95))
    warm_rtf = mean_warm_elapsed / total_seconds
    warm_rtf_p95 = p95_warm_elapsed / total_seconds
    if warm_rtf_p95 > max_warm_rtf:
        issues.append(
            {
                "code": "warm_rtf",
                "value": round(warm_rtf_p95, 6),
                "limit": max_warm_rtf,
            }
        )
    return {
        "schema": "identity-media-studio.rvc-qualification.v1",
        "passed": not issues,
        "device": device,
        "files": files,
        "summary": {
            "file_count": len(files),
            "audio_seconds": round(total_seconds, 6),
            "cold_elapsed_seconds": round(cold_elapsed_seconds, 6),
            "cold_real_time_factor": round(cold_rtf, 6),
            "warm_elapsed_seconds": round(mean_warm_elapsed, 6),
            "warm_elapsed_runs_seconds": [round(value, 6) for value in warm_runs],
            "warm_real_time_factor": round(warm_rtf, 6),
            "warm_real_time_factor_p95": round(warm_rtf_p95, 6),
            "latency_ms_p95": round(p95_warm_elapsed * 1000, 3),
            "peak_memory_mb": (round(peak_memory_mb, 3) if peak_memory_mb is not None else None),
            "peak_memory_measurement": (
                "torch.cuda.max_memory_allocated; excludes non-PyTorch allocations"
                if peak_memory_mb is not None
                else None
            ),
            "model_loads": model_loads,
        },
        "thresholds": {
            "max_warm_real_time_factor": max_warm_rtf,
            "max_duration_drift_ms": max_duration_drift_ms,
            "max_clipped_fraction": max_clipped_fraction,
            "min_output_rms": min_output_rms,
        },
        "issues": issues,
        "limitations": [
            "Technical checks do not measure speaker similarity, intelligibility, or human preference.",
            "Release qualification also requires declared voice and recording-condition cohorts.",
            "Streaming continuity and browser end-to-end latency are evaluated separately.",
            "Peak CUDA memory uses the PyTorch allocator and may not include non-PyTorch GPU allocations.",
        ],
    }
