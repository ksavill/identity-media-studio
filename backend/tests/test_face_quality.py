import numpy as np
import pytest

from studio.services.face_quality import aggregate_track_quality, assess_face_quality


def test_face_quality_is_explainable_bounded_and_penalizes_clipping_and_blur():
    checker = np.indices((200, 200)).sum(axis=0) % 2
    sharp = np.repeat((checker * 255).astype(np.uint8)[:, :, None], 3, axis=2)
    smooth = np.full((200, 200, 3), 127, dtype=np.uint8)
    landmarks = [[70, 80], [130, 80], [100, 105], [80, 135], [120, 135]]

    good = assess_face_quality(
        sharp,
        [50, 50, 150, 160],
        detection_confidence=0.99,
        landmarks=landmarks,
        pose=[0, 0, 0],
    )
    poor = assess_face_quality(
        smooth,
        [-50, 50, 50, 160],
        detection_confidence=0.6,
        landmarks=[[10, 80]],
        pose=[50, 0, 0],
    )

    assert set(good["components"]) == {
        "size",
        "blur",
        "pose",
        "occlusion",
        "lighting",
        "visibility",
    }
    assert all(0 <= value <= 1 for value in good["components"].values())
    assert good["quality_score"] > poor["quality_score"]
    assert good["components"]["blur"] > poor["components"]["blur"]
    assert good["components"]["visibility"] > poor["components"]["visibility"]
    assert "not a liveness" in good["interpretation"]


def test_track_quality_reports_coverage_gaps_and_component_means():
    rows = [
        {"quality_score": 0.8, "components": {"size": 0.7, "blur": 0.9}},
        {"quality_score": 0.6, "components": {"size": 0.5, "blur": 0.7}},
    ]
    result = aggregate_track_quality(
        component_rows=rows,
        confidences=[0.9, 0.7],
        sample_times_ms=[0, 1000],
        start_ms=0,
        end_ms=2000,
        sample_interval_ms=500,
    )

    assert result["sample_count"] == 2
    assert result["expected_sample_count"] == 5
    assert result["coverage_ratio"] == pytest.approx(0.4)
    assert result["mean_quality"] == pytest.approx(0.7)
    assert result["minimum_quality"] == pytest.approx(0.6)
    assert result["maximum_sample_gap_ms"] == 1000
    assert result["mean_components"]["size"] == pytest.approx(0.6)
