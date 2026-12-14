import subprocess

import pytest

from studio.jobs.handlers.ingest import _hls_profiles
from studio.media import ffmpeg


def test_hls_profiles_are_bounded_and_adaptive_for_hd():
    assert _hls_profiles(1920, 1080) == [
        {
            "name": "w640",
            "width": 640,
            "height": 360,
            "video_bitrate_kbps": 922,
        },
        {
            "name": "w1280",
            "width": 1280,
            "height": 720,
            "video_bitrate_kbps": 3686,
        },
        {
            "name": "w1920",
            "width": 1920,
            "height": 1080,
            "video_bitrate_kbps": 8000,
        },
    ]


# A black-to-white cut has maximum luma contrast. For red-to-blue FFmpeg
# versions scoring luma alone report 0.4 instead of the full color score.
@pytest.mark.parametrize(("before", "after"), [("black", "white"), ("red", "blue")])
async def test_ffmpeg_scene_detection_finds_hard_cut(settings, tmp_path, before, after):
    video = tmp_path / "hard-cut.mp4"
    subprocess.run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color={before}:s=320x180:d=1:r=10",
            "-f",
            "lavfi",
            "-i",
            f"color={after}:s=320x180:d=1:r=10",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0",
            "-c:v",
            "libx264",
            str(video),
        ],
        check=True,
    )

    changes = await ffmpeg.detect_video_scene_changes(video, threshold=0.2)

    assert len(changes) == 1
    assert changes[0]["at_ms"] == 1000
    score = changes[0]["score"]
    assert 0.9 <= score <= 1.0 or (before == "red" and score == pytest.approx(0.4))
