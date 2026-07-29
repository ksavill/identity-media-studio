"""Blind voice-model rating validation, aggregation, and metric tests."""

from types import SimpleNamespace

import numpy as np
import pytest

from studio.services import voice_model_evaluations as evaluations


def _rating(label: str, value: int) -> dict:
    return {
        "label": label,
        **{dimension: value for dimension in evaluations.DIMENSIONS},
    }


def test_rating_requires_every_blind_candidate_and_bounded_dimensions():
    normalized = evaluations.validate_ratings(
        {"A", "B"},
        [_rating("b", 4), _rating("a", 3)],
        "a",
    )
    assert [row["label"] for row in normalized] == ["A", "B"]

    with pytest.raises(evaluations.VoiceModelEvaluationError, match="every"):
        evaluations.validate_ratings({"A", "B"}, [_rating("A", 3)], "A")
    invalid = _rating("A", 3)
    invalid["naturalness"] = 6
    with pytest.raises(evaluations.VoiceModelEvaluationError, match="naturalness"):
        evaluations.validate_ratings({"A", "B"}, [invalid, _rating("B", 3)], "A")
    with pytest.raises(evaluations.VoiceModelEvaluationError, match="preferred"):
        evaluations.validate_ratings(
            {"A", "B"},
            [_rating("A", 3), _rating("B", 3)],
            "C",
        )


def test_aggregate_keeps_blind_count_preferences_and_dimension_means():
    rows = [
        SimpleNamespace(
            blind=True,
            ratings=[_rating("A", 5), _rating("B", 2)],
            preferred_label="A",
        ),
        SimpleNamespace(
            blind=False,
            ratings=[_rating("A", 3), _rating("B", 4)],
            preferred_label="TIE",
        ),
    ]
    aggregate = evaluations.aggregate_ratings(["A", "B"], rows)

    assert aggregate["rating_count"] == 2
    assert aggregate["blind_rating_count"] == 1
    assert aggregate["candidates"]["A"]["overall"] == 4
    assert aggregate["candidates"]["B"]["overall"] == 3
    assert aggregate["candidates"]["A"]["preference_count"] == 1
    assert aggregate["tie_count"] == 1


def test_output_metrics_are_deterministic_technical_evidence_only():
    sample_rate = 48_000
    time = np.arange(sample_rate, dtype=np.float32) / sample_rate
    audio = (0.1 * np.sin(2 * np.pi * 220 * time))[:, None]

    first = evaluations.output_metrics(audio, sample_rate)
    second = evaluations.output_metrics(audio, sample_rate)

    assert first == second
    assert first["duration_seconds"] == 1
    assert first["sample_rate"] == sample_rate
    assert first["clipping_fraction"] == 0
    assert first["scope"] == "technical_output_evidence_not_perceptual_quality"


def test_canonical_hash_is_order_independent_for_object_keys():
    assert evaluations.canonical_hash({"b": 2, "a": 1}) == evaluations.canonical_hash(
        {"a": 1, "b": 2}
    )
