"""End-to-end pipeline through the real API with stub engines:
upload → ingest → isolate → diarize → transcribe → human edit → restore → export."""

import io
import json
import zipfile

import httpx
import pytest

from tests.conftest import drain_jobs, make_test_app, make_wav, requires_db

pytestmark = requires_db


@pytest.fixture
async def api(session_factory, settings):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text
            yield client, application


async def _drain(application, session_factory, settings):
    return await drain_jobs(
        session_factory, application.state.storage, application.state.engines, settings
    )


async def test_full_stub_pipeline(api, session_factory, settings, tmp_path):
    client, application = api

    r = await client.post("/api/v1/projects", json={"name": "demo", "description": ""})
    assert r.status_code == 201, r.text
    project_id = r.json()["id"]

    wav = make_wav(tmp_path / "tone.wav", duration_s=6.0)
    r = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": ("tone.wav", wav.read_bytes(), "audio/wav")},
    )
    assert r.status_code == 201, r.text
    media_id = r.json()["id"]
    assert r.json()["status"] == "uploaded"

    assert await _drain(application, session_factory, settings) == 1  # ingest
    r = await client.get(f"/api/v1/media/{media_id}")
    body = r.json()
    assert body["status"] == "ready", body
    kinds = {a["kind"] for a in body["assets"]}
    assert {"source", "master_wav", "proxy_wav", "peaks"} <= kinds
    assert 5900 <= body["duration_ms"] <= 6100

    # Speaker export is a downstream result, not a pipeline substitute.
    r = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "export_speakers", "params": {}},
    )
    assert r.status_code == 409, r.text
    assert "diarization pipeline" in r.json()["detail"]

    # Standalone isolation keeps both stems available for audition/export/remixing.
    r = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "isolate", "params": {"engine": "stub-separation"}},
    )
    assert r.status_code == 201, r.text
    await _drain(application, session_factory, settings)
    r = await client.get(f"/api/v1/media/{media_id}")
    kinds = {a["kind"] for a in r.json()["assets"]}
    assert {"vocal_stem", "instrumental_stem"} <= kinds

    # Diarize (stub) → revision 1 with alternating speakers
    r = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "diarize", "params": {"engine": "stub-diarization"}},
    )
    assert r.status_code == 201, r.text
    await _drain(application, session_factory, settings)
    r = await client.get(f"/api/v1/media/{media_id}/segments")
    seg_body = r.json()
    assert seg_body["revision"]["rev"] == 1
    assert seg_body["revision"]["has_diarization"] is True
    assert seg_body["revision"]["has_transcription"] is False
    labels = [s["speaker_label"] for s in seg_body["segments"]]
    assert labels == ["SPEAKER_00", "SPEAKER_01", "SPEAKER_00"]
    assert all(s["speaker_color"] for s in seg_body["segments"])

    # Transcribe (stub) → revision 2 with text + transcript asset
    r = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "transcribe", "params": {"engine": "stub-asr"}},
    )
    assert r.status_code == 201
    await _drain(application, session_factory, settings)
    r = await client.get(f"/api/v1/media/{media_id}/segments")
    seg_body = r.json()
    assert seg_body["revision"]["rev"] == 2
    assert seg_body["revision"]["has_diarization"] is True
    assert seg_body["revision"]["has_transcription"] is True
    assert seg_body["revision"]["transcription_mode"] == "speaker_aligned"
    assert all(s["text"] for s in seg_body["segments"])

    # Human edit → revision 3, renamed speaker
    edited = [
        {
            "start_ms": s["start_ms"],
            "end_ms": s["end_ms"],
            "speaker_label": "alice" if s["speaker_label"] == "SPEAKER_00" else "bob",
            "text": s["text"],
        }
        for s in seg_body["segments"]
    ]
    r = await client.post(
        f"/api/v1/media/{media_id}/segments",
        json={"segments": edited, "note": "renamed speakers"},
    )
    assert r.status_code == 201
    assert r.json()["revision"]["rev"] == 3
    assert {s["speaker_label"] for s in r.json()["segments"]} == {"alice", "bob"}

    # Canonical transcript downloads are rendered from the current revision and
    # resolve mutable speaker labels instead of serving the transcription snapshot.
    project_speakers = await client.get(f"/api/v1/projects/{project_id}/speakers")
    alice_id = next(s["id"] for s in project_speakers.json() if s["label"] == "alice")
    renamed = await client.patch(f"/api/v1/speakers/{alice_id}", json={"label": "Alice Smith"})
    assert renamed.status_code == 200
    transcript = await client.get(
        f"/api/v1/media/{media_id}/transcript", params={"format": "json"}
    )
    assert transcript.status_code == 200
    exported = transcript.json()
    assert {row["speaker"] for row in exported["segments"]} == {"Alice Smith", "bob"}

    # Revision history + restore
    r = await client.get(f"/api/v1/media/{media_id}/revisions")
    assert [rev["rev"] for rev in r.json()] == [3, 2, 1]
    r = await client.post(f"/api/v1/media/{media_id}/revisions/1/restore")
    assert r.status_code == 200
    assert r.json()["rev"] == 4
    r = await client.get(f"/api/v1/media/{media_id}/segments")
    assert {s["speaker_label"] for s in r.json()["segments"]} == {"SPEAKER_00", "SPEAKER_01"}
    assert all(s["text"] is None for s in r.json()["segments"])  # rev 1 had no text
    assert (await client.get(f"/api/v1/media/{media_id}/transcript")).status_code == 404
    listed = await client.get(f"/api/v1/projects/{project_id}/media")
    listed_media = next(item for item in listed.json() if item["id"] == media_id)
    assert listed_media["transcription"]["status"] == "none"

    # Export per-speaker bundle from the isolated vocal stem.
    r = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "export_speakers", "params": {"use_isolated": True}},
    )
    assert r.status_code == 201
    await _drain(application, session_factory, settings)
    r = await client.get(f"/api/v1/media/{media_id}")
    assets = r.json()["assets"]
    kinds = {a["kind"] for a in assets}
    assert "export_bundle" in kinds
    export_id = next(a["id"] for a in assets if a["kind"] == "export_bundle")
    bundle = await client.get(f"/api/v1/assets/{export_id}/download")
    assert bundle.status_code == 200
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        names = set(archive.namelist())
        assert {"manifest.json", "segments.json", "segments.csv", "segments.rttm"} <= names
        assert {name for name in names if name.startswith("speakers/") and name.endswith(".wav")}
        assert json.loads(archive.read("manifest.json"))["source_kind"] == "vocal_stem"

    # Streaming endpoint serves the proxy
    r = await client.get(f"/api/v1/media/{media_id}/audio", params={"kind": "proxy_wav"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("audio/wav")


async def test_transcribe_without_diarization_creates_one_live_blob(
    api, session_factory, settings, tmp_path
):
    client, application = api
    project = await client.post("/api/v1/projects", json={"name": "transcript-only"})
    project_id = project.json()["id"]
    wav = make_wav(tmp_path / "monologue.wav", duration_s=6.0)
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": ("monologue.wav", wav.read_bytes(), "audio/wav")},
    )
    media_id = uploaded.json()["id"]
    assert await _drain(application, session_factory, settings) == 1

    queued = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "transcribe", "params": {"engine": "stub-asr"}},
    )
    assert queued.status_code == 201, queued.text
    duplicate = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "transcribe", "params": {"engine": "stub-asr"}},
    )
    assert duplicate.status_code == 409

    listed = await client.get(f"/api/v1/projects/{project_id}/media")
    item = next(row for row in listed.json() if row["id"] == media_id)
    assert item["has_diarization"] is False
    assert item["transcription"]["status"] == "queued"

    assert await _drain(application, session_factory, settings) == 1
    segments = (await client.get(f"/api/v1/media/{media_id}/segments")).json()
    assert segments["revision"]["has_diarization"] is False
    assert segments["revision"]["has_transcription"] is True
    assert segments["revision"]["transcription_mode"] == "single_blob"
    assert len(segments["segments"]) == 1
    blob = segments["segments"][0]
    assert blob["speaker_label"] == "SPEAKER_00"
    assert blob["start_ms"] == 0
    assert 5900 <= blob["end_ms"] <= 6100
    assert "stub transcript segment 0" in blob["text"]
    assert "stub transcript segment 2" in blob["text"]

    detail = (await client.get(f"/api/v1/media/{media_id}")).json()
    assert detail["has_diarization"] is False
    assert detail["transcription"]["status"] == "complete"
    assert detail["transcription"]["mode"] == "single_blob"

    # A transcript-only blob must not masquerade as diarization in project totals.
    stats = (await client.get(f"/api/v1/projects/{project_id}/stats")).json()
    assert stats["speaker_count"] == 0
    assert stats["segment_count"] == 0

    transcript = await client.get(
        f"/api/v1/media/{media_id}/transcript", params={"format": "srt"}
    )
    assert transcript.status_code == 200
    assert "SPEAKER_00:" in transcript.text
    blocked = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "export_speakers", "params": {}},
    )
    assert blocked.status_code == 409


