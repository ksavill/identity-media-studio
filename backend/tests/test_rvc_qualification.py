import numpy as np
import pytest
import soundfile as sf

from studio.services.rvc_qualification import build_report, inspect_audio


def _wav(path, *, seconds=1.0, amplitude=0.2, sample_rate=16_000):
    time = np.arange(round(seconds * sample_rate), dtype=np.float32) / sample_rate
    audio = amplitude * np.sin(2 * np.pi * 220 * time)
    sf.write(path, audio, sample_rate, subtype="FLOAT")
    return path


def test_audio_inspection_and_qualification_accept_healthy_conversion(tmp_path):
    source = _wav(tmp_path / "source.wav")
    output = _wav(tmp_path / "converted.wav", amplitude=0.18)

    evidence = inspect_audio(output)
    report = build_report(
        [(source, output)],
        cold_elapsed_seconds=1.5,
        warm_elapsed_seconds=0.5,
        warm_elapsed_runs_seconds=[0.4, 0.6],
        peak_memory_mb=1024,
        device="cuda:0",
        model_loads=1,
    )

    assert evidence["finite"] is True
    assert evidence["rms"] > 0.1
    assert report["passed"] is True
    assert report["summary"]["warm_real_time_factor"] == 0.5
    assert report["summary"]["warm_real_time_factor_p95"] == pytest.approx(0.59)
    assert report["summary"]["peak_memory_mb"] == 1024
    assert report["issues"] == []


def test_qualification_rejects_silent_drifted_and_slow_output(tmp_path):
    source = _wav(tmp_path / "source.wav", seconds=1.0)
    output = _wav(tmp_path / "converted.wav", seconds=0.5, amplitude=0.0)

    report = build_report(
        [(source, output)],
        cold_elapsed_seconds=2.0,
        warm_elapsed_seconds=1.5,
        device="cpu",
        model_loads=1,
    )

    assert report["passed"] is False
    assert {issue["code"] for issue in report["issues"]} == {
        "duration_drift",
        "silent_output",
        "warm_rtf",
    }


def test_qualification_requires_pairs(tmp_path):
    with pytest.raises(ValueError, match="at least one"):
        build_report(
            [],
            cold_elapsed_seconds=0,
            warm_elapsed_seconds=0,
            device="cpu",
            model_loads=0,
        )
