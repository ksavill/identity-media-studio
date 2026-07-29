from types import SimpleNamespace

import pytest

from studio.engines.asr_faster_whisper import (
    FasterWhisperAsr,
    _log_probability,
    _probability,
)
from studio.engines.base import SegmentDraft, WordTimingDraft
from studio.engines.openai_audio import _transcription_confidence
from studio.services.provider_routing import evaluation_requirement
from studio.services.word_alignment import (
    validated_word_timings,
    word_timings_from_aligned_word_spans,
    word_timings_from_token_spans,
)


def test_local_asr_confidence_normalizes_word_and_log_probability_evidence():
    assert _probability(1.2) == 1.0
    assert _probability(-0.1) == 0.0
    assert _probability(None) is None
    assert _log_probability(-0.69314718056) == pytest.approx(0.5)


def test_alignment_provider_evaluation_requires_boundary_accuracy_and_coverage():
    requirement = evaluation_requirement("alignment")
    assert {
        "word_boundary_mae_ms",
        "alignment_coverage",
        "latency_ms_p95",
        "peak_memory_mb",
    } <= set(requirement["required_metrics"])
    assert requirement["required_cohort_dimensions"] == [
        "language",
        "recording_condition",
    ]


def test_remote_asr_confidence_accepts_direct_or_token_log_probability_evidence():
    assert _transcription_confidence({"confidence": 0.72}) == 0.72
    assert _transcription_confidence(
        {"logprobs": [{"logprob": -0.69314718056}, {"logprob": -0.69314718056}]}
    ) == pytest.approx(0.5)
    assert _transcription_confidence({"text": "unscored"}) is None


def test_word_timing_evidence_is_bounded_and_serializable():
    words = [
        WordTimingDraft("hello", 100, 300, 0.9, "model_timestamp", "asr"),
        WordTimingDraft("world", 320, 600, 0.8, "forced_alignment", "aligner"),
    ]
    output = validated_word_timings(
        words,
        segment_start_ms=100,
        segment_end_ms=700,
    )
    assert [word["text"] for word in output] == ["hello", "world"]
    assert output[1]["alignment"] == "forced_alignment"
    with pytest.raises(ValueError, match="contained"):
        validated_word_timings(
            [WordTimingDraft("outside", 0, 200)],
            segment_start_ms=100,
            segment_end_ms=700,
        )


def test_forced_alignment_collapses_character_spans_into_original_words():
    spans = [
        SimpleNamespace(start=0, end=1, score=0.8),
        SimpleNamespace(start=1, end=2, score=1.0),
        SimpleNamespace(start=2, end=3, score=1.0),
        SimpleNamespace(start=3, end=4, score=0.7),
        SimpleNamespace(start=4, end=5, score=0.9),
    ]
    words = word_timings_from_token_spans(
        original_words=["Hi", "all"],
        token_labels=["h", "i", "|", "a", "l"],
        token_spans=spans,
        emission_frames=5,
        segment_start_ms=1_000,
        segment_end_ms=2_000,
        engine_id="forced",
    )
    assert [(word.text, word.start_ms, word.end_ms) for word in words] == [
        ("Hi", 1_000, 1_400),
        ("all", 1_600, 2_000),
    ]
    assert words[0].confidence == pytest.approx(0.9)
    assert all(word.alignment == "forced_alignment" for word in words)


def test_high_level_forced_alignment_converts_grouped_word_spans():
    words = word_timings_from_aligned_word_spans(
        original_words=["Hi", "all"],
        word_spans=[
            [
                SimpleNamespace(start=0, end=1, score=0.8),
                SimpleNamespace(start=1, end=3, score=1.0),
            ],
            [
                SimpleNamespace(start=3, end=4, score=0.6),
                SimpleNamespace(start=4, end=5, score=0.9),
            ],
        ],
        emission_frames=5,
        segment_start_ms=1_000,
        segment_end_ms=2_000,
        engine_id="forced",
    )
    assert [(word.text, word.start_ms, word.end_ms) for word in words] == [
        ("Hi", 1_000, 1_600),
        ("all", 1_600, 2_000),
    ]
    assert words[0].confidence == pytest.approx((0.8 + 2.0) / 3)


def test_faster_whisper_words_follow_diarized_midpoints_and_keep_absolute_time(monkeypatch):
    model_segment = SimpleNamespace(
        start=0.0,
        end=2.0,
        text="Hello world",
        avg_logprob=-0.1,
        words=[
            SimpleNamespace(start=0.1, end=0.4, word="Hello", probability=0.9),
            SimpleNamespace(start=1.2, end=1.6, word=" world", probability=0.8),
        ],
    )
    model = SimpleNamespace(
        transcribe=lambda *_args, **_kwargs: (iter([model_segment]), SimpleNamespace())
    )
    engine = FasterWhisperAsr()
    monkeypatch.setattr(engine, "_load", lambda _size: model)
    output = engine.transcribe(
        SimpleNamespace(),
        [
            SegmentDraft(0, 1_000, "speaker-a"),
            SegmentDraft(1_000, 2_000, "speaker-b"),
        ],
        {},
        {},
    )
    assert [segment.text for segment in output] == ["Hello", "world"]
    assert output[0].words[0].start_ms == 100
    assert output[1].words[0].start_ms == 1_200
    assert output[1].words[0].engine_id == "faster-whisper"
