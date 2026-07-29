import pytest

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("session_factory")]


async def test_capture_recovery_upload_and_provenance(api, wav_factory):
    client, _ = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": "capture-lifecycle"},
    )
    project_id = project.json()["id"]
    request = {
        "title": "Founder interview",
        "kind": "interview",
        "participants": [
            {
                "display_name": "Founder",
                "role": "guest",
            }
        ],
        "sources": {
            "microphone": True,
            "camera": True,
            "display": False,
            "system_audio": False,
        },
        "capture_settings": {
            "audio_quality": "high",
            "video_quality": "1080p",
            "echo_cancellation": True,
            "noise_suppression": True,
            "auto_gain_control": False,
        },
        "client_info": {"persisted_chunks": "indexeddb"},
    }
    created = await client.post(
        f"/api/v1/projects/{project_id}/capture-sessions",
        json=request,
    )
    assert created.status_code == 201, created.text
    capture = created.json()
    started = await client.post(
        f"/api/v1/capture-sessions/{capture['id']}/events",
        json={
            "event": "start",
            "expected_version": capture["version"],
            "mime_type": "audio/wav",
        },
    )
    assert started.status_code == 200, started.text
    capture = started.json()
    heartbeat = await client.post(
        f"/api/v1/capture-sessions/{capture['id']}/events",
        json={
            "event": "heartbeat",
            "expected_version": capture["version"],
            "chunk_count": 2,
            "recorded_bytes": 400,
            "duration_ms": 2_000,
        },
    )
    capture = heartbeat.json()
    stopped = await client.post(
        f"/api/v1/capture-sessions/{capture['id']}/events",
        json={
            "event": "stop",
            "expected_version": capture["version"],
            "chunk_count": 3,
            "recorded_bytes": 600,
            "duration_ms": 3_000,
            "mime_type": "audio/wav",
        },
    )
    assert stopped.status_code == 200, stopped.text
    capture = stopped.json()
    assert capture["status"] == "stopped"

    payload = wav_factory("browser-capture.wav", duration_s=0.5).read_bytes()
    first_upload = await client.post(
        f"/api/v1/projects/{project_id}/media/uploads",
        json={
            "display_name": "Founder interview",
            "filename": "founder-interview.wav",
            "content_type": "audio/wav",
            "size_bytes": len(payload),
            "source_size_bytes": len(payload),
            "keep_video": False,
            "capture_session_id": capture["id"],
        },
    )
    assert first_upload.status_code == 201, first_upload.text
    upload = first_upload.json()
    assert upload["capture_session_id"] == capture["id"]
    uploading = await client.get(f"/api/v1/capture-sessions/{capture['id']}")
    assert uploading.json()["status"] == "uploading"

    manually_recovered = await client.post(
        f"/api/v1/capture-sessions/{capture['id']}/events",
        json={
            "event": "upload_canceled",
            "expected_version": uploading.json()["version"],
        },
    )
    assert manually_recovered.status_code == 200, manually_recovered.text
    second_upload = await client.post(
        f"/api/v1/projects/{project_id}/media/uploads",
        json={
            "display_name": "Founder interview",
            "filename": "founder-interview.wav",
            "content_type": "audio/wav",
            "size_bytes": len(payload),
            "source_size_bytes": len(payload),
            "keep_video": False,
            "capture_session_id": capture["id"],
        },
    )
    assert second_upload.status_code == 201, second_upload.text

    stale_cancel = await client.delete(f"/api/v1/media/uploads/{upload['id']}")
    assert stale_cancel.status_code == 204, stale_cancel.text
    still_uploading = await client.get(f"/api/v1/capture-sessions/{capture['id']}")
    assert still_uploading.json()["status"] == "uploading"
    canceled = await client.delete(
        f"/api/v1/media/uploads/{second_upload.json()['id']}"
    )
    assert canceled.status_code == 204, canceled.text
    recovered = await client.get(f"/api/v1/capture-sessions/{capture['id']}")
    assert recovered.json()["status"] == "stopped"

    final_upload = await client.post(
        f"/api/v1/projects/{project_id}/media/uploads",
        json={
            "display_name": "Founder interview",
            "filename": "founder-interview.wav",
            "content_type": "audio/wav",
            "size_bytes": len(payload),
            "source_size_bytes": len(payload),
            "keep_video": False,
            "capture_session_id": capture["id"],
        },
    )
    upload = final_upload.json()
    chunk = await client.put(
        f"/api/v1/media/uploads/{upload['id']}?offset=0",
        content=payload,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert chunk.status_code == 200, chunk.text
    completed = await client.post(
        f"/api/v1/media/uploads/{upload['id']}/complete"
    )
    assert completed.status_code == 201, completed.text
    media = completed.json()

    final_capture = await client.get(f"/api/v1/capture-sessions/{capture['id']}")
    final = final_capture.json()
    assert final["status"] == "completed"
    assert final["media_file_id"] == media["id"]
    assert final["stats"]["sha256"] == media["sha256"]
    assert media["captured_at"] == final["started_at"]
    provenance = media["source_metadata"]["capture"]
    assert provenance["session_id"] == capture["id"]
    assert provenance["participant_count"] == 1
    assert "Founder" not in str(provenance)
