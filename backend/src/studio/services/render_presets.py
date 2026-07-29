"""Declared sequence delivery profiles shared by API and worker."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class SequenceRenderPreset:
    id: str
    label: str
    category: str
    description: str
    output_kind: str
    width: int | None
    height: int | None
    extension: str
    content_type: str
    intermediate_extension: str
    video_codec: str
    video_crf: int | None
    audio_codec: str
    audio_bitrate: str | None


_PRESETS = (
    SequenceRenderPreset(
        id="source_size",
        label="Source-size master",
        category="master",
        description="Sequence dimensions, H.264/AAC, suitable for ordinary delivery.",
        output_kind="video",
        width=None,
        height=None,
        extension="mp4",
        content_type="video/mp4",
        intermediate_extension="mp4",
        video_codec="libx264",
        video_crf=20,
        audio_codec="aac",
        audio_bitrate="192k",
    ),
    SequenceRenderPreset(
        id="review_720p",
        label="Review 720p",
        category="review",
        description="1280×720 browser review copy with efficient H.264/AAC.",
        output_kind="video",
        width=1280,
        height=720,
        extension="mp4",
        content_type="video/mp4",
        intermediate_extension="mp4",
        video_codec="libx264",
        video_crf=23,
        audio_codec="aac",
        audio_bitrate="160k",
    ),
    SequenceRenderPreset(
        id="web_1080p",
        label="Web 1080p",
        category="web",
        description="1920×1080 browser-ready H.264/AAC delivery.",
        output_kind="video",
        width=1920,
        height=1080,
        extension="mp4",
        content_type="video/mp4",
        intermediate_extension="mp4",
        video_codec="libx264",
        video_crf=20,
        audio_codec="aac",
        audio_bitrate="192k",
    ),
    SequenceRenderPreset(
        id="archive_master",
        label="Archival lossless master",
        category="archive",
        description="Sequence-size FFV1 lossless video and 24-bit PCM audio in Matroska.",
        output_kind="video",
        width=None,
        height=None,
        extension="mkv",
        content_type="video/x-matroska",
        intermediate_extension="mkv",
        video_codec="ffv1",
        video_crf=None,
        audio_codec="pcm_s24le",
        audio_bitrate=None,
    ),
    SequenceRenderPreset(
        id="social_vertical_1080",
        label="Social vertical 9:16",
        category="social",
        description="1080×1920 H.264/AAC with fit-and-pad framing.",
        output_kind="video",
        width=1080,
        height=1920,
        extension="mp4",
        content_type="video/mp4",
        intermediate_extension="mp4",
        video_codec="libx264",
        video_crf=20,
        audio_codec="aac",
        audio_bitrate="192k",
    ),
    SequenceRenderPreset(
        id="social_square_1080",
        label="Social square 1:1",
        category="social",
        description="1080×1080 H.264/AAC with fit-and-pad framing.",
        output_kind="video",
        width=1080,
        height=1080,
        extension="mp4",
        content_type="video/mp4",
        intermediate_extension="mp4",
        video_codec="libx264",
        video_crf=20,
        audio_codec="aac",
        audio_bitrate="192k",
    ),
    SequenceRenderPreset(
        id="proxy_540p",
        label="Lightweight proxy 540p",
        category="proxy",
        description="960×540 lower-bandwidth H.264/AAC editing/review copy.",
        output_kind="video",
        width=960,
        height=540,
        extension="mp4",
        content_type="video/mp4",
        intermediate_extension="mp4",
        video_codec="libx264",
        video_crf=28,
        audio_codec="aac",
        audio_bitrate="96k",
    ),
    SequenceRenderPreset(
        id="audio_only",
        label="Audio-only AAC",
        category="audio",
        description="256 kb/s stereo AAC in an M4A delivery without video.",
        output_kind="audio",
        width=960,
        height=540,
        extension="m4a",
        content_type="audio/mp4",
        intermediate_extension="mp4",
        video_codec="libx264",
        video_crf=28,
        audio_codec="aac",
        audio_bitrate="256k",
    ),
)

_BY_ID = {preset.id: preset for preset in _PRESETS}


def list_presets() -> list[dict]:
    return [asdict(preset) for preset in _PRESETS]


def get_preset(preset_id: str) -> SequenceRenderPreset:
    try:
        return _BY_ID[preset_id]
    except KeyError:
        raise ValueError(f"unknown sequence render preset {preset_id!r}") from None
