import numpy as np
import pytest

from studio.services.voice_model_evaluations import (
    VoiceModelEvaluationError,
    normalized_words,
    provider_evidence_contribution,
    voice_similarity,
    word_error_metrics,
)


def test_word_error_metrics_report_standard_error_components():
    metrics = word_error_metrics(
        "The quick brown fox jumps",
        "the quick red fox",
    )

    assert metrics == {
        "wer": 0.4,
        "word_errors": 2,
        "substitutions": 1,
        "deletions": 1,
        "insertions": 0,
        "reference_word_count": 5,
        "hypothesis_word_count": 4,
    }


def test_word_normalization_is_case_and_punctuation_stable():
    assert normalized_words("DON'T stop—today!") == ["don't", "stop", "today"]


def test_voice_similarity_is_bounded_cosine_and_rejects_bad_evidence():
    assert voice_similarity(np.array([1, 0]), np.array([1, 0])) == 1.0
    assert voice_similarity(np.array([1, 0]), np.array([-1, 0])) == -1.0

    with pytest.raises(VoiceModelEvaluationError, match="incompatible"):
        voice_similarity(np.array([1, 0]), np.array([1]))
    with pytest.raises(VoiceModelEvaluationError, match="non-finite"):
        voice_similarity(np.array([1, np.nan]), np.array([1, 0]))


def test_provider_evidence_never_hides_external_promotion_gates():
    evidence = provider_evidence_contribution(
        params={
            "quality_context": {
                "language": "en",
                "recording_condition": "studio",
                "evaluation_cohort": "held-out",
            }
        },
        candidate_metrics={"A": {"wer": 0.1, "voice_similarity": 0.82}},
        aggregate={
            "blind_rating_count": 2,
            "candidates": {
                "A": {
                    "dimensions": {
                        "naturalness": 4,
                        "intelligibility": 4.5,
                        "identity_similarity": 4,
                        "artifact_freedom": 3.5,
                        "timing": 5,
                    }
                }
            },
        },
        revealed=True,
    )

    assert evidence["complete_for_voice_quality_scope"] is True
    assert evidence["missing"] == []
    assert "safety_pass_rate" in evidence["external_provider_promotion_gates"]
