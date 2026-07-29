"""Technical conformance checks for rendered sequence deliveries."""

from __future__ import annotations

from typing import Any

from studio.services.render_presets import SequenceRenderPreset

_FFMPEG_CODEC_NAMES = {
    "libx264": "h264",
    "ffv1": "ffv1",
    "aac": "aac",
    "pcm_s24le": "pcm_s24le",
}

_FFPROBE_CONTAINER_NAMES = {
    "mp4": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    "m4a": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    "mkv": {"matroska", "webm"},
}


def _integer(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _duration_ms(probe: dict) -> int | None:
    value = (probe.get("format") or {}).get("duration")
    if value is None:
        streams = probe.get("streams") or []
        value = next((stream.get("duration") for stream in streams if stream.get("duration")), None)
    try:
        return round(float(value) * 1000)
    except (TypeError, ValueError):
        return None


def validate_render_probe(
    probe: dict,
    profile: SequenceRenderPreset,
    *,
    expected_width: int,
    expected_height: int,
    expected_duration_ms: int,
    expected_audio_sample_rate: int,
    duration_tolerance_ms: int,
) -> dict:
    streams = list(probe.get("streams") or [])
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
    observed_duration_ms = _duration_ms(probe)
    observed = {
        "container": (probe.get("format") or {}).get("format_name"),
        "duration_ms": observed_duration_ms,
        "video_codec": video.get("codec_name") if video else None,
        "width": _integer(video.get("width")) if video else None,
        "height": _integer(video.get("height")) if video else None,
        "audio_codec": audio.get("codec_name") if audio else None,
        "audio_sample_rate": _integer(audio.get("sample_rate")) if audio else None,
        "audio_channels": _integer(audio.get("channels")) if audio else None,
    }
    expected = {
        "output_kind": profile.output_kind,
        "container": profile.extension,
        "duration_ms": expected_duration_ms,
        "duration_tolerance_ms": duration_tolerance_ms,
        "video_codec": (
            _FFMPEG_CODEC_NAMES[profile.video_codec]
            if profile.output_kind == "video"
            else None
        ),
        "width": expected_width if profile.output_kind == "video" else None,
        "height": expected_height if profile.output_kind == "video" else None,
        "audio_codec": _FFMPEG_CODEC_NAMES[profile.audio_codec],
        "audio_sample_rate": expected_audio_sample_rate,
        "audio_channels": 2,
    }
    issues: list[dict[str, Any]] = []

    def require(code: str, field: str, actual: Any, wanted: Any) -> None:
        if actual != wanted:
            issues.append(
                {
                    "code": code,
                    "field": field,
                    "expected": wanted,
                    "observed": actual,
                }
            )

    observed_containers = set(str(observed["container"] or "").split(","))
    if not observed_containers.intersection(_FFPROBE_CONTAINER_NAMES[profile.extension]):
        issues.append(
            {
                "code": "container_mismatch",
                "field": "container",
                "expected": profile.extension,
                "observed": observed["container"],
            }
        )
    if profile.output_kind == "video":
        if video is None:
            issues.append(
                {
                    "code": "missing_video_stream",
                    "field": "video",
                    "expected": True,
                    "observed": False,
                }
            )
        else:
            require("video_codec_mismatch", "video_codec", observed["video_codec"], expected["video_codec"])
            require("width_mismatch", "width", observed["width"], expected["width"])
            require("height_mismatch", "height", observed["height"], expected["height"])
    elif video is not None:
        issues.append(
            {
                "code": "unexpected_video_stream",
                "field": "video",
                "expected": False,
                "observed": True,
            }
        )
    if audio is None:
        issues.append(
            {
                "code": "missing_audio_stream",
                "field": "audio",
                "expected": True,
                "observed": False,
            }
        )
    else:
        require("audio_codec_mismatch", "audio_codec", observed["audio_codec"], expected["audio_codec"])
        require(
            "audio_sample_rate_mismatch",
            "audio_sample_rate",
            observed["audio_sample_rate"],
            expected["audio_sample_rate"],
        )
        require("audio_channels_mismatch", "audio_channels", observed["audio_channels"], 2)
    if observed_duration_ms is None:
        issues.append(
            {
                "code": "missing_duration",
                "field": "duration_ms",
                "expected": expected_duration_ms,
                "observed": None,
            }
        )
    elif abs(observed_duration_ms - expected_duration_ms) > duration_tolerance_ms:
        issues.append(
            {
                "code": "duration_mismatch",
                "field": "duration_ms",
                "expected": expected_duration_ms,
                "observed": observed_duration_ms,
                "tolerance": duration_tolerance_ms,
            }
        )
    return {
        "passed": not issues,
        "profile_id": profile.id,
        "expected": expected,
        "observed": observed,
        "issues": issues,
    }
