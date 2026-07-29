import numpy as np
import pytest
import soundfile as sf

from studio.engines.base import SegmentDraft, WordTimingDraft
from studio.media import dsp, ffmpeg
from studio.services import channel_audio


def test_channel_layout_labels_and_mode_validation():
    assert channel_audio.source_channel_labels(
        {"channels": 2, "channel_layout": "stereo"}
    ) == ["Left", "Right"]
    assert channel_audio.source_channel_labels(
        {"channels": 3, "channel_layout": "unknown"}
    ) == ["Channel 1", "Channel 2", "Channel 3"]
    assert channel_audio.normalize_channel_mode(None) == "auto"
    assert channel_audio.normalize_channel_mode(" PER_CHANNEL ") == "per_channel"
    with pytest.raises(ValueError, match="channel mode"):
        channel_audio.normalize_channel_mode("guess")
    with pytest.raises(ValueError, match="between 1 and 32"):
        channel_audio.source_channel_labels({"channels": 33})


def test_channel_attribution_namespaces_provider_labels_and_copies_words():
    word = WordTimingDraft("hello", 0, 250)
    source = SegmentDraft(
        0,
        1000,
        "Speaker A / guest",
        words=[word],
    )
    attributed = channel_audio.attribute_channel(
        [source],
        channel_index=1,
        channel_label="Right",
    )
    assert len(attributed) == 1
    assert attributed[0].speaker_label == "CH02_Speaker_A_guest"
    assert attributed[0].channel_index == 1
    assert attributed[0].channel_label == "Right"
    assert attributed[0].words == [word]
    assert attributed[0].words is not source.words


@pytest.mark.parametrize(
    ("index", "label"),
    [
        (None, "Left"),
        (0, None),
        (-1, "Left"),
        (32, "Channel 33"),
        (0, ""),
        (0, "bad\nlabel"),
    ],
)
def test_channel_evidence_is_fail_closed(index, label):
    with pytest.raises(ValueError, match="channel"):
        channel_audio.validate_channel_evidence(index, label)


async def test_ffmpeg_extracts_the_requested_interleaved_channel(tmp_path):
    sample_rate = 16_000
    time = np.arange(sample_rate, dtype=np.float32) / sample_rate
    source_data = np.stack(
        [
            0.1 * np.sin(2 * np.pi * 220 * time),
            0.2 * np.sin(2 * np.pi * 330 * time),
            0.3 * np.sin(2 * np.pi * 440 * time),
        ],
        axis=1,
    )
    source = tmp_path / "three-channel.wav"
    output = tmp_path / "channel-3.wav"
    sf.write(source, source_data, sample_rate, subtype="PCM_16")

    await ffmpeg.transcode_wav_channel(
        source,
        output,
        sample_rate=sample_rate,
        channel_index=2,
    )

    extracted, extracted_rate = dsp.read_wav(output)
    assert extracted_rate == sample_rate
    assert extracted.shape == (sample_rate, 1)
    assert np.max(np.abs(extracted[:, 0] - source_data[:, 2])) < 2e-4


def test_concatenate_slices_selects_each_segments_channel(tmp_path):
    sample_rate = 8_000
    source_data = np.stack(
        [
            np.full(sample_rate, 0.2, dtype=np.float32),
            np.full(sample_rate, -0.6, dtype=np.float32),
        ],
        axis=1,
    )
    source = tmp_path / "stereo.wav"
    output = tmp_path / "speaker.wav"
    sf.write(source, source_data, sample_rate, subtype="PCM_16")

    written_rate, frames = dsp.concatenate_wav_slices(
        [
            (source, 0, 250, 1),
            (source, 250, 500, 0),
        ],
        output,
    )
    joined, _ = dsp.read_wav(output)

    assert written_rate == sample_rate
    assert frames == 4_000
    assert joined.shape == (4_000, 1)
    assert np.allclose(joined[:2_000], -0.6, atol=1e-3)
    assert np.allclose(joined[2_000:], 0.2, atol=1e-3)
