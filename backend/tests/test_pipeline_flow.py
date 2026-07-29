"""End-to-end pipeline through the real API with stub engines:
upload → ingest → isolate → diarize → transcribe → human edit → restore → export."""

import io
import json
import zipfile

import httpx
import numpy as np
import pytest
import soundfile as sf

from studio.db.models import Setting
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
        json={
            "preset": "transcribe",
            "params": {
                "engine": "stub-asr",
                "stub_transcription_confidence": 0.45,
            },
        },
    )
    assert r.status_code == 201
    transcribe_job_id = r.json()["id"]
    await _drain(application, session_factory, settings)
    routed_job = (await client.get(f"/api/v1/jobs/{transcribe_job_id}")).json()
    assert len(routed_job["route_decision_ids"]) == 1
    route_decision_id = routed_job["route_decision_ids"][0]
    route_decisions = (await client.get("/api/v1/route-decisions?capability=asr")).json()
    route = next(item for item in route_decisions if item["id"] == route_decision_id)
    assert route["project_id"] == project_id
    assert route["selected_provider_id"] is not None
    assert route["evaluation_run_id"] is not None
    r = await client.get(f"/api/v1/media/{media_id}/segments")
    seg_body = r.json()
    assert seg_body["revision"]["rev"] == 2
    assert seg_body["revision"]["has_diarization"] is True
    assert seg_body["revision"]["has_transcription"] is True
    assert seg_body["revision"]["transcription_mode"] == "speaker_aligned"
    assert all(s["text"] for s in seg_body["segments"])
    assert all(s["confidence"] == 0.9 for s in seg_body["segments"])
    assert all(s["transcription_confidence"] == 0.45 for s in seg_body["segments"])
    assert all(s["words"] for s in seg_body["segments"])
    assert all(
        word["alignment"] == "model_timestamp"
        for segment in seg_body["segments"]
        for word in segment["words"]
    )
    media_after_transcribe = (await client.get(f"/api/v1/media/{media_id}")).json()
    transcript_asset = next(
        asset for asset in media_after_transcribe["assets"] if asset["kind"] == "transcript"
    )
    assert transcript_asset["meta"]["routing"]["route_decision_ids"] == [route_decision_id]
    usage = (await client.get("/api/v1/provider-usage")).json()
    stub_asr_usage = next(
        item for item in usage if item["provider_key"] == "stub-asr" and item["capability"] == "asr"
    )
    assert stub_asr_usage["requests"] >= 1
    assert stub_asr_usage["failures"] == 0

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
    assert all(s["transcription_confidence"] == 0.45 for s in r.json()["segments"])
    assert all(s["words"] for s in r.json()["segments"])

    # Canonical transcript downloads are rendered from the current revision and
    # resolve mutable speaker labels instead of serving the transcription snapshot.
    project_speakers = await client.get(f"/api/v1/projects/{project_id}/speakers")
    alice_id = next(s["id"] for s in project_speakers.json() if s["label"] == "alice")
    renamed = await client.patch(f"/api/v1/speakers/{alice_id}", json={"label": "Alice Smith"})
    assert renamed.status_code == 200
    transcript = await client.get(f"/api/v1/media/{media_id}/transcript", params={"format": "json"})
    assert transcript.status_code == 200
    exported = transcript.json()
    assert {row["speaker"] for row in exported["segments"]} == {"Alice Smith", "bob"}
    assert exported["caption_qa"]["checked_cues"] == len(exported["segments"])
    assert exported["transcription_confidence_qa"]["issue_count"] == len(
        exported["segments"]
    )
    assert all(
        row["transcription_confidence"] == 0.45
        for row in exported["segments"]
    )
    assert all(row["words"] for row in exported["segments"])
    assert transcript.headers["x-caption-qa-issue-count"] == str(
        exported["caption_qa"]["issue_count"]
    )
    caption_qa = await client.get(f"/api/v1/media/{media_id}/caption-qa")
    assert caption_qa.status_code == 200, caption_qa.text
    assert caption_qa.json() == exported["caption_qa"]
    transcription_qa = await client.get(
        f"/api/v1/media/{media_id}/transcription-confidence-qa"
    )
    assert transcription_qa.status_code == 200, transcription_qa.text
    assert transcription_qa.json() == exported["transcription_confidence_qa"]
    assert transcript.headers["x-transcription-qa-passed"] == "false"
    assert transcript.headers["x-transcription-qa-issue-count"] == str(
        len(exported["segments"])
    )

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
        json={
            "preset": "transcribe",
            "params": {
                "engine": "stub-asr",
                "force_alignment": True,
                "alignment_engine": "stub-alignment",
            },
        },
    )
    assert queued.status_code == 201, queued.text
    duplicate = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={
            "preset": "transcribe",
            "params": {
                "engine": "stub-asr",
                "force_alignment": True,
                "alignment_engine": "stub-alignment",
            },
        },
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
    assert blob["words"]
    assert all(word["alignment"] == "forced_alignment" for word in blob["words"])
    assert {word["engine_id"] for word in blob["words"]} == {"stub-alignment"}

    detail = (await client.get(f"/api/v1/media/{media_id}")).json()
    assert detail["has_diarization"] is False
    assert detail["transcription"]["status"] == "complete"
    assert detail["transcription"]["mode"] == "single_blob"

    # A transcript-only blob must not masquerade as diarization in project totals.
    stats = (await client.get(f"/api/v1/projects/{project_id}/stats")).json()
    assert stats["speaker_count"] == 0
    assert stats["segment_count"] == 0

    transcript = await client.get(f"/api/v1/media/{media_id}/transcript", params={"format": "srt"})
    assert transcript.status_code == 200
    assert "SPEAKER_00:" in transcript.text
    assert transcript.headers["x-caption-qa-passed"] in {"true", "false"}
    blocked = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "export_speakers", "params": {}},
    )
    assert blocked.status_code == 409


