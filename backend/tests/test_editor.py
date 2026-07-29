import json
import subprocess
import uuid

import httpx
import pytest

from tests.conftest import drain_jobs, make_test_app, requires_db

pytestmark = requires_db


@pytest.fixture
async def api(session_factory):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            yield client, application


def _make_video(path, ffmpeg_path: str, color: str, tone: int) -> None:
    subprocess.run(
        [
            ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=320x180:r=10:d=1",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={tone}:sample_rate=48000:duration=1",
            "-shortest",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )


async def test_immutable_timeline_render_and_interchange(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    presets = await client.get("/api/v1/edit-render-presets")
    assert presets.status_code == 200, presets.text
    assert [row["id"] for row in presets.json()] == [
        "source_size",
        "review_720p",
        "web_1080p",
        "archive_master",
        "social_vertical_1080",
        "social_square_1080",
        "proxy_540p",
        "audio_only",
    ]
    assert {
        row["id"]: (row["output_kind"], row["content_type"])
        for row in presets.json()
    }["archive_master"] == ("video", "video/x-matroska")
    project = await client.post(
        "/api/v1/projects",
        json={"name": "nonlinear editor"},
    )
    project_id = project.json()["id"]
    media_ids = []
    for index, (color, tone) in enumerate((("red", 440), ("blue", 660))):
        path = tmp_path / f"clip-{index}.mp4"
        _make_video(path, settings.ffmpeg_path, color, tone)
        uploaded = await client.post(
            f"/api/v1/projects/{project_id}/media",
            data={"keep_video": "true"},
            files={"file": (path.name, path.read_bytes(), "video/mp4")},
        )
        assert uploaded.status_code == 201, uploaded.text
        media_ids.append(uploaded.json()["id"])
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 2
    )

    created = await client.post(
        "/api/v1/edit-projects",
        json={
            "project_id": project_id,
            "name": "Launch cut",
            "sequence_name": "Main",
            "width": 640,
            "height": 360,
            "frame_rate_num": 10,
            "frame_rate_den": 1,
        },
    )
    assert created.status_code == 201, created.text
    detail = created.json()
    edit_project_id = detail["edit_project"]["id"]
    sequence_id = detail["sequences"][0]["id"]
    initial = detail["current_revisions"][sequence_id]
    snapshot = initial["snapshot"]
    video_track = next(row for row in snapshot["tracks"] if row["kind"] == "video")
    video_track["clips"] = [
        {
            "id": str(uuid.uuid4()),
            "media_file_id": media_ids[0],
            "name": "Opening",
            "source_start_ms": 0,
            "source_end_ms": 1000,
            "timeline_start_ms": 0,
        },
        {
            "id": str(uuid.uuid4()),
            "media_file_id": media_ids[1],
            "name": "Closing",
            "source_start_ms": 0,
            "source_end_ms": 1000,
            "timeline_start_ms": 1500,
        },
    ]
    snapshot["captions"] = [
        {
            "id": str(uuid.uuid4()),
            "start_frame": 0,
            "end_frame": 10,
            "text": "Identity safe",
            "language": "en",
            "position": "bottom",
        }
    ]
    revision = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/revisions",
        json={
            "expected_revision": 1,
            "snapshot": snapshot,
            "note": "Two clips with a deliberate half-second gap",
        },
    )
    assert revision.status_code == 201, revision.text
    assert revision.json()["revision"] == 2
    assert revision.json()["snapshot"]["schema_version"] == 2
    assert revision.json()["snapshot"]["frame_rate_num"] == 10
    normalized_clips = next(
        row for row in revision.json()["snapshot"]["tracks"] if row["kind"] == "video"
    )["clips"]
    assert [clip["timeline_start_frame"] for clip in normalized_clips] == [0, 15]
    assert all(clip["timeline_start_ms"] is None for clip in normalized_clips)
    comparison = await client.get(
        f"/api/v1/edit-sequences/{sequence_id}/revision-comparison",
        params={"base_revision": 1, "target_revision": 2},
    )
    assert comparison.status_code == 200, comparison.text
    comparison_body = comparison.json()
    assert comparison_body["base"]["author"] == "admin@studio.test"
    assert comparison_body["target"]["note"] == (
        "Two clips with a deliberate half-second gap"
    )
    assert comparison_body["change_count"] == 3
    assert comparison_body["categories"] == {"caption": 1, "clip": 2}
    assert {
        change["label"]
        for change in comparison_body["changes"]
        if change["category"] == "clip"
    } == {"Opening", "Closing"}
    exported_edl = await client.get(
        f"/api/v1/edit-sequences/{sequence_id}/interchange/cmx3600",
        params={"revision_id": revision.json()["id"]},
    )
    assert exported_edl.status_code == 200, exported_edl.text
    assert "* IMS FRAME RATE: 10/1" in exported_edl.text
    assert all(media_id in exported_edl.text for media_id in media_ids)
    exported_fcpxml = await client.get(
        f"/api/v1/edit-sequences/{sequence_id}/interchange/fcpxml",
        params={"revision_id": revision.json()["id"]},
    )
    assert exported_fcpxml.status_code == 200, exported_fcpxml.text
    assert exported_fcpxml.headers["content-type"].startswith("application/xml")
    assert exported_fcpxml.headers["x-studio-interchange"] == ("fcpxml-1.10-offline-relink")
    assert 'frameDuration="1/10s"' in exported_fcpxml.text
    assert "file:///IMS_RELINK/" in exported_fcpxml.text
    assert str(tmp_path) not in exported_fcpxml.text
    assert all(media_id in exported_fcpxml.text for media_id in media_ids)
    conflict = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/revisions",
        json={
            "expected_revision": 1,
            "snapshot": snapshot,
            "note": "Stale browser tab",
        },
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"]["code"] == "timeline_conflict"

    effect_snapshot = revision.json()["snapshot"]
    effect_video = next(track for track in effect_snapshot["tracks"] if track["kind"] == "video")
    chapter_id = str(uuid.uuid4())
    effect_snapshot["chapters"] = [
        {
            "id": chapter_id,
            "start_frame": 5,
            "end_frame": 20,
            "title": "Launch chapter",
            "description": "A human-authored range spanning both sources and the gap.",
            "metadata": {"authored_by": "admin@studio.test"},
        }
    ]
    effect_video["clips"][0]["effects"] = [
        {
            "type": "transform",
            "parameters": {
                "position_x": 0.25,
                "position_y": -0.25,
                "scale": 0.9,
                "rotation_degrees": 3,
            },
            "enabled": True,
        },
        {
            "type": "crop",
            "parameters": {
                "left": 0.1,
                "top": 0.1,
                "width": 0.8,
                "height": 0.8,
            },
            "enabled": True,
        },
        {
            "type": "opacity",
            "parameters": {"value": 0.85},
            "enabled": True,
        },
        {
            "type": "blur",
            "parameters": {"radius": 2},
            "enabled": True,
        },
        {
            "type": "pixelate",
            "parameters": {"block_size": 4},
            "enabled": True,
        },
        {
            "type": "title",
            "parameters": {
                "text": "Identity Media Studio",
                "layout": "lower_third",
                "size": 0.06,
                "font_color": "#FFFFFF",
                "background_color": "#18181B",
                "background_opacity": 0.7,
            },
            "enabled": True,
        },
        {
            "type": "speech_mute",
            "parameters": {
                "source_start_frame": 2,
                "source_end_frame": 5,
            },
            "enabled": True,
        },
        {
            "type": "volume",
            "parameters": {"gain_db": -3},
            "enabled": True,
        },
        {
            "type": "pan",
            "parameters": {"balance": 0.25},
            "enabled": True,
        },
        {
            "type": "fade",
            "parameters": {"in_frames": 2, "out_frames": 2},
            "enabled": True,
        },
    ]
    effect_revision = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/revisions",
        json={
            "expected_revision": 2,
            "snapshot": effect_snapshot,
            "note": "Apply deterministic visual and speech effects",
        },
    )
    assert effect_revision.status_code == 201, effect_revision.text
    assert effect_revision.json()["revision"] == 3
    render = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/render",
        json={
            "revision_id": effect_revision.json()["id"],
            "preset": "source_size",
            "caption_mode": "sidecar",
            "reason": "Review render",
        },
    )
    assert render.status_code == 201, render.text
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )
    refreshed = await client.get(f"/api/v1/edit-projects/{edit_project_id}")
    assert refreshed.status_code == 200, refreshed.text
    output = refreshed.json()["latest_render_assets"][sequence_id]
    assert output["kind"] == "sequence_render"
    manifest = output["meta"]["manifest"]
    assert manifest["schema"] == "identity-media-studio.sequence-render.v2"
    assert manifest["revision_input_hash"] == effect_revision.json()["input_hash"]
    assert len(manifest["sources"]) == 2
    assert [effect["type"] for effect in manifest["sources"][0]["effects"]] == [
        "transform",
        "crop",
        "opacity",
        "blur",
        "pixelate",
        "title",
        "speech_mute",
        "volume",
        "pan",
        "fade",
    ]
    assert manifest["render_dependencies"]["title_font"]["filename"]
    assert len(manifest["render_dependencies"]["title_font"]["sha256"]) == 64
    assert "path" not in manifest["render_dependencies"]["title_font"]
    assert manifest["output"]["duration_frames"] == 25
    assert manifest["output"]["duration_ms"] == 2500
    assert manifest["captions"]["cue_count"] == 1
    assert manifest["chapters"]["items"] == [
        {
            "id": chapter_id,
            "title": "Launch chapter",
            "start_frame": 5,
            "end_frame": 20,
        }
    ]
    assert manifest["technical_validation"]["passed"] is True
    assert manifest["technical_validation"]["pre_credentials"]["passed"] is True
    assert manifest["technical_validation"]["post_credentials"]["passed"] is True
    assert output["meta"]["technical_validation"]["passed"] is True
    assert manifest["integrity"]["signature_algorithm"] == "hmac-sha256"
    download = await client.get(f"/api/v1/assets/{output['id']}/download")
    assert download.status_code == 200, download.text
    assert download.headers["content-type"].startswith("video/mp4")
    caption_asset_id = output["meta"]["caption_asset_id"]
    caption_download = await client.get(f"/api/v1/assets/{caption_asset_id}/download")
    assert caption_download.status_code == 200, caption_download.text
    assert caption_download.headers["content-type"].startswith("text/vtt")
    assert "Identity safe" in caption_download.text

    clip_id = effect_revision.json()["snapshot"]["tracks"][0]["clips"][0]["id"]
    clip_export = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/render",
        json={
            "revision_id": effect_revision.json()["id"],
            "preset": "source_size",
            "caption_mode": "sidecar",
            "scope_type": "clip",
            "scope_id": clip_id,
            "reason": "Selected clip delivery",
        },
    )
    assert clip_export.status_code == 201, clip_export.text
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )
    chapter_export = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/render",
        json={
            "revision_id": effect_revision.json()["id"],
            "preset": "source_size",
            "caption_mode": "sidecar",
            "scope_type": "chapter",
            "scope_id": chapter_id,
            "reason": "Selected chapter delivery",
        },
    )
    assert chapter_export.status_code == 201, chapter_export.text
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )
    scoped_history = (
        await client.get(
            f"/api/v1/edit-sequences/{sequence_id}/renders",
            params={"limit": 10},
        )
    ).json()
    chapter_output, clip_output = scoped_history[:2]
    assert chapter_output["meta"]["render_scope"] == {
        "type": "chapter",
        "id": chapter_id,
        "label": "Launch chapter",
        "source_start_frame": 5,
        "source_end_frame": 20,
        "duration_frames": 15,
    }
    assert chapter_output["meta"]["duration_frames"] == 15
    assert clip_output["meta"]["render_scope"]["type"] == "clip"
    assert clip_output["meta"]["render_scope"]["id"] == clip_id
    assert clip_output["meta"]["duration_frames"] == 10
    full_latest = await client.get(f"/api/v1/edit-projects/{edit_project_id}")
    assert (
        full_latest.json()["latest_render_assets"][sequence_id]["id"]
        == output["id"]
    )

    burned_render = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/render",
        json={
            "revision_id": effect_revision.json()["id"],
            "preset": "source_size",
            "caption_mode": "burn_in",
            "reason": "Captioned delivery",
        },
    )
    assert burned_render.status_code == 201, burned_render.text
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )
    burned_refresh = await client.get(f"/api/v1/edit-projects/{edit_project_id}")
    burned_output = burned_refresh.json()["latest_render_assets"][sequence_id]
    assert burned_output["meta"]["caption_mode"] == "burn_in"
    assert "caption_asset_id" not in burned_output["meta"]
    assert burned_output["meta"]["manifest"]["captions"]["mode"] == "burn_in"
    assert burned_output["meta"]["manifest"]["captions"]["qa"]["passed"] is True
    assert burned_output["meta"]["technical_validation"]["passed"] is True
    burned_download = await client.get(f"/api/v1/assets/{burned_output['id']}/download")
    assert burned_download.status_code == 200, burned_download.text
    assert len(burned_download.content) > 1_000
    assert burned_download.content != download.content

    audio_burn = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/render",
        json={
            "revision_id": effect_revision.json()["id"],
            "preset": "audio_only",
            "caption_mode": "burn_in",
            "reason": "Invalid caption target",
        },
    )
    assert audio_burn.status_code == 422, audio_burn.text

    audio_render = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/render",
        json={
            "revision_id": effect_revision.json()["id"],
            "preset": "audio_only",
            "caption_mode": "none",
            "reason": "Audio-only delivery",
        },
    )
    assert audio_render.status_code == 201, audio_render.text
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )
    audio_refresh = await client.get(f"/api/v1/edit-projects/{edit_project_id}")
    audio_output = audio_refresh.json()["latest_render_assets"][sequence_id]
    assert audio_output["meta"]["preset"] == "audio_only"
    assert audio_output["meta"]["output_kind"] == "audio"
    assert audio_output["meta"]["content_type"] == "audio/mp4"
    assert audio_output["meta"]["manifest"]["output"]["kind"] == "audio"
    assert audio_output["meta"]["manifest"]["output"]["video_codec"] is None
    assert audio_output["meta"]["technical_validation"]["passed"] is True
    assert (
        audio_output["meta"]["technical_validation"]["post_credentials"]["observed"][
            "video_codec"
        ]
        is None
    )
    audio_download = await client.get(f"/api/v1/assets/{audio_output['id']}/download")
    assert audio_download.status_code == 200, audio_download.text
    assert audio_download.headers["content-type"].startswith("audio/mp4")
    assert len(audio_download.content) > 1_000

    archive_render = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/render",
        json={
            "revision_id": effect_revision.json()["id"],
            "preset": "archive_master",
            "caption_mode": "none",
            "reason": "Preservation master",
        },
    )
    assert archive_render.status_code == 201, archive_render.text
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )
    archive_refresh = await client.get(f"/api/v1/edit-projects/{edit_project_id}")
    archive_output = archive_refresh.json()["latest_render_assets"][sequence_id]
    assert archive_output["meta"]["preset"] == "archive_master"
    assert archive_output["meta"]["content_type"] == "video/x-matroska"
    assert archive_output["meta"]["manifest"]["output"]["video_codec"] == "ffv1"
    assert archive_output["meta"]["manifest"]["output"]["audio_codec"] == "pcm_s24le"
    assert archive_output["meta"]["technical_validation"]["passed"] is True
    archive_download = await client.get(f"/api/v1/assets/{archive_output['id']}/download")
    assert archive_download.status_code == 200, archive_download.text
    archive_path = tmp_path / "archive-master.mkv"
    archive_path.write_bytes(archive_download.content)
    probed = subprocess.run(
        [
            settings.ffprobe_path,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name",
            "-of",
            "json",
            str(archive_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    codecs = {
        (stream["codec_type"], stream["codec_name"])
        for stream in json.loads(probed.stdout)["streams"]
    }
    assert ("video", "ffv1") in codecs
    assert ("audio", "pcm_s24le") in codecs
    render_history = await client.get(
        f"/api/v1/edit-sequences/{sequence_id}/renders",
        params={"limit": 10},
    )
    assert render_history.status_code == 200, render_history.text
    history = render_history.json()
    assert len(history) == 6
    assert [row["meta"]["preset"] for row in history] == [
        "archive_master",
        "audio_only",
        "source_size",
        "source_size",
        "source_size",
        "source_size",
    ]
    assert [row["meta"]["caption_mode"] for row in history] == [
        "none",
        "none",
        "burn_in",
        "sidecar",
        "sidecar",
        "sidecar",
    ]
    assert all(row["meta"]["technical_validation"]["passed"] for row in history)
    assert (
        await client.get(f"/api/v1/edit-sequences/{uuid.uuid4()}/renders")
    ).status_code == 404

    bad_caption_snapshot = effect_revision.json()["snapshot"]
    bad_caption_snapshot["captions"][0]["end_frame"] = 1
    bad_caption_snapshot["captions"][0]["text"] = (
        "This deliberately unreadable caption must fail delivery QA."
    )
    bad_caption_revision = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/revisions",
        json={
            "expected_revision": 3,
            "snapshot": bad_caption_snapshot,
            "note": "Unreadable caption proof",
        },
    )
    assert bad_caption_revision.status_code == 201, bad_caption_revision.text
    caption_qa_rejection = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/render",
        json={
            "revision_id": bad_caption_revision.json()["id"],
            "preset": "source_size",
            "caption_mode": "burn_in",
            "reason": "Must fail caption QA",
        },
    )
    assert caption_qa_rejection.status_code == 422, caption_qa_rejection.text
    assert caption_qa_rejection.json()["detail"]["code"] == "caption_qa_failed"

    restored = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/restore",
        json={"revision": 1, "note": "Undo to empty sequence"},
    )
    assert restored.status_code == 201, restored.text
    assert restored.json()["revision"] == 5
    assert all(not track["clips"] for track in restored.json()["snapshot"]["tracks"])
    imported = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/interchange/cmx3600",
        json={
            "expected_revision": 5,
            "edl": exported_edl.text,
            "note": "Round-trip the reviewed edit",
        },
    )
    assert imported.status_code == 201, imported.text
    assert imported.json()["revision"] == 6
    imported_video = next(
        track for track in imported.json()["snapshot"]["tracks"] if track["kind"] == "video"
    )
    assert [clip["timeline_start_frame"] for clip in imported_video["clips"]] == [0, 15]
    imported_fcpxml = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/interchange/fcpxml",
        json={
            "expected_revision": 6,
            "fcpxml": exported_fcpxml.text,
            "note": "Round-trip the Final Cut handoff",
        },
    )
    assert imported_fcpxml.status_code == 201, imported_fcpxml.text
    assert imported_fcpxml.json()["revision"] == 7
    fcpxml_video = next(
        track for track in imported_fcpxml.json()["snapshot"]["tracks"] if track["kind"] == "video"
    )
    assert [clip["timeline_start_frame"] for clip in fcpxml_video["clips"]] == [0, 15]
