"""Bounded parameter, pronunciation, and timing tests for dubbing."""

import uuid

import pytest
import soundfile as sf

from studio.media import ffmpeg
from studio.services import dubbing, pronunciations
from tests.conftest import make_wav


def test_dubbing_parameters_are_bounded_and_canonical():
    assert dubbing.normalize_params(None) == {
        "background_mode": "instrumental",
        "background_gain": 1.0,
        "dialogue_gain": 1.0,
        "instructions": "",
        "speech_controls": {},
        "tts_engine": None,
    }
    assert dubbing.normalize_params(
        {
            "background_mode": "dub_only",
            "background_gain": 0.25,
            "dialogue_gain": 1.5,
            "instructions": "  Calm delivery.  ",
            "speech_controls": {
                "pace": 0.9,
                "emotion": "calm",
                "style": "documentary",
            },
            "tts_engine": "provider-tts",
        }
    ) == {
        "background_mode": "dub_only",
        "background_gain": 0.25,
        "dialogue_gain": 1.5,
        "instructions": "Calm delivery.",
        "speech_controls": {
            "pace": 0.9,
            "emotion": "calm",
            "style": "documentary",
        },
        "tts_engine": "provider-tts",
    }

    for invalid in (
        {"background_mode": "original"},
        {"background_gain": -0.1},
        {"dialogue_gain": 2.1},
        {"background_gain": True},
        {"unknown": 1},
    ):
        with pytest.raises(dubbing.DubbingPlanError):
            dubbing.normalize_params(invalid)


def test_tempo_chain_stays_inside_ffmpeg_safe_bounds():
    for tempo in (0.05, 0.25, 0.5, 1, 2, 4, 20):
        chain = ffmpeg._atempo_chain(tempo)
        assert all(0.5 <= factor <= 2 for factor in chain)
        product = 1.0
        for factor in chain:
            product *= factor
        assert product == pytest.approx(tempo)


@pytest.mark.asyncio
async def test_duration_fit_has_exact_target_frames(tmp_path):
    source = make_wav(tmp_path / "carrier.wav", duration_s=1.0, sample_rate=48_000)
    output = tmp_path / "fitted.wav"

    evidence = await ffmpeg.fit_audio_duration(
        source,
        output,
        duration_ms=375,
        sample_rate=48_000,
        channels=1,
    )
    info = sf.info(output)

    assert info.frames == 18_000
    assert info.samplerate == 48_000
    assert info.channels == 1
    assert evidence["target_frames"] == info.frames
    assert evidence["tempo"] == pytest.approx(1_000 / 375, rel=0.01)


def test_frozen_pronunciation_snapshot_must_verify():
    project_id = uuid.UUID("11111111-1111-1111-1111-111111111111")
    entry = {
        "id": "22222222-2222-2222-2222-222222222222",
        "phrase": "IMS",
        "pronunciation": "eye em ess",
        "alphabet": "alias",
        "language": "en",
        "case_sensitive": False,
        "revision": 1,
    }
    snapshot = pronunciations.dictionary_snapshot(
        project_id=project_id,
        revision=4,
        entries=[entry],
    )

    assert (
        pronunciations.validate_snapshot(snapshot, project_id=project_id)["fingerprint"]
        == snapshot["fingerprint"]
    )
    snapshot["entries"][0]["pronunciation"] = "changed"
    with pytest.raises(ValueError, match="fingerprint"):
        pronunciations.validate_snapshot(snapshot, project_id=project_id)