async def test_overlap_diarization_requires_and_preserves_human_confirmation(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    project = await client.post("/api/v1/projects", json={"name": "overlap-review"})
    project_id = project.json()["id"]
    wav = make_wav(tmp_path / "overlap.wav", duration_s=4.0)
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": ("overlap.wav", wav.read_bytes(), "audio/wav")},
    )
    media_id = uploaded.json()["id"]
    assert await _drain(application, session_factory, settings) == 1

    queued = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={
            "preset": "diarize",
            "params": {
                "engine": "stub-diarization",
                "stub_overlap": True,
                "detect_overlaps": True,
            },
        },
    )
    assert queued.status_code == 201, queued.text
    assert await _drain(application, session_factory, settings) == 1
    current = (await client.get(f"/api/v1/media/{media_id}/segments")).json()
    detected = [
        segment
        for segment in current["segments"]
        if segment["overlap_status"] == "detected"
    ]
    assert len(detected) == 4
    assert {(row["start_ms"], row["end_ms"]) for row in detected} == {
        (1750, 2000),
        (2000, 2250),
    }

    qa = await client.get(f"/api/v1/media/{media_id}/diarization-overlap-qa")
    assert qa.status_code == 200, qa.text
    assert qa.json()["passed"] is False
    assert qa.json()["detected_pair_count"] == 2
    assert qa.json()["total_overlap_ms"] == 500

    saved = await client.post(
        f"/api/v1/media/{media_id}/segments",
        json={
            "note": "confirmed crosstalk",
            "segments": [
                {
                    "start_ms": segment["start_ms"],
                    "end_ms": segment["end_ms"],
                    "speaker_label": segment["speaker_label"],
                    "text": segment["text"],
                    "confidence": segment["confidence"],
                    "overlap_status": (
                        "confirmed"
                        if segment["overlap_status"] == "detected"
                        else "none"
                    ),
                    "overlap_confidence": segment["overlap_confidence"],
                }
                for segment in current["segments"]
            ],
        },
    )
    assert saved.status_code == 201, saved.text
    qa = await client.get(f"/api/v1/media/{media_id}/diarization-overlap-qa")
    assert qa.json()["passed"] is True
    assert qa.json()["confirmed_pair_count"] == 2

    restored = await client.post(
        f"/api/v1/media/{media_id}/revisions/1/restore"
    )
    assert restored.status_code == 200, restored.text
    restored_segments = (
        await client.get(f"/api/v1/media/{media_id}/segments")
    ).json()["segments"]
    assert sum(
        row["overlap_status"] == "detected"
        for row in restored_segments
    ) == 4


