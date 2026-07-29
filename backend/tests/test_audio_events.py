import numpy as np
import pytest
import soundfile as sf

from studio.engines.audio_events_ast import _category, _silence_events
from studio.engines.base import AudioEventDraft
from studio.services import audio_events


@pytest.mark.parametrize(
    ("label", "category"),
    [
        ("Applause", "applause"),
        ("Clapping", "applause"),
        ("Music", "music"),
        ("Acoustic guitar", "music"),
        ("Speech", "speech"),
        ("Laughter", "laughter"),
        ("Vehicle", "vehicle"),
        ("Dog", "animal"),
        ("Static noise", "noise"),
        ("Door", "other"),
    ],
)
def test_audioset_labels_map_to_stable_review_categories(label, category):
    assert _category(label) == category


def test_event_normalization_clamps_merges_and_preserves_overlapping_categories():
    events = audio_events.normalize_events(
        [
            AudioEventDraft(-100, 1000, "music", "Music", 0.7),
            AudioEventDraft(1200, 2000, "music", "Music", 0.9),
            AudioEventDraft(500, 1500, "applause", "Applause", 0.8),
            AudioEventDraft(4000, 4500, "silence", "Silence", 1.0),
        ],
        duration_ms=4200,
    )
    assert [
        (event.start_ms, event.end_ms, event.category, event.confidence)
        for event in events
    ] == [
        (0, 2000, "music", 0.9),
        (500, 1500, "applause", 0.8),
        (4000, 4200, "silence", 1.0),
    ]
    assert events[0].attributes["merged_windows"] == 2


def test_event_normalization_rejects_invalid_provider_evidence():
    with pytest.raises(ValueError, match="category"):
        audio_events.normalize_events(
            [AudioEventDraft(0, 100, "magic", "Magic", 0.5)],
            duration_ms=100,
        )
    with pytest.raises(ValueError, match="confidence"):
        audio_events.normalize_events(
            [AudioEventDraft(0, 100, "music", "Music", 1.1)],
            duration_ms=100,
        )


def test_deterministic_silence_detector_returns_exact_bounded_regions(tmp_path):
    sample_rate = 16_000
    audio = np.concatenate(
        [
            np.zeros(sample_rate, dtype=np.float32),
            0.2
            * np.sin(
                2
                * np.pi
                * 440
                * np.arange(sample_rate, dtype=np.float32)
                / sample_rate
            ),
            np.zeros(sample_rate // 2, dtype=np.float32),
        ]
    )
    path = tmp_path / "silence.wav"
    sf.write(path, audio, sample_rate, subtype="PCM_16")
    with sf.SoundFile(path) as source:
        events = _silence_events(
            source,
            threshold_dbfs=-50,
            minimum_ms=400,
        )
    assert [(event.start_ms, event.end_ms) for event in events] == [
        (0, 1000),
        (2000, 2500),
    ]
