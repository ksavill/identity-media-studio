from studio.services.render_presets import get_preset
from studio.services.render_validation import validate_render_probe


def _probe(*, video=True, duration="2.500000", width=1920, height=1080):
    streams = []
    if video:
        streams.append(
            {
                "codec_type": "video",
                "codec_name": "h264",
                "width": width,
                "height": height,
            }
        )
    streams.append(
        {
            "codec_type": "audio",
            "codec_name": "aac",
            "sample_rate": "48000",
            "channels": 2,
        }
    )
    return {"format": {"format_name": "mov,mp4", "duration": duration}, "streams": streams}


def test_render_validation_accepts_video_and_audio_profiles():
    video = validate_render_probe(
        _probe(),
        get_preset("web_1080p"),
        expected_width=1920,
        expected_height=1080,
        expected_duration_ms=2500,
        expected_audio_sample_rate=48000,
        duration_tolerance_ms=101,
    )
    assert video["passed"] is True
    audio = validate_render_probe(
        _probe(video=False),
        get_preset("audio_only"),
        expected_width=960,
        expected_height=540,
        expected_duration_ms=2500,
        expected_audio_sample_rate=48000,
        duration_tolerance_ms=101,
    )
    assert audio["passed"] is True
    assert audio["observed"]["video_codec"] is None


def test_render_validation_reports_every_material_mismatch():
    report = validate_render_probe(
        _probe(duration="3.000000", width=1280, height=720),
        get_preset("web_1080p"),
        expected_width=1920,
        expected_height=1080,
        expected_duration_ms=2500,
        expected_audio_sample_rate=44100,
        duration_tolerance_ms=100,
    )
    assert report["passed"] is False
    assert {issue["code"] for issue in report["issues"]} == {
        "width_mismatch",
        "height_mismatch",
        "audio_sample_rate_mismatch",
        "duration_mismatch",
    }