async def test_engines_and_settings_surface(api, session_factory):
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
    async with session_factory() as session:
        stored = await session.get(Setting, "hf_token")
        assert stored is not None
        assert stored.value.startswith("enc:v1:")
        assert "hf_secret123" not in stored.value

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
        "detect_overlaps": True,
        "channel_mode": "auto",
        # A fresh project should transcribe by default — the first processing
        # run must produce the artifact new users expect.
        "transcribe": True,
        "force_alignment": False,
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
        "detect_overlaps": True,
        "channel_mode": "auto",
        "transcribe": True,
        "force_alignment": True,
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
        ("alignment", "stub-alignment"),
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
            "detect_overlaps": True,
            "transcribe": True,
            "force_alignment": True,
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
    assert all(
        word["alignment"] == "forced_alignment"
        for segment in segments.json()["segments"]
        for word in segment["words"]
    )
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


async def test_resumable_upload_can_queue_pipeline_after_ingest(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    for task, engine_id in (
        ("diarization", "stub-diarization"),
        ("asr", "stub-asr"),
    ):
        response = await client.put(
            "/api/v1/engines/default",
            json={"task": task, "engine_id": engine_id},
        )
        assert response.status_code == 200, response.text

    project = await client.post(
        "/api/v1/projects",
        json={"name": "process-after-upload"},
    )
    project_id = project.json()["id"]
    wav = make_wav(tmp_path / "automatic-pipeline.wav", duration_s=4.0)
    payload = wav.read_bytes()

    created = await client.post(
        f"/api/v1/projects/{project_id}/media/uploads",
        json={
            "display_name": wav.name,
            "filename": wav.name,
            "content_type": "audio/wav",
            "size_bytes": len(payload),
            "source_size_bytes": len(payload),
            "process_after_upload": True,
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["process_after_upload"] is True
    upload_id = created.json()["id"]

    uploaded = await client.put(
        f"/api/v1/media/uploads/{upload_id}?offset=0",
        content=payload,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert uploaded.status_code == 200, uploaded.text
    completed = await client.post(f"/api/v1/media/uploads/{upload_id}/complete")
    assert completed.status_code == 201, completed.text
    media_id = completed.json()["id"]

    assert await _drain(application, session_factory, settings) == 3
    jobs = await client.get(f"/api/v1/jobs?project_id={project_id}&limit=20")
    assert jobs.status_code == 200, jobs.text
    assert {
        (job["type"], job["status"])
        for job in jobs.json()
        if job["media_file_id"] == media_id
    } == {
        ("ingest", "succeeded"),
        ("diarize", "succeeded"),
        ("transcribe", "succeeded"),
    }
    detail = await client.get(f"/api/v1/media/{media_id}")
    assert detail.json()["status"] == "ready"
    assert detail.json()["has_diarization"] is True
    assert detail.json()["transcription"]["text_segment_count"] > 0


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


async def test_multitrack_channels_remain_attributed_through_diarization_and_transcript(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": "multitrack interview"},
    )
    project_id = project.json()["id"]

    sample_rate = 16_000
    time = np.arange(sample_rate * 6, dtype=np.float32) / sample_rate
    multitrack = np.stack(
        [
            0.10 * np.sin(2 * np.pi * 220 * time),
            0.20 * np.sin(2 * np.pi * 330 * time),
            0.30 * np.sin(2 * np.pi * 440 * time),
        ],
        axis=1,
    )
    wav = tmp_path / "three-channel.wav"
    sf.write(wav, multitrack, sample_rate, subtype="PCM_16")
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": (wav.name, wav.read_bytes(), "audio/wav")},
    )
    assert uploaded.status_code == 201, uploaded.text
    media_id = uploaded.json()["id"]
    assert await _drain(application, session_factory, settings) == 1

    detail = (
        await client.get(f"/api/v1/media/{media_id}")
    ).json()
    master = next(asset for asset in detail["assets"] if asset["kind"] == "master_wav")
    proxy = next(asset for asset in detail["assets"] if asset["kind"] == "proxy_wav")
    assert master["meta"]["channels"] == 3
    assert len(master["meta"]["channel_labels"]) == 3
    assert proxy["meta"]["channels"] == 1

    queued = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={
            "preset": "diarize",
            "params": {
                "engine": "stub-diarization",
                "channel_mode": "per_channel",
            },
        },
    )
    assert queued.status_code == 201, queued.text
    assert await _drain(application, session_factory, settings) == 1

    detail = (
        await client.get(f"/api/v1/media/{media_id}")
    ).json()
    channel_assets = [
        asset for asset in detail["assets"] if asset["kind"] == "audio_channel"
    ]
    assert len(channel_assets) == 3
    assert {
        asset["meta"]["channel_index"] for asset in channel_assets
    } == {0, 1, 2}
    assert all(
        asset["meta"]["source_master_sha256"] == master["sha256"]
        for asset in channel_assets
    )

    response = await client.get(f"/api/v1/media/{media_id}/segments")
    assert response.status_code == 200, response.text
    segments = response.json()["segments"]
    assert len(segments) == 9
    assert {segment["channel_index"] for segment in segments} == {0, 1, 2}
    assert all(segment["channel_label"] for segment in segments)
    assert all(
        segment["speaker_label"].startswith(
            f"CH{segment['channel_index'] + 1:02d}_"
        )
        for segment in segments
    )
    assert all(segment["overlap_status"] == "detected" for segment in segments)

    queued = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={
            "preset": "transcribe",
            "params": {"engine": "stub-asr"},
        },
    )
    assert queued.status_code == 201, queued.text
    assert await _drain(application, session_factory, settings) == 1

    response = await client.get(f"/api/v1/media/{media_id}/segments")
    transcribed = response.json()["segments"]
    assert len(transcribed) == 9
    assert all(segment["text"] for segment in transcribed)
    assert {segment["channel_index"] for segment in transcribed} == {0, 1, 2}

    exported = await client.get(
        f"/api/v1/media/{media_id}/transcript",
        params={"format": "json"},
    )
    assert exported.status_code == 200, exported.text
    transcript = exported.json()
    assert {
        segment["channel_index"] for segment in transcript["segments"]
    } == {0, 1, 2}
    assert all(segment["channel_label"] for segment in transcript["segments"])


async def test_audio_restoration_is_routed_versioned_and_streamable(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": "restoration"},
    )
    project_id = project.json()["id"]
    sample_rate = 16_000
    time = np.arange(sample_rate, dtype=np.float32) / sample_rate
    noisy = (
        0.2 * np.sin(2 * np.pi * 60 * time)
        + 0.1 * np.sin(2 * np.pi * 440 * time)
    )
    wav = tmp_path / "hum.wav"
    sf.write(wav, noisy, sample_rate, subtype="PCM_16")
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": (wav.name, wav.read_bytes(), "audio/wav")},
    )
    media_id = uploaded.json()["id"]
    assert await _drain(application, session_factory, settings) == 1

    queued = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={
            "preset": "remove_audio_hum",
            "params": {"hum_frequency": 60, "hum_harmonics": 1},
        },
    )
    assert queued.status_code == 201, queued.text
    job_id = queued.json()["id"]
    assert queued.json()["type"] == "restore_audio"
    assert await _drain(application, session_factory, settings) == 1

    job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
    assert len(job["route_decision_ids"]) == 1
    detail = (await client.get(f"/api/v1/media/{media_id}")).json()
    restored = next(
        asset for asset in detail["assets"] if asset["kind"] == "restored_audio"
    )
    assert restored["engine_id"] == "studio-scipy-restoration"
    assert restored["meta"]["preset"] == "remove_hum"
    assert restored["meta"]["generative"] is False
    assert restored["meta"]["report"]["operations"] == ["hum_removal"]
    # Restoration runs on the ingest-normalized 48 kHz master, not the raw upload rate.
    assert restored["meta"]["report"]["sample_rate"] == 48_000
    assert restored["meta"]["routing"]["route_decision_ids"] == (
        job["route_decision_ids"]
    )

    streamed = await client.get(
        f"/api/v1/media/{media_id}/audio",
        params={"kind": "restored_audio"},
    )
    assert streamed.status_code == 200, streamed.text
    assert streamed.headers["content-type"].startswith("audio/wav")


