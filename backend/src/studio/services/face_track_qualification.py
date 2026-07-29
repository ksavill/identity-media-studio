"""Reproducible qualification metrics for exported video face tracks."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from itertools import pairwise
from typing import Any

SCHEMA = "identity-media-studio.video-face-tracks.v1"


def _number(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("boolean is not a numeric coordinate")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("coordinates and times must be finite")
    return number


def _flatten(document: dict[str, Any], label: str) -> list[dict[str, Any]]:
    if document.get("schema") != SCHEMA:
        raise ValueError(f"{label} must use schema {SCHEMA}")
    tracks = document.get("tracks")
    if not isinstance(tracks, list):
        raise ValueError(f"{label}.tracks must be a list")
    flattened: list[dict[str, Any]] = []
    for track_index, track in enumerate(tracks):
        if not isinstance(track, dict):
            raise ValueError(f"{label}.tracks[{track_index}] must be an object")
        track_id = str(track.get("observation_id") or f"{label}-track-{track_index}")
        identity_id = track.get("identity_id")
        samples = track.get("samples")
        if not isinstance(samples, list):
            raise ValueError(f"{label}.tracks[{track_index}].samples must be a list")
        for sample_index, sample in enumerate(samples):
            if not isinstance(sample, dict):
                raise ValueError(
                    f"{label}.tracks[{track_index}].samples[{sample_index}] must be an object"
                )
            region = sample.get("region")
            normalized = region.get("normalized") if isinstance(region, dict) else None
            if not isinstance(normalized, dict):
                raise ValueError(
                    f"{label}.tracks[{track_index}].samples[{sample_index}] "
                    "lacks a normalized region"
                )
            box = tuple(_number(normalized.get(field)) for field in ("x", "y", "width", "height"))
            if box[2] <= 0 or box[3] <= 0:
                raise ValueError(f"{label} sample boxes must have positive width and height")
            start_ms = _number(sample.get("start_ms"))
            end_ms = _number(sample.get("end_ms"))
            if start_ms < 0 or end_ms <= start_ms:
                raise ValueError(f"{label} sample time ranges must be positive and ordered")
            flattened.append(
                {
                    "track_id": track_id,
                    "identity_id": str(identity_id) if identity_id is not None else None,
                    "sample_index": sample_index,
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "box": box,
                }
            )
    return flattened


def _iou(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    left_x2, left_y2 = left[0] + left[2], left[1] + left[3]
    right_x2, right_y2 = right[0] + right[2], right[1] + right[3]
    intersection_width = max(0.0, min(left_x2, right_x2) - max(left[0], right[0]))
    intersection_height = max(0.0, min(left_y2, right_y2) - max(left[1], right[1]))
    intersection = intersection_width * intersection_height
    union = left[2] * left[3] + right[2] * right[3] - intersection
    return intersection / union if union > 0 else 0.0


def _overlaps(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return min(left["end_ms"], right["end_ms"]) > max(left["start_ms"], right["start_ms"])


def evaluate(
    prediction: dict[str, Any],
    ground_truth: dict[str, Any],
    *,
    iou_threshold: float = 0.5,
    latency_ms_p95: float,
    peak_memory_mb: float,
) -> dict[str, Any]:
    """Compare two portable track documents with one-to-one temporal/IoU matching."""
    if not 0 < iou_threshold <= 1:
        raise ValueError("iou_threshold must be greater than 0 and at most 1")
    if latency_ms_p95 < 0 or peak_memory_mb < 0:
        raise ValueError("resource metrics cannot be negative")
    predicted = _flatten(prediction, "prediction")
    truth = _flatten(ground_truth, "ground_truth")

    candidates = []
    for truth_index, truth_sample in enumerate(truth):
        for prediction_index, prediction_sample in enumerate(predicted):
            if not _overlaps(truth_sample, prediction_sample):
                continue
            overlap = _iou(truth_sample["box"], prediction_sample["box"])
            if overlap >= iou_threshold:
                candidates.append((overlap, truth_index, prediction_index))
    candidates.sort(reverse=True)
    used_truth: set[int] = set()
    used_predictions: set[int] = set()
    matches = []
    for overlap, truth_index, prediction_index in candidates:
        if truth_index in used_truth or prediction_index in used_predictions:
            continue
        used_truth.add(truth_index)
        used_predictions.add(prediction_index)
        matches.append((truth_index, prediction_index, overlap))

    true_positive = len(matches)
    false_positive = len(predicted) - true_positive
    false_negative = len(truth) - true_positive
    precision = true_positive / len(predicted) if predicted else float(not truth)
    recall = true_positive / len(truth) if truth else float(not predicted)

    truth_associations: dict[str, list[tuple[float, str]]] = defaultdict(list)
    association_counts: Counter[tuple[str, str]] = Counter()
    for truth_index, prediction_index, _ in matches:
        truth_sample = truth[truth_index]
        prediction_sample = predicted[prediction_index]
        truth_track = truth_sample["track_id"]
        prediction_track = prediction_sample["track_id"]
        association_counts[(truth_track, prediction_track)] += 1
        truth_associations[truth_track].append((truth_sample["start_ms"], prediction_track))

    id_true_positive = 0
    matched_by_truth: dict[str, int] = Counter()
    for (truth_track, _), count in association_counts.items():
        matched_by_truth[truth_track] = max(matched_by_truth[truth_track], count)
    id_true_positive = sum(matched_by_truth.values())
    id_false_positive = len(predicted) - id_true_positive
    id_false_negative = len(truth) - id_true_positive
    id_denominator = 2 * id_true_positive + id_false_positive + id_false_negative
    tracking_idf1 = 2 * id_true_positive / id_denominator if id_denominator else 1.0

    fragmented_tracks = 0
    identity_switch_count = 0
    for associations in truth_associations.values():
        ordered = [track_id for _, track_id in sorted(associations)]
        switches = sum(left != right for left, right in pairwise(ordered))
        identity_switch_count += switches
        if switches:
            fragmented_tracks += 1
    truth_track_count = len({sample["track_id"] for sample in truth})
    fragmentation_rate = fragmented_tracks / truth_track_count if truth_track_count else 0.0

    return {
        "schema": "identity-media-studio.face-track-evaluation.v1",
        "parameters": {"iou_threshold": iou_threshold},
        "counts": {
            "prediction_samples": len(predicted),
            "ground_truth_samples": len(truth),
            "matched_samples": true_positive,
            "false_positive_samples": false_positive,
            "false_negative_samples": false_negative,
            "ground_truth_tracks": truth_track_count,
            "fragmented_tracks": fragmented_tracks,
            "identity_switches": identity_switch_count,
        },
        "metrics": {
            "detection_precision": precision,
            "detection_recall": recall,
            "detection_f1": (
                2 * precision * recall / (precision + recall) if precision + recall else 0.0
            ),
            "mean_matched_iou": (
                sum(overlap for _, _, overlap in matches) / len(matches) if matches else 0.0
            ),
            "tracking_idf1": tracking_idf1,
            "track_fragmentation_rate": fragmentation_rate,
            "latency_ms_p95": latency_ms_p95,
            "peak_memory_mb": peak_memory_mb,
        },
    }


def qualify(
    report: dict[str, Any],
    *,
    min_tracking_idf1: float,
    max_fragmentation_rate: float,
    max_latency_ms_p95: float,
    max_peak_memory_mb: float,
) -> dict[str, Any]:
    metrics = report["metrics"]
    thresholds = {
        "tracking_idf1": {"min": min_tracking_idf1},
        "track_fragmentation_rate": {"max": max_fragmentation_rate},
        "latency_ms_p95": {"max": max_latency_ms_p95},
        "peak_memory_mb": {"max": max_peak_memory_mb},
    }
    issues = []
    for metric, rule in thresholds.items():
        if "min" in rule and metrics[metric] < rule["min"]:
            issues.append(f"{metric} {metrics[metric]:.4f} is below {rule['min']:.4f}")
        if "max" in rule and metrics[metric] > rule["max"]:
            issues.append(f"{metric} {metrics[metric]:.4f} exceeds {rule['max']:.4f}")
    return {**report, "thresholds": thresholds, "passed": not issues, "issues": issues}
