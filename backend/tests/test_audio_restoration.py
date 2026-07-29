import numpy as np
import pytest
import soundfile as sf

from studio.services import audio_restoration


def _tone_amplitude(audio: np.ndarray, sample_rate: int, frequency: float) -> float:
    time = np.arange(audio.shape[0], dtype=np.float64) / sample_rate
    basis = np.exp(-2j * np.pi * frequency * time)
    return float(2 * np.abs(np.dot(audio.astype(np.float64), basis)) / audio.shape[0])


def test_restoration_parameter_contract_is_bounded_and_preset_driven():
    normalized = audio_restoration.normalize_params(
        {
            "preset": "remove_hum",
            "hum_frequency": 50,
            "hum_harmonics": 3,
        }
    )
    assert normalized["preset"] == "remove_hum"
    assert normalized["hum_frequency"] == 50
    assert normalized["hum_harmonics"] == 3
    assert normalized["denoise_strength"] == 0

    with pytest.raises(ValueError, match="preset"):
        audio_restoration.normalize_params({"preset": "magic"})
    with pytest.raises(ValueError, match="denoise strength"):
        audio_restoration.normalize_params(
            {"preset": "denoise", "denoise_strength": 1.1}
        )
    with pytest.raises(ValueError, match="hum frequency"):
        audio_restoration.normalize_params(
            {"preset": "remove_hum", "hum_frequency": 40}
        )


def test_hum_removal_attenuates_mains_without_erasing_speech_band():
    sample_rate = 16_000
    time = np.arange(sample_rate * 4, dtype=np.float32) / sample_rate
    hum = 0.2 * np.sin(2 * np.pi * 60 * time)
    speech_tone = 0.15 * np.sin(2 * np.pi * 440 * time)
    source = (hum + speech_tone)[:, None]

    restored, report = audio_restoration.restore_array(
        source,
        sample_rate,
        {
            "preset": "remove_hum",
            "hum_frequency": 60,
            "hum_harmonics": 1,
            "hum_q": 25,
        },
    )

    assert _tone_amplitude(restored[:, 0], sample_rate, 60) < (
        _tone_amplitude(source[:, 0], sample_rate, 60) * 0.12
    )
    assert _tone_amplitude(restored[:, 0], sample_rate, 440) > (
        _tone_amplitude(source[:, 0], sample_rate, 440) * 0.97
    )
    assert report["hum_notches_hz"] == [60.0]


def test_declipping_repairs_short_saturated_runs_and_discloses_long_ones():
    sample_rate = 16_000
    time = np.arange(sample_rate, dtype=np.float32) / sample_rate
    clipped = np.clip(1.4 * np.sin(2 * np.pi * 220 * time), -1, 1)[:, None]
    clipped[4_000:4_800] = 1

    restored, report = audio_restoration.restore_array(
        clipped,
        sample_rate,
        {
            "preset": "declip",
            "clip_threshold": 0.985,
            "max_clip_ms": 10,
        },
    )

    assert report["repaired_clipped_samples"] > 0
    assert report["unrepaired_clipped_runs"] >= 1
    assert np.count_nonzero(np.abs(restored) >= 0.985) < np.count_nonzero(
        np.abs(clipped) >= 0.985
    )
    assert np.isfinite(restored).all()


def test_denoise_reduces_noise_floor_while_retaining_the_speech_tone():
    sample_rate = 16_000
    rng = np.random.default_rng(7)
    time = np.arange(sample_rate * 3, dtype=np.float32) / sample_rate
    noise = rng.normal(0, 0.035, time.shape).astype(np.float32)
    speech = np.zeros_like(time)
    speech[sample_rate:] = 0.25 * np.sin(
        2 * np.pi * 440 * time[sample_rate:]
    )
    source = (speech + noise)[:, None]

    restored, _report = audio_restoration.restore_array(
        source,
        sample_rate,
        {"preset": "denoise", "denoise_strength": 0.7},
    )

    input_noise_rms = float(np.sqrt(np.mean(np.square(source[:sample_rate]))))
    output_noise_rms = float(np.sqrt(np.mean(np.square(restored[:sample_rate]))))
    assert output_noise_rms < input_noise_rms * 0.65
    assert _tone_amplitude(restored[sample_rate:, 0], sample_rate, 440) > 0.16


def test_dereverberation_reduces_late_tail_relative_to_direct_energy():
    sample_rate = 16_000
    source = np.zeros((sample_rate * 2, 1), dtype=np.float32)
    onset = sample_rate // 4
    tail = np.exp(-np.arange(sample_rate) / (sample_rate * 0.22)).astype(np.float32)
    source[onset : onset + tail.size, 0] = tail

    restored, _report = audio_restoration.restore_array(
        source,
        sample_rate,
        {"preset": "dereverb", "dereverb_strength": 0.75},
    )

    early = slice(onset, onset + int(0.05 * sample_rate))
    late = slice(onset + int(0.3 * sample_rate), onset + int(0.8 * sample_rate))
    source_ratio = float(np.sum(np.square(source[late])) / np.sum(np.square(source[early])))
    output_ratio = float(
        np.sum(np.square(restored[late])) / np.sum(np.square(restored[early]))
    )
    assert output_ratio < source_ratio * 0.8


def test_file_restoration_is_chunk_bounded_and_topology_preserving(tmp_path):
    sample_rate = 8_000
    frames = int(sample_rate * (audio_restoration.CHUNK_SECONDS + 0.25))
    time = np.arange(frames, dtype=np.float32) / sample_rate
    source_data = np.stack(
        [
            0.15 * np.sin(2 * np.pi * 60 * time),
            0.10 * np.sin(2 * np.pi * 120 * time),
        ],
        axis=1,
    )
    source = tmp_path / "source.wav"
    output = tmp_path / "restored.wav"
    sf.write(source, source_data, sample_rate, subtype="PCM_16")

    report = audio_restoration.restore_file(
        source,
        output,
        {
            "preset": "remove_hum",
            "hum_frequency": 60,
            "hum_harmonics": 2,
        },
    )
    info = sf.info(output)

    assert info.samplerate == sample_rate
    assert info.channels == 2
    assert info.frames == frames
    assert report["frames"] == frames
    assert report["channels"] == 2
    assert report["generative"] is False
    assert report["operations"] == ["hum_removal"]
    assert report["input_metrics"]["rms_dbfs"] > report["output_metrics"]["rms_dbfs"]