async def test_audio_event_analysis_is_routed_and_returns_timed_review_evidence(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": "audio events"},
    )
    project_id = project.json()["id"]
    wav = make_wav(tmp_path / "events.wav", duration_s=3.0)
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": (wav.name, wav.read_bytes(), "audio/wav")},
    )
    media_id = uploaded.json()["id"]
    assert await _drain(application, session_factory, settings) == 1

    queued = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={
            "preset": "analyze_audio_events",
            "params": {"engine": "stub-audio-events"},
        },
    )
    assert queued.status_code == 201, queued.text
    job_id = queued.json()["id"]
    assert queued.json()["type"] == "analyze_audio_events"
    assert await _drain(application, session_factory, settings) == 1

    job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
    assert len(job["route_decision_ids"]) == 1
    detail = (await client.get(f"/api/v1/media/{media_id}")).json()
    analysis = next(
        asset
        for asset in detail["assets"]
        if asset["kind"] == "audio_event_analysis"
    )
    assert analysis["engine_id"] == "stub-audio-events"
    assert analysis["meta"]["event_count"] == 3
    downloaded = await client.get(
        f"/api/v1/assets/{analysis['id']}/download",
        params={"inline": "true"},
    )
    assert downloaded.status_code == 200, downloaded.text
    payload = downloaded.json()
    assert payload["schema"] == "identity-media-studio.audio-events.v1"
    assert [event["category"] for event in payload["events"]] == [
        "silence",
        "music",
        "applause",
    ]
    assert payload["events"][0]["start_ms"] == 0
    assert payload["events"][-1]["end_ms"] == payload["duration_ms"]


