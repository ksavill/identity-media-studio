import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from studio.services import synthetic_audio

SECRET = "unit-test-synthetic-audio-secret"


def _speech_like(path: Path, *, duration_s: float = 4.0, sample_rate: int = 48_000) -> Path:
    rng = np.random.default_rng(42)
    t = np.arange(round(duration_s * sample_rate), dtype=np.float64) / sample_rate
    envelope = 0.35 + 0.65 * np.square(np.sin(2 * np.pi * 2.7 * t))
    signal = (
        0.11 * np.sin(2 * np.pi * 173 * t)
        + 0.035 * np.sin(2 * np.pi * 347 * t)
        + 0.008 * rng.standard_normal(t.shape[0])
    ) * envelope
    sf.write(path, signal.astype(np.float32), sample_rate, subtype="PCM_16")
    return path


def test_embed_detects_and_authenticates_disclosure(tmp_path):
    path = _speech_like(tmp_path / "synthetic.wav")
    claim = synthetic_audio.embed(
        path,
        secret=SECRET,
        disclosure="Synthetic speech for a unit-test output.",
        context={"render_id": "render-1", "identity_id": "identity-1"},
    )

    report = synthetic_audio.detect(path, secret=SECRET, claim=claim)

    assert report["status"] == "verified"
    assert report["signal_detected"] is True
    assert report["claim_valid"] is True
    assert report["confidence"] > 0.5
    assert report["watermark_id"] == claim["watermark_id"]
    assert claim["signal"]["post_write_z_score"] >= synthetic_audio.DETECTION_Z_THRESHOLD


def test_detector_does_not_label_unmarked_audio(tmp_path):
    path = _speech_like(tmp_path / "source.wav")

    report = synthetic_audio.detect(path, secret=SECRET)

    assert report["status"] == "no_marker"
    assert report["signal_detected"] is False
    assert report["claim_valid"] is None


def test_detector_separates_signal_from_tampered_claim(tmp_path):
    path = _speech_like(tmp_path / "tampered.wav")
    claim = synthetic_audio.embed(
        path,
        secret=SECRET,
        context={"render_id": "render-2"},
    )
    claim["disclosure"] = "A tampered disclosure that was never signed."

    report = synthetic_audio.detect(path, secret=SECRET, claim=claim)

    assert report["status"] == "signal_detected_invalid_claim"
    assert report["signal_detected"] is True
    assert report["claim_valid"] is False


def test_detector_finds_marker_after_leading_trim(tmp_path):
    path = _speech_like(tmp_path / "trimmed.wav", duration_s=5)
    claim = synthetic_audio.embed(path, secret=SECRET, context={"render_id": "render-3"})
    audio, rate = sf.read(path, dtype="float32", always_2d=True)
    sf.write(path, audio[1373:], rate, subtype="PCM_16")

    report = synthetic_audio.detect(path, secret=SECRET, claim=claim)

    assert report["status"] == "verified"
    assert report["phase"] != 0


def test_short_audio_fails_closed(tmp_path):
    path = _speech_like(tmp_path / "short.wav", duration_s=0.05)

    try:
        synthetic_audio.embed(path, secret=SECRET, context={"render_id": "too-short"})
    except synthetic_audio.SyntheticAudioError as exc:
        assert "too short" in str(exc)
    else:  # pragma: no cover - defensive
        raise AssertionError("short synthetic output should fail closed")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_marker_survives_aac_delivery_transcode(tmp_path):
    marked = _speech_like(tmp_path / "marked.wav", duration_s=6)
    encoded = tmp_path / "delivery.m4a"
    decoded = tmp_path / "decoded.wav"
    claim = synthetic_audio.embed(marked, secret=SECRET, context={"render_id": "aac"})
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(marked),
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(encoded),
        ],
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(encoded),
            "-ar",
            "48000",
            "-ac",
            "1",
            str(decoded),
        ],
        check=True,
    )

    report = synthetic_audio.detect(decoded, secret=SECRET, claim=claim)

    assert report["status"] == "verified"
    assert report["confidence"] > 0.8


def test_streaming_marker_is_continuous_across_frames(tmp_path):
    source = _speech_like(tmp_path / "stream-source.wav", duration_s=4)
    audio, rate = sf.read(source, dtype="float32", always_2d=True)
    raw = np.rint(audio[:, 0] * 32767).astype("<i2").tobytes()
    watermarker = synthetic_audio.StreamingWatermarker(
        secret=SECRET,
        sample_rate=rate,
    )
    block_bytes = rate // 4 * 2
    marked = b"".join(
        watermarker.process_pcm16(raw[offset : offset + block_bytes])
        for offset in range(0, len(raw), block_bytes)
    )
    output = tmp_path / "stream-recording.wav"
    sf.write(
        output,
        np.frombuffer(marked, dtype="<i2").astype(np.float32) / 32768.0,
        rate,
        subtype="PCM_16",
    )
    claim = watermarker.claim(context={"session_id": "stream-1"})

    report = synthetic_audio.detect(output, secret=SECRET, claim=claim)

    assert report["status"] == "verified"
    assert watermarker.frames_marked == audio.shape[0]
