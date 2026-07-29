"""Explainable temporal and mouth-motion evidence for face/speaker associations."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

EVIDENCE_SCHEMA = "identity-media-studio.cross-modal-association.v1"


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def merge_intervals(intervals: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    ordered = sorted((int(start), int(end)) for start, end in intervals if end > start)
    merged: list[list[int]] = []
    for start, end in ordered:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return [(start, end) for start, end in merged]


def overlap_ms(start_ms: int, end_ms: int, intervals: Iterable[tuple[int, int]]) -> int:
    return sum(
        max(0, min(end_ms, interval_end) - max(start_ms, interval_start))
        for interval_start, interval_end in merge_intervals(intervals)
    )


def _activity_samples(meta: dict[str, Any]) -> list[dict[str, Any]]:
    samples = meta.get("sampled_observations")
    if not isinstance(samples, list):
        return []
    output = []
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        score = sample.get("active_speaker_score")
        start = sample.get("start_ms")
        end = sample.get("end_ms", start)
        if (
            not isinstance(score, (int, float))
            or isinstance(score, bool)
            or not isinstance(start, int)
            or not isinstance(end, int)
            or end < start
        ):
            continue
        output.append(
            {
                "start_ms": start,
                "end_ms": end,
                "score": _clamp(float(score)),
            }
        )
    return output


def association_evidence(
    *,
    face_start_ms: int,
    face_end_ms: int,
    speaker_intervals: Iterable[tuple[int, int]],
    face_meta: dict[str, Any],
) -> dict[str, Any] | None:
    """Score a candidate only when temporal and sampled mouth-motion evidence both exist."""
    if face_start_ms < 0 or face_end_ms <= face_start_ms:
        return None
    intervals = merge_intervals(speaker_intervals)
    overlap = overlap_ms(face_start_ms, face_end_ms, intervals)
    if overlap <= 0:
        return None
    samples = _activity_samples(face_meta)
    if not samples:
        return None

    inside: list[float] = []
    outside: list[float] = []
    for sample in samples:
        midpoint = (sample["start_ms"] + sample["end_ms"]) // 2
        is_speaking = any(start <= midpoint < end for start, end in intervals)
        (inside if is_speaking else outside).append(sample["score"])
    if not inside:
        return None

    inside_mean = sum(inside) / len(inside)
    outside_mean = sum(outside) / len(outside) if outside else 0.0
    motion_contrast = max(0.0, inside_mean - outside_mean)
    active_speaker_score = _clamp(0.7 * inside_mean + 0.3 * motion_contrast)
    temporal_coverage = _clamp(overlap / (face_end_ms - face_start_ms))
    confidence = _clamp(0.5 * temporal_coverage + 0.5 * active_speaker_score)
    return {
        "schema": EVIDENCE_SCHEMA,
        "face_range": {"start_ms": face_start_ms, "end_ms": face_end_ms},
        "speaker_intervals": [
            {"start_ms": start, "end_ms": end}
            for start, end in intervals
            if end > face_start_ms and start < face_end_ms
        ],
        "temporal_overlap_ms": overlap,
        "temporal_coverage": temporal_coverage,
        "active_speaker_score": active_speaker_score,
        "confidence": confidence,
        "activity_sample_count": len(samples),
        "inside_speech_sample_count": len(inside),
        "outside_speech_sample_count": len(outside),
        "inside_motion_mean": inside_mean,
        "outside_motion_mean": outside_mean,
        "motion_contrast": motion_contrast,
        "method": {
            "temporal": "exact_interval_intersection",
            "active_speaker": "sampled_normalized_mouth-corner_motion",
            "weights": {"temporal_coverage": 0.5, "active_speaker_score": 0.5},
            "advisory_only": True,
            "human_confirmation_required": True,
        },
    }