async def test_loudness_delivery_is_two_pass_versioned_and_streamable(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": "loudness delivery"},
    )
    project_id = project.json()["id"]
    sample_rate = 48_000
    frames = sample_rate * 4
    time = np.arange(frames, dtype=np.float32) / sample_rate
    envelope = 0.5 + 0.5 * np.sin(2 * np.pi * 0.4 * time)
    mono = 0.035 * envelope * np.sin(2 * np.pi * 220 * time)
    wav = tmp_path / "dialogue.wav"
    sf.write(wav, np.column_stack((mono, mono * 0.8)), sample_rate, subtype="PCM_24")
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": (wav.name, wav.read_bytes(), "audio/wav")},
    )
    media_id = uploaded.json()["id"]
    assert await _drain(application, session_factory, settings) == 1

    queued = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={
            "preset": "normalize_dialogue",
            "params": {"integrated_lufs": -10},
        },
    )
    assert queued.status_code == 201, queued.text
    assert queued.json()["type"] == "normalize_audio"
    assert await _drain(application, session_factory, settings) == 1

    detail = (await client.get(f"/api/v1/media/{media_id}")).json()
    normalized = next(
        asset for asset in detail["assets"] if asset["kind"] == "normalized_audio"
    )
    assert normalized["engine_id"] is None
    assert normalized["meta"]["preset"] == "dialogue"
    assert normalized["meta"]["generative"] is False
    assert normalized["meta"]["frames"] == frames
    report = normalized["meta"]["report"]
    assert report["schema"] == "identity-media-studio.loudness.v1"
    assert report["targets"]["integrated_lufs"] == -18
    assert abs(report["integrated_delta_lu"]) <= 1
    assert report["true_peak_overshoot_db"] <= 0.2
    assert report["ffmpeg_version"].startswith("ffmpeg version")

    streamed = await client.get(
        f"/api/v1/media/{media_id}/audio",
        params={"kind": "normalized_audio"},
    )
    assert streamed.status_code == 200, streamed.text
    assert streamed.headers["content-type"].startswith("audio/wav")