async def test_engines_and_settings_surface(api):
    client, _ = api

    r = await client.get("/api/v1/engines")
    assert r.status_code == 200
    engines = r.json()
    by_id = {e["id"]: e for e in engines}
    assert by_id["stub-diarization"]["available"] is True
    pyannote = by_id["pyannote-diarization"]
    assert pyannote["guidance"], "gated-model setup guidance must be present"

    r = await client.put("/api/v1/settings", json={"key": "hf_token", "value": "hf_secret123"})
    assert r.status_code == 200
    view = r.json()
    assert view["hf_token"]["configured"] is True
    assert "hf_secret123" not in str(view)  # masked

    r = await client.put(
        "/api/v1/engines/default", json={"task": "diarization", "engine_id": "stub-diarization"}
    )
    assert r.status_code == 200
    assert {e["id"]: e for e in r.json()}["stub-diarization"]["is_default"] is True

    r = await client.get("/api/v1/health")
    assert r.json()["status"] == "ok"


async def test_project_details_can_be_updated(api):
    client, _ = api
    created = await client.post(
        "/api/v1/projects", json={"name": "project-before", "description": "first"}
    )
    assert created.status_code == 201
    project_id = created.json()["id"]
    assert created.json()["settings"] == {}

    updated = await client.patch(
        f"/api/v1/projects/{project_id}",
        json={"name": "project-after", "description": "updated from project settings"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "project-after"
    assert updated.json()["description"] == "updated from project settings"

    defaults = await client.get(f"/api/v1/projects/{project_id}/pipeline")
    assert defaults.status_code == 200
    assert defaults.json() == {
        "isolate_vocals": False,
        "transcribe": False,
        "speaker_count": None,
        "language": None,
    }

    invalid = await client.put(
        f"/api/v1/projects/{project_id}/pipeline",
        json={"isolate_vocals": False, "transcribe": False, "speaker_count": 0},
    )
    assert invalid.status_code == 422

    pipeline = {
        "isolate_vocals": True,
        "transcribe": True,
        "speaker_count": 2,
        "language": "en",
    }
    saved = await client.put(
        f"/api/v1/projects/{project_id}/pipeline",
        json=pipeline,
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == pipeline
    project = await client.get(f"/api/v1/projects/{project_id}")
    assert project.json()["settings"]["pipeline"] == pipeline


async def test_project_pipeline_runs_saved_stages(api, session_factory, settings, tmp_path):
    client, application = api
    for task, engine_id in (
        ("separation", "stub-separation"),
        ("diarization", "stub-diarization"),
        ("asr", "stub-asr"),
    ):
        response = await client.put(
            "/api/v1/engines/default",
            json={"task": task, "engine_id": engine_id},
        )
        assert response.status_code == 200, response.text

    project = await client.post("/api/v1/projects", json={"name": "configured-pipeline"})
    project_id = project.json()["id"]
    configured = await client.put(
        f"/api/v1/projects/{project_id}/pipeline",
        json={
            "isolate_vocals": True,
            "transcribe": True,
            "speaker_count": 2,
            "language": "en",
        },
    )
    assert configured.status_code == 200, configured.text

    wav = make_wav(tmp_path / "configured.wav", duration_s=4.0)
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": ("configured.wav", wav.read_bytes(), "audio/wav")},
    )
    media_id = uploaded.json()["id"]
    assert await _drain(application, session_factory, settings) == 1

    queued = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "run_pipeline", "params": {}},
    )
    assert queued.status_code == 201, queued.text
    assert queued.json()["type"] == "separate"
    assert await _drain(application, session_factory, settings) == 3

    detail = await client.get(f"/api/v1/media/{media_id}")
    kinds = {asset["kind"] for asset in detail.json()["assets"]}
    assert {"vocal_stem", "instrumental_stem", "transcript"} <= kinds
    segments = await client.get(f"/api/v1/media/{media_id}/segments")
    assert segments.json()["revision"]["rev"] == 2
    assert all(segment["text"] for segment in segments.json()["segments"])

    rerun = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "run_pipeline", "params": {}},
    )
    assert rerun.status_code == 201
    blocked_export = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "export_speakers", "params": {}},
    )
    assert blocked_export.status_code == 409
    assert "must complete" in blocked_export.json()["detail"]


async def test_duplicate_upload_rejected(api, session_factory, settings, tmp_path):
    client, _ = api
    r = await client.post("/api/v1/projects", json={"name": "dupes"})
    project_id = r.json()["id"]
    wav = make_wav(tmp_path / "dup.wav")
    payload = wav.read_bytes()
    r1 = await client.post(
        f"/api/v1/projects/{project_id}/media", files={"file": ("a.wav", payload, "audio/wav")}
    )
    assert r1.status_code == 201
    r2 = await client.post(
        f"/api/v1/projects/{project_id}/media", files={"file": ("b.wav", payload, "audio/wav")}
    )
    assert r2.status_code == 409
