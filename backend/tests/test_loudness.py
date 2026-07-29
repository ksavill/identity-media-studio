import math

import numpy as np
import pytest
import soundfile as sf

from studio.media import ffmpeg
from studio.services import loudness


def test_delivery_presets_are_explicit_and_channel_aware():
    assert loudness.normalize_params({"preset": "podcast"}, channels=1) == {
        "preset": "podcast",
        "integrated_lufs": -19.0,
        "true_peak_dbfs": -1.0,
        "loudness_range_lu": 11.0,
    }
    assert loudness.normalize_params({"preset": "podcast"}, channels=2)[
        "integrated_lufs"
    ] == -16.0
    assert loudness.normalize_params({"preset": "streaming"}, channels=2)[
        "integrated_lufs"
    ] == -14.0
    assert loudness.normalize_params({"preset": "broadcast"}, channels=2)[
        "integrated_lufs"
    ] == -23.0
    assert loudness.normalize_params({"preset": "dialogue"}, channels=2)[
        "integrated_lufs"
    ] == -18.0


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"preset": "unknown"}, "unknown loudness preset"),
        ({"preset": "custom"}, "custom loudness requires"),
        (
            {
                "preset": "custom",
                "integrated_lufs": math.nan,
                "true_peak_dbfs": -1,
                "loudness_range_lu": 10,
            },
            "finite number",
        ),
        ({"preset": "dialogue", "integrated_lufs": -40}, "between -30 and -10"),
        ({"preset": "dialogue", "mystery": 1}, "unknown loudness parameter"),
    ],
)
def test_loudness_parameters_fail_closed(params, message):
    with pytest.raises(ValueError, match=message):
        loudness.normalize_params(params, channels=2)


@pytest.mark.asyncio
async def test_two_pass_render_hits_target_and_preserves_topology(tmp_path):
    sample_rate = 48_000
    seconds = 4
    frames = sample_rate * seconds
    timeline = np.arange(frames, dtype=np.float64) / sample_rate
    envelope = 0.5 + 0.5 * np.sin(2 * np.pi * 0.4 * timeline)
    mono = 0.035 * envelope * np.sin(2 * np.pi * 220 * timeline)
    audio = np.column_stack((mono, mono * 0.8))
    source = tmp_path / "source.wav"
    output = tmp_path / "normalized.wav"
    sf.write(source, audio, sample_rate, subtype="PCM_24")
    targets = {
        "integrated_lufs": -18.0,
        "loudness_range_lu": 9.0,
        "true_peak_dbfs": -1.5,
    }

    first_pass = await ffmpeg.measure_loudness(source, **targets)
    await ffmpeg.render_loudness_normalized(
        source,
        output,
        sample_rate=sample_rate,
        channels=2,
        frames=frames,
        measured=first_pass,
        **targets,
    )
    verification = await ffmpeg.measure_loudness(output, **targets)
    info = sf.info(output)

    assert info.samplerate == sample_rate
    assert info.channels == 2
    assert info.frames == frames
    assert verification["input_i"] == pytest.approx(-18.0, abs=0.7)
    assert verification["input_tp"] <= -1.3


@pytest.mark.asyncio
async def test_loudnorm_rejects_malformed_measurement(monkeypatch, tmp_path):
    async def malformed(_args, *, max_stderr_bytes=256 * 1024):
        del max_stderr_bytes
        return b"", b"no structured report"

    monkeypatch.setattr(ffmpeg, "_run_with_stderr", malformed)
    with pytest.raises(ffmpeg.FfmpegError, match="JSON measurement"):
        await ffmpeg.measure_loudness(
            tmp_path / "input.wav",
            integrated_lufs=-18,
            loudness_range_lu=9,
            true_peak_dbfs=-1.5,
        )