async def test_transcript_safety_and_human_reviewed_redaction(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": "transcript safety"},
    )
    project_id = project.json()["id"]
    wav = make_wav(tmp_path / "safety.wav", duration_s=3.0)
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": (wav.name, wav.read_bytes(), "audio/wav")},
    )
    media_id = uploaded.json()["id"]
    assert await _drain(application, session_factory, settings) == 1

    transcribe = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "transcribe", "params": {"engine": "stub-asr"}},
    )
    assert transcribe.status_code == 201, transcribe.text
    assert await _drain(application, session_factory, settings) == 1
    current = (await client.get(f"/api/v1/media/{media_id}/segments")).json()
    rows = current["segments"]
    rows[0]["text"] = (
        "Email jane@example.com or call 312-555-0199 about the diagnosis."
    )
    saved = await client.post(
        f"/api/v1/media/{media_id}/segments",
        json={
            "note": "add safety review fixture",
            "segments": [
                {
                    "start_ms": row["start_ms"],
                    "end_ms": row["end_ms"],
                    "speaker_label": row["speaker_label"] or "SPEAKER_00",
                    "confidence": row["confidence"],
                    "text": row["text"],
                    "overlap_status": row["overlap_status"],
                    "overlap_confidence": row["overlap_confidence"],
                    "channel_index": row["channel_index"],
                    "channel_label": row["channel_label"],
                }
                for row in rows
            ],
        },
    )
    assert saved.status_code == 201, saved.text

    queued = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "analyze_transcript_safety", "params": {}},
    )
    assert queued.status_code == 201, queued.text
    assert queued.json()["type"] == "analyze_transcript_safety"
    assert await _drain(application, session_factory, settings) == 1

    review = await client.get(f"/api/v1/media/{media_id}/transcript-safety")
    assert review.status_code == 200, review.text
    evidence = review.json()
    assert evidence["summary"]["finding_count"] == 3
    serialized = json.dumps(evidence)
    assert "jane@example.com" not in serialized
    assert "312-555-0199" not in serialized
    finding_ids = [finding["id"] for finding in evidence["findings"]]

    redaction = await client.post(
        f"/api/v1/media/{media_id}/transcript-redactions",
        json={
            "analysis_asset_id": next(
                asset["id"]
                for asset in (await client.get(f"/api/v1/media/{media_id}")).json()[
                    "assets"
                ]
                if asset["kind"] == "transcript_safety_analysis"
            ),
            "finding_ids": finding_ids,
            "replacement_style": "category",
            "allow_remaining_findings": False,
            "human_reviewed": True,
            "reason": "Remove every detected risk before client delivery",
        },
    )
    assert redaction.status_code == 201, redaction.text
    assert redaction.json()["type"] == "redact_transcript"
    assert await _drain(application, session_factory, settings) == 1
    detail = (await client.get(f"/api/v1/media/{media_id}")).json()
    output = next(
        asset for asset in detail["assets"] if asset["kind"] == "redacted_transcript"
    )
    assert output["meta"]["selected_finding_count"] == 3
    assert output["meta"]["remaining_finding_count"] == 0
    assert output["meta"]["reviewed_by"] == "admin@studio.test"
    downloaded = await client.get(
        f"/api/v1/assets/{output['id']}/download",
        params={"inline": "true"},
    )
    assert downloaded.status_code == 200, downloaded.text
    redacted_payload = downloaded.json()
    assert redacted_payload["review"]["human_reviewed"] is True
    redacted_text = redacted_payload["segments"][0]["text"]
    assert "jane@example.com" not in redacted_text
    assert "312-555-0199" not in redacted_text
    assert "diagnosis" not in redacted_text


async def test_transcript_translation_is_routed_and_aligned(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": "aligned translation"},
    )
    project_id = project.json()["id"]
    wav = make_wav(tmp_path / "translation.wav", duration_s=3.0)
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": (wav.name, wav.read_bytes(), "audio/wav")},
    )
    media_id = uploaded.json()["id"]
    assert await _drain(application, session_factory, settings) == 1
    queued_asr = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "transcribe", "params": {"engine": "stub-asr"}},
    )
    assert queued_asr.status_code == 201, queued_asr.text
    assert await _drain(application, session_factory, settings) == 1
    source_before = (await client.get(f"/api/v1/media/{media_id}/segments")).json()

    queued = await client.post(
        f"/api/v1/media/{media_id}/process",
        json={
            "preset": "translate_transcript",
            "params": {
                "source_language": "en-US",
                "target_language": "es-MX",
                "engine": "stub-translation",
            },
        },
    )
    assert queued.status_code == 201, queued.text
    assert queued.json()["type"] == "translate_transcript"
    assert await _drain(application, session_factory, settings) == 1

    detail = (await client.get(f"/api/v1/media/{media_id}")).json()
    asset = next(
        row for row in detail["assets"] if row["kind"] == "translated_transcript"
    )
    assert asset["engine_id"] == "stub-translation"
    assert asset["meta"]["source_language"] == "en"
    assert asset["meta"]["target_language"] == "es"
    assert asset["meta"]["source_alignment"] == "revision_segment_time"
    assert asset["meta"]["translated_word_timing_claim"] is False
    translated = await client.get(
        f"/api/v1/assets/{asset['id']}/download",
        params={"inline": "true"},
    )
    assert translated.status_code == 200, translated.text
    payload = translated.json()
    assert payload["source_revision_id"] == source_before["revision"]["id"]
    assert len(payload["segments"]) == len(source_before["segments"])
    for source, output in zip(source_before["segments"], payload["segments"], strict=True):
        assert output["source_segment_id"] == source["id"]
        assert output["start_ms"] == source["start_ms"]
        assert output["end_ms"] == source["end_ms"]
        assert output["source_alignment"]["translated_word_timing_claim"] is False
        assert output["translated_text"].startswith("[es] ")
    source_after = (await client.get(f"/api/v1/media/{media_id}/segments")).json()
    assert source_after == source_before
