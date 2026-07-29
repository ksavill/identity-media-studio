"""Replacement pipeline with the stub VC engine: only target spans change, RMS is
preserved, and overlaps are skipped per policy."""

import numpy as np
import pytest

from studio.engines.base import VoiceProfileData
from studio.media import dsp
from studio.services import replacement
from tests.conftest import make_wav
from tests.stub_engines import StubVc


@pytest.fixture
def profile():
    return VoiceProfileData(id="p1", name="test-voice", reference_wav=None, artifacts={})


async def test_replaces_only_target_spans(tmp_path, profile):
    stem = make_wav(tmp_path / "stem.wav", duration_s=6.0, amplitudes=(0.3, 0.3))
    out = tmp_path / "out.wav"
    # stub_gain -1 inverts the signal (same RMS, opposite phase) — detectable, RMS-neutral.
    report = await replacement.render_replacement(
        vocal_stem=stem,
        instrumental_stem=None,
        target_segments_ms=[(2000, 4000)],
        other_segments_ms=[],
        vc_engine=StubVc(),
        profile=profile,
        params={"stub_gain": -1.0, "pad_ms": 0, "crossfade_ms": 20},
        secrets={},
        work_dir=tmp_path,
        out_path=out,
    )
    original, sr = dsp.read_wav(stem)
    rendered, _ = dsp.read_wav(out)
    n = min(len(original), len(rendered))
    original, rendered = original[:n], rendered[:n]

    a, b = 2 * sr, 4 * sr
    fade = int(0.02 * sr) + 8
    untouched_before = np.abs(rendered[: a - 1] - original[: a - 1]).max()
    untouched_after = np.abs(rendered[b + 1 :] - original[b + 1 :]).max()
    assert untouched_before < 1e-3 and untouched_after < 1e-3

    mid = slice(a + fade, b - fade)
    assert np.abs(rendered[mid] + original[mid]).max() < 0.02  # inverted in the span
    assert report["spans_converted"] == 1
    # RMS preserved by match_rms
    assert abs(dsp.rms(rendered[mid]) - dsp.rms(original[mid])) < 0.01


async def test_overlap_policy_skip(tmp_path, profile):
    stem = make_wav(tmp_path / "stem2.wav", duration_s=6.0, amplitudes=(0.3, 0.3))
    out = tmp_path / "out2.wav"
    report = await replacement.render_replacement(
        vocal_stem=stem,
        instrumental_stem=None,
        target_segments_ms=[(2000, 4000)],
        other_segments_ms=[(3800, 4500)],  # another speaker overlaps the target span
        vc_engine=StubVc(),
        profile=profile,
        params={"stub_gain": -1.0},
        secrets={},
        work_dir=tmp_path,
        out_path=out,
    )
    original, _ = dsp.read_wav(stem)
    rendered, _ = dsp.read_wav(out)
    n = min(len(original), len(rendered))
    assert report["spans_converted"] == 0
    assert report["skipped_overlaps"], "overlapping span must be reported"
    assert np.abs(rendered[:n] - original[:n]).max() < 1e-3  # untouched output


async def test_short_segments_dropped(tmp_path, profile):
    stem = make_wav(tmp_path / "stem3.wav", duration_s=6.0, amplitudes=(0.3, 0.3))
    out = tmp_path / "out3.wav"
    report = await replacement.render_replacement(
        vocal_stem=stem,
        instrumental_stem=None,
        target_segments_ms=[(1000, 1150)],  # below the 300 ms floor
        other_segments_ms=[],
        vc_engine=StubVc(),
        profile=profile,
        params={},
        secrets={},
        work_dir=tmp_path,
        out_path=out,
    )
    assert report["spans_converted"] == 0
    assert report["skipped_short"] == [[1000, 1150]]


async def test_all_spans_are_dispatched_as_one_batch(tmp_path, profile):
    stem = make_wav(tmp_path / "batch-stem.wav", duration_s=6.0, amplitudes=(0.3, 0.3))

    class BatchVc(StubVc):
        batches = 0
        pair_count = 0

        def convert_batch(self, pairs, profile, params, secrets):
            self.batches += 1
            self.pair_count += len(pairs)
            super().convert_batch(pairs, profile, params, secrets)

    engine = BatchVc()
    report = await replacement.render_replacement(
        vocal_stem=stem,
        instrumental_stem=None,
        target_segments_ms=[(500, 1500), (3000, 4000)],
        other_segments_ms=[],
        vc_engine=engine,
        profile=profile,
        params={"pad_ms": 0},
        secrets={},
        work_dir=tmp_path,
        out_path=tmp_path / "batch-out.wav",
    )

    assert engine.batches == 1
    assert engine.pair_count == 2
    assert report["spans_converted"] == 2


async def test_channel_targeted_replacement_preserves_every_other_channel(tmp_path, profile):
    sample_rate = 16_000
    time = np.arange(sample_rate * 3, dtype=np.float32) / sample_rate
    original = np.stack(
        [
            0.15 * np.sin(2 * np.pi * 220 * time),
            0.30 * np.sin(2 * np.pi * 330 * time),
        ],
        axis=1,
    )
    stem = tmp_path / "channel-stem.wav"
    dsp.write_wav(stem, original, sample_rate)
    out = tmp_path / "channel-out.wav"

    report = await replacement.render_replacement(
        vocal_stem=stem,
        instrumental_stem=None,
        target_segments_ms=[(1000, 2000)],
        other_segments_ms=[],
        vc_engine=StubVc(),
        profile=profile,
        params={"stub_gain": -1.0, "pad_ms": 0, "crossfade_ms": 10},
        secrets={},
        work_dir=tmp_path,
        out_path=out,
        target_channel_index=1,
    )

    source, _ = dsp.read_wav(stem)
    rendered, _ = dsp.read_wav(out)
    assert np.max(np.abs(rendered[:, 0] - source[:, 0])) < 1e-3
    midpoint = slice(int(1.1 * sample_rate), int(1.9 * sample_rate))
    assert np.max(np.abs(rendered[midpoint, 1] + source[midpoint, 1])) < 0.02
    assert report["target_channel_index"] == 1
    assert report["target_channel_number"] == 2
