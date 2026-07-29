import pytest

from studio.services import render_presets


def test_sequence_delivery_presets_are_declared_and_safe():
    rows = render_presets.list_presets()
    assert len(rows) == 8
    assert {row["category"] for row in rows} == {
        "master",
        "review",
        "web",
        "archive",
        "social",
        "proxy",
        "audio",
    }
    archive = render_presets.get_preset("archive_master")
    assert (archive.extension, archive.video_codec, archive.audio_codec) == (
        "mkv",
        "ffv1",
        "pcm_s24le",
    )
    vertical = render_presets.get_preset("social_vertical_1080")
    assert (vertical.width, vertical.height) == (1080, 1920)
    proxy = render_presets.get_preset("proxy_540p")
    assert (proxy.width, proxy.height, proxy.video_crf) == (960, 540, 28)
    audio = render_presets.get_preset("audio_only")
    assert (audio.output_kind, audio.extension, audio.content_type) == (
        "audio",
        "m4a",
        "audio/mp4",
    )
    with pytest.raises(ValueError, match="unknown sequence render preset"):
        render_presets.get_preset("invented")
