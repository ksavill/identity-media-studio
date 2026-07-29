"""Explainable, model-independent face and face-track quality evidence."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise

import numpy as np

QUALITY_VERSION = "face-quality-v1"


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def assess_face_quality(
    image: np.ndarray,
    bbox: Sequence[float],
    *,
    detection_confidence: float,
    landmarks: Sequence[Sequence[float]] | np.ndarray | None = None,
    pose: Sequence[float] | np.ndarray | None = None,
) -> dict:
    """Return bounded component scores plus the evidence used to calculate them."""
    height, width = image.shape[:2]
    raw_x1, raw_y1, raw_x2, raw_y2 = (float(value) for value in bbox)
    raw_width = max(1.0, raw_x2 - raw_x1)
    raw_height = max(1.0, raw_y2 - raw_y1)
    x1 = max(0.0, min(float(width), raw_x1))
    y1 = max(0.0, min(float(height), raw_y1))
    x2 = max(0.0, min(float(width), raw_x2))
    y2 = max(0.0, min(float(height), raw_y2))
    raw_area = raw_width * raw_height
    visible_area = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area_ratio = visible_area / max(1.0, float(width * height))
    size_score = _clamp(area_ratio / 0.04)

    crop = image[
        max(0, int(np.floor(y1))) : min(height, int(np.ceil(y2))),
        max(0, int(np.floor(x1))) : min(width, int(np.ceil(x2))),
    ]
    if crop.size:
        gray = crop.astype(np.float32).mean(axis=2) if crop.ndim == 3 else crop.astype(np.float32)
        if gray.shape[0] >= 3 and gray.shape[1] >= 3:
            center = gray[1:-1, 1:-1]
            laplacian = (
                -4 * center + gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:]
            )
            blur_variance = float(np.var(laplacian))
        else:
            blur_variance = 0.0
        mean_luminance = float(np.mean(gray))
        luminance_std = float(np.std(gray))
    else:
        blur_variance = 0.0
        mean_luminance = 0.0
        luminance_std = 0.0
    blur_score = _clamp((blur_variance - 8.0) / 242.0)
    exposure_score = _clamp(1.0 - abs(mean_luminance - 127.5) / 127.5)
    contrast_score = _clamp(luminance_std / 45.0)
    lighting_score = _clamp(0.65 * exposure_score + 0.35 * contrast_score)

    pose_values = [float(value) for value in (pose if pose is not None else [])]
    max_pose_degrees = max((abs(value) for value in pose_values[:3]), default=0.0)
    pose_score = _clamp(1.0 - max_pose_degrees / 60.0)

    landmark_values = np.asarray(landmarks if landmarks is not None else [], dtype=np.float32)
    landmark_count = int(landmark_values.shape[0]) if landmark_values.ndim == 2 else 0
    if landmark_count:
        inside = (
            (landmark_values[:, 0] >= x1)
            & (landmark_values[:, 0] <= x2)
            & (landmark_values[:, 1] >= y1)
            & (landmark_values[:, 1] <= y2)
        )
        landmark_visibility = float(np.count_nonzero(inside) / landmark_count)
    else:
        landmark_visibility = _clamp(detection_confidence)
    clipping_visibility = _clamp(visible_area / raw_area)
    visibility_score = _clamp(0.7 * clipping_visibility + 0.3 * landmark_visibility)
    occlusion_score = _clamp(0.65 * landmark_visibility + 0.35 * detection_confidence)

    components = {
        "size": size_score,
        "blur": blur_score,
        "pose": pose_score,
        "occlusion": occlusion_score,
        "lighting": lighting_score,
        "visibility": visibility_score,
    }
    quality_score = _clamp(
        0.20 * size_score
        + 0.20 * blur_score
        + 0.15 * pose_score
        + 0.15 * occlusion_score
        + 0.15 * lighting_score
        + 0.15 * visibility_score
    )
    return {
        "version": QUALITY_VERSION,
        "quality_score": quality_score,
        "components": components,
        "measurements": {
            "area_ratio": area_ratio,
            "blur_laplacian_variance": blur_variance,
            "mean_luminance": mean_luminance,
            "luminance_std": luminance_std,
            "max_pose_degrees": max_pose_degrees,
            "landmarks_visible": landmark_visibility,
            "bbox_visible": clipping_visibility,
        },
        "interpretation": (
            "Advisory image-quality evidence only; it is not a liveness, spoof, "
            "manipulation, identity, or demographic decision."
        ),
    }


def aggregate_track_quality(
    *,
    component_rows: Sequence[dict],
    confidences: Sequence[float],
    sample_times_ms: Sequence[int],
    start_ms: int,
    end_ms: int,
    sample_interval_ms: int,
) -> dict:
    scores = [float(row.get("quality_score") or 0.0) for row in component_rows]
    expected_samples = max(
        1,
        int((max(end_ms, start_ms + 1) - start_ms) / max(sample_interval_ms, 1)) + 1,
    )
    gaps = [later - earlier for earlier, later in pairwise(sample_times_ms)]
    component_names = ("size", "blur", "pose", "occlusion", "lighting", "visibility")
    means = {
        name: (
            sum(float(row.get("components", {}).get(name) or 0.0) for row in component_rows)
            / len(component_rows)
            if component_rows
            else 0.0
        )
        for name in component_names
    }
    coverage_ratio = _clamp(len(scores) / expected_samples)
    mean_quality = sum(scores) / len(scores) if scores else 0.0
    return {
        "version": "face-track-quality-v1",
        "sample_count": len(scores),
        "expected_sample_count": expected_samples,
        "coverage_ratio": coverage_ratio,
        "mean_quality": mean_quality,
        "minimum_quality": min(scores, default=0.0),
        "mean_detection_confidence": (sum(confidences) / len(confidences) if confidences else 0.0),
        "maximum_sample_gap_ms": max(gaps, default=0),
        "mean_components": means,
        "quality_score": _clamp(0.7 * mean_quality + 0.3 * coverage_ratio),
    }
