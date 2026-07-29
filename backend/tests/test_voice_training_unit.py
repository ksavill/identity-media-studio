"""Deterministic voice-training quality scoring and selection tests."""

import numpy as np

from studio.db.models import VoiceTrainingSample
from studio.services import voice_training


def _tone(seconds: float = 8.0, sample_rate: int = 24_000, amplitude: float = 0.12):
    time = np.arange(round(seconds * sample_rate), dtype=np.float32) / sample_rate
    return (amplitude * np.sin(2 * np.pi * 220 * time))[:, None], sample_rate


def test_clean_confirmed_sample_is_explainable_and_recommended():
    data, sample_rate = _tone()
    result = voice_training.score_audio_sample(
        data,
        sample_rate,
        diarization_confidence=0.98,
        transcription_confidence=0.95,
        overlap=False,
        human_segment=True,
    )

    assert result["eligible"] is True
    assert result["recommended"] is True
    assert result["score"] >= voice_training.RECOMMENDED_SCORE
    assert result["grade"] in {"excellent", "good"}
    assert result["metrics"]["scorer_version"] == voice_training.SCORER_VERSION
    assert set(result["metrics"]["components"]) == {
        "duration",
        "level",
        "acoustic",
        "diarization",
        "transcription",
        "source",
    }


def test_overlap_silence_and_clipping_fail_closed():
    clean, sample_rate = _tone()
    overlap = voice_training.score_audio_sample(
        clean,
        sample_rate,
        diarization_confidence=0.99,
        transcription_confidence=0.99,
        overlap=True,
        human_segment=True,
    )
    silence = voice_training.score_audio_sample(
        np.zeros_like(clean),
        sample_rate,
        diarization_confidence=0.99,
        transcription_confidence=0.99,
        overlap=False,
        human_segment=True,
    )
    clipped = voice_training.score_audio_sample(
        np.ones_like(clean),
        sample_rate,
        diarization_confidence=0.99,
        transcription_confidence=0.99,
        overlap=False,
        human_segment=True,
    )

    assert overlap["eligible"] is False
    assert "overlapping_speech" in overlap["warnings"]
    assert silence["eligible"] is False
    assert "excess_silence" in silence["warnings"]
    assert clipped["eligible"] is False
    assert "clipping" in clipped["warnings"]


def test_score_is_deterministic_and_selection_never_broadens_eligibility():
    data, sample_rate = _tone()
    kwargs = {
        "diarization_confidence": 0.8,
        "transcription_confidence": 0.75,
        "overlap": False,
        "human_segment": False,
    }
    assert voice_training.score_audio_sample(data, sample_rate, **kwargs) == (
        voice_training.score_audio_sample(data, sample_rate, **kwargs)
    )

    sample = VoiceTrainingSample(
        active=True,
        eligible=False,
        recommended=True,
        selection="included",
    )
    assert voice_training.is_selected(sample) is False
    sample.eligible = True
    assert voice_training.is_selected(sample) is True
    sample.selection = "excluded"
    assert voice_training.is_selected(sample) is False
