import io
import subprocess
import uuid

import httpx
import pytest
from PIL import Image

from studio.api.routes.external_reviews import _render_review_proxy
from studio.media import ffmpeg
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


def _image() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (640, 400), (35, 80, 145)).save(output, "PNG")
    return output.getvalue()


@pytest.fixture
async def api():
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            yield client, application, transport


async def test_external_review_is_watermarked_limited_and_revocable(api):
    client, _application, transport = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": f"external-review-project-{uuid.uuid4()}"},
    )
    project_id = project.json()["id"]
    upload = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": ("review.png", _image(), "image/png")},
    )
    assert upload.status_code == 201, upload.text
    media_id = upload.json()["id"]
    detail = (await client.get(f"/api/v1/media/{media_id}")).json()
    source = next(asset for asset in detail["assets"] if asset["kind"] == "source")

    created = await client.post(
        "/api/v1/external-review-links",
        json={
            "asset_id": source["id"],
            "label": "Client cut",
            "expires_in_hours": 24,
            "max_views": 1,
        },
    )
    assert created.status_code == 201, created.text
    payload = created.json()
    link = payload["link"]
    assert link["view_count"] == 0
    assert link["max_views"] == 1
    assert payload["url_path"].startswith("/api/v1/external-review/")

    listed = await client.get(
        f"/api/v1/external-review-links?media_file_id={media_id}"
    )
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [link["id"]]
    assert "token_hash" not in listed.text
    assert payload["url_path"].split("/")[-1] not in listed.text

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as public:
        media_without_page = await public.get(f"{payload['url_path']}/media")
        assert media_without_page.status_code == 403
        page = await public.get(payload["url_path"])
        assert page.status_code == 200, page.text
        assert "Restricted, watermarked review copy" in page.text
        assert "Client cut" in page.text
        review_media = await public.get(f"{payload['url_path']}/media")
        assert review_media.status_code == 200, review_media.text
        assert review_media.headers["content-type"].startswith("image/jpeg")
        assert review_media.headers["content-disposition"] == "inline"
        with Image.open(io.BytesIO(review_media.content)) as rendered:
            assert rendered.size == (640, 400)
            assert not rendered.getexif()
            assert rendered.getpixel((20, 380)) != (35, 80, 145)
        exhausted = await public.get(payload["url_path"])
        assert exhausted.status_code == 410

    revoked = await client.post(
        f"/api/v1/external-review-links/{link['id']}/revoke",
        json={"reason": "Review completed"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["revoked_at"] is not None
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as public:
        unavailable = await public.get(payload["url_path"])
        assert unavailable.status_code == 410
async def test_video_and_audio_review_proxies_are_persistently_watermarked(
    settings,
    tmp_path,
):
    video = tmp_path / "source.mp4"
    audio = tmp_path / "source.wav"
    subprocess.run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=1280x720:r=10:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=16000:duration=1",
            "-shortest",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(video),
        ],
        check=True,
    )
    subprocess.run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:sample_rate=16000:duration=1",
            str(audio),
        ],
        check=True,
    )

    video_dir = tmp_path / "video-review"
    video_dir.mkdir()
    video_output, video_ext, video_type, video_transform = await _render_review_proxy(
        video,
        video_dir,
        source_type="video/mp4",
        watermark_label="Reviewer A | abc123 | expires 2026-07-25",
    )
    video_probe = await ffmpeg.probe(video_output)
    video_stream = ffmpeg.video_stream(video_probe)
    assert video_ext == "mp4"
    assert video_type == "video/mp4"
    assert video_transform["persistent_every_frame"] is True
    assert (int(video_stream["width"]), int(video_stream["height"])) == (960, 540)
    assert ffmpeg.audio_stream(video_probe) is not None

    audio_dir = tmp_path / "audio-review"
    audio_dir.mkdir()
    audio_output, audio_ext, audio_type, audio_transform = await _render_review_proxy(
        audio,
        audio_dir,
        source_type="audio/wav",
        watermark_label="Reviewer B | def456 | expires 2026-07-25",
    )
    audio_probe = await ffmpeg.probe(audio_output)
    assert audio_ext == "mp4"
    assert audio_type == "video/mp4"
    assert audio_transform["persistent_every_frame"] is True
    assert audio_transform["audio_wrapped_in_review_video"] is True
    assert ffmpeg.video_stream(audio_probe) is not None
    assert ffmpeg.audio_stream(audio_probe) is not None
