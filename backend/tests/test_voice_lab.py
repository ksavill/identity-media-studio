"""Voice Lab API/job coverage for upload and OpenAI-script modes."""

import httpx
import numpy as np
import pytest
import soundfile as sf
import sqlalchemy as sa

from studio.db.models import (
    Asset,
    AuditEvent,
    Job,
    RenderStatus,
    VoiceLabRender,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.openai_tts import OpenAiTts
from studio.services import openai_speech
from tests.conftest import drain_jobs, make_test_app, make_wav, requires_db


def _speech_like_wav(path, *, duration_s: float = 2.0, sample_rate: int = 16_000):
    """Broadband, speech-like audio so the Studio synthetic-audio spread-spectrum
    watermark is reliably detectable (a pure tone from make_wav is not)."""
    rng = np.random.default_rng(42)
    t = np.arange(int(duration_s * sample_rate)) / sample_rate
    envelope = 0.35 + 0.65 * np.square(np.sin(2 * np.pi * 2.7 * t))
    signal = envelope * (
        0.11 * np.sin(2 * np.pi * 173 * t)
        + 0.035 * np.sin(2 * np.pi * 347 * t)
        + 0.008 * rng.standard_normal(t.shape[0])
    )
    sf.write(str(path), signal.astype(np.float32), sample_rate, subtype="PCM_16")
    return path

pytestmark = requires_db


@pytest.fixture
async def voice_lab_api(session_factory, settings):
    async with session_factory() as session:
        session.add(
            VoiceProfile(
                name="Voice Lab target",
                description="test profile",
                status=VoiceProfileStatus.READY,
                engine_id="stub-vc",
                artifacts={},
                reference_asset_ids=[],
            )
        )
        await session.commit()

    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text
            profiles = await client.get("/api/v1/voice-profiles")
            profile_id = next(p["id"] for p in profiles.json() if p["name"] == "Voice Lab target")
            yield client, application, profile_id


async def _drain(application, session_factory, settings):
    return await drain_jobs(
        session_factory, application.state.storage, application.state.engines, settings
    )


async def test_voice_lab_upload_whole_file_render(
    voice_lab_api, session_factory, settings, tmp_path
):
    client, application, profile_id = voice_lab_api
    wav = make_wav(tmp_path / "voice-lab.wav", duration_s=1.5)
    response = await client.post(
        "/api/v1/voice-lab/renders/upload",
        data={
            "voice_profile_id": profile_id,
            "isolate_vocals": "false",
            "pitch_shift_semitones": "-3",
        },
        files={"file": ("voice-lab.wav", wav.read_bytes(), "audio/wav")},
    )
    assert response.status_code == 201, response.text
    assert response.json()["job"]["status"] == "queued"
    assert response.json()["job"]["progress"] == 0
    assert response.json()["params"]["pitch_shift_semitones"] == -3
    render_id = response.json()["id"]

    assert await _drain(application, session_factory, settings) == 1
    result = await client.get(f"/api/v1/voice-lab/renders/{render_id}")
    assert result.status_code == 200
    assert result.json()["status"] == "succeeded"
    assert result.json()["engine_id"] == "stub-vc"
    assert result.json()["job"]["status"] == "succeeded"
    assert result.json()["job"]["progress"] == 1

    source = await client.get(
        f"/api/v1/voice-lab/renders/{render_id}/audio", params={"kind": "source"}
    )
    output = await client.get(
        f"/api/v1/voice-lab/renders/{render_id}/audio", params={"kind": "output"}
    )
    assert source.status_code == 200
    assert output.status_code == 200
    assert output.headers["content-type"].startswith("audio/wav")
    assert output.headers["x-studio-synthetic-audio"] == "true"
    output_asset_id = result.json()["output_asset_id"]
    detection = await client.get(
        f"/api/v1/assets/{output_asset_id}/detect-synthetic-audio"
    )
    assert detection.status_code == 200, detection.text
    assert detection.json()["status"] == "verified"
    assert detection.json()["claim_valid"] is True
    assert detection.json()["signal_detected"] is True

    downloaded = await client.get(
        f"/api/v1/voice-lab/renders/{render_id}/audio",
        params={"kind": "output", "download": "true"},
    )
    assert downloaded.status_code == 200

    source_asset_id = result.json()["source_asset_id"]
    deleted = await client.delete(f"/api/v1/voice-lab/renders/{render_id}")
    assert deleted.status_code == 204, deleted.text
    assert (await client.get(f"/api/v1/voice-lab/renders/{render_id}")).status_code == 404
    assert (
        await client.get(
            f"/api/v1/voice-lab/renders/{render_id}/audio",
            params={"kind": "output"},
        )
    ).status_code == 404
    listing = await client.get("/api/v1/voice-lab/renders")
    assert all(row["id"] != render_id for row in listing.json())
    async with session_factory() as session:
        assert await session.get(VoiceLabRender, render_id) is None
        assert await session.get(Asset, source_asset_id) is not None
        assert await session.get(Asset, output_asset_id) is not None
        audit = (
            await session.execute(
                sa.select(AuditEvent).where(
                    AuditEvent.action == "voice_lab_render_deleted",
                    AuditEvent.entity_id == render_id,
                )
            )
        ).scalar_one()
        assert audit.actor == "admin@studio.test"
        assert audit.details["artifacts_retained_for_audit"] is True


async def test_voice_lab_active_audition_cannot_be_deleted(
    voice_lab_api,
    tmp_path,
):
    client, _, profile_id = voice_lab_api
    wav = make_wav(tmp_path / "active-voice-lab.wav", duration_s=0.5)
    response = await client.post(
        "/api/v1/voice-lab/renders/upload",
        data={
            "voice_profile_id": profile_id,
            "isolate_vocals": "false",
            "pitch_shift_semitones": "0",
        },
        files={"file": ("active-voice-lab.wav", wav.read_bytes(), "audio/wav")},
    )
    assert response.status_code == 201, response.text
    refused = await client.delete(
        f"/api/v1/voice-lab/renders/{response.json()['id']}"
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "voice_lab_render_active"


async def test_voice_lab_script_uses_openai_carrier_and_redacts_text(
    voice_lab_api, session_factory, settings, tmp_path, monkeypatch
):
    client, application, profile_id = voice_lab_api
    key = await client.put(
        "/api/v1/settings", json={"key": "openai_api_key", "value": "sk-test-only"}
    )
    assert key.status_code == 200

    def fake_generate(self, text, out_wav, params, secrets):
        assert text == "A private test script."
        assert params["voice"] == "cedar"
        assert params["speed"] == 0.9
        assert params["instructions"] == (
            "Use a calm emotional delivery. Use a documentary speaking style. "
            "Use expressive intonation. Speak clearly."
        )
        _speech_like_wav(out_wav)

    monkeypatch.setattr(OpenAiTts, "generate", fake_generate)
    response = await client.post(
        "/api/v1/voice-lab/renders/script",
        json={
            "text": "A private test script.",
            "voice_profile_id": profile_id,
            "voice": "cedar",
            "instructions": "Speak clearly.",
            "speech_controls": {
                "pace": 0.9,
                "emotion": "calm",
                "style": "documentary",
                "intonation": "expressive",
            },
            "pitch_shift_semitones": 4,
        },
    )
    assert response.status_code == 201, response.text
    render_id = response.json()["id"]

    assert await _drain(application, session_factory, settings) == 1
    async with session_factory() as session:
        render = await session.get(VoiceLabRender, render_id)
        job = await session.get(Job, render.job_id)
        assert render.status == RenderStatus.SUCCEEDED
        assert render.params["pitch_shift_semitones"] == 4
        assert render.provenance["speech_controls"]["applied"]["pace"]["mode"] == "native"
        assert (
            render.provenance["speech_controls"]["applied"]["emotion"]["mode"]
            == "instruction_guided"
        )
        assert job.payload["script"] == "[redacted after dispatch]"
        assert job.payload["tts_text"] == "[redacted after dispatch]"
        assert "A private test script" not in str(render.params)

    listing = await client.get("/api/v1/voice-lab/renders")
    assert listing.status_code == 200
    assert listing.json()[0]["mode"] == "script"
    assert listing.json()[0]["job"]["status"] == "succeeded"
    assert listing.json()[0]["job"]["progress_message"] == "saving Voice Lab result"


async def test_voice_lab_freezes_project_pronunciation_snapshot(
    voice_lab_api, session_factory, settings, monkeypatch
):
    client, application, profile_id = voice_lab_api
    key = await client.put(
        "/api/v1/settings", json={"key": "openai_api_key", "value": "sk-test-only"}
    )
    assert key.status_code == 200
    project = await client.post(
        "/api/v1/projects",
        json={"name": "Pronunciation project"},
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]
    dictionary = await client.post(
        f"/api/v1/projects/{project_id}/pronunciations/entries",
        json={
            "phrase": "IMS",
            "pronunciation": "eye em ess",
            "alphabet": "alias",
            "language": "en",
        },
    )
    assert dictionary.status_code == 201, dictionary.text
    entry_id = dictionary.json()["entries"][0]["id"]
    fingerprint = dictionary.json()["fingerprint"]

    def fake_generate(self, text, out_wav, params, secrets):
        assert text == "Welcome to eye em ess."
        assert params["language"] == "en-us"
        assert "pronunciation_hints" not in params
        _speech_like_wav(out_wav)

    monkeypatch.setattr(OpenAiTts, "generate", fake_generate)
    response = await client.post(
        "/api/v1/voice-lab/renders/script",
        json={
            "text": "Welcome to IMS.",
            "voice_profile_id": profile_id,
            "project_id": project_id,
            "language": "en-US",
            "voice": "marin",
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["project_id"] == project_id
    assert response.json()["params"]["pronunciation"]["dictionary_revision"] == 1
    assert response.json()["params"]["pronunciation"]["dictionary_fingerprint"] == fingerprint
    assert response.json()["params"]["pronunciation"]["applied_alias_entry_ids"] == [entry_id]

    assert await _drain(application, session_factory, settings) == 1
    render_id = response.json()["id"]
    result = await client.get(f"/api/v1/voice-lab/renders/{render_id}")
    assert result.status_code == 200
    evidence = result.json()["provenance"]["pronunciation"]
    assert evidence["dictionary_fingerprint"] == fingerprint
    assert evidence["applied_alias_entry_ids"] == [entry_id]
    assert evidence["provider_supported_phoneme_alphabets"] == []

    changed = await client.patch(
        f"/api/v1/projects/{project_id}/pronunciations/entries/{entry_id}",
        json={"pronunciation": "I M S"},
    )
    assert changed.status_code == 200
    assert changed.json()["revision"] == 2
    assert changed.json()["fingerprint"] != fingerprint
    unchanged = await client.get(f"/api/v1/voice-lab/renders/{render_id}")
    assert unchanged.json()["provenance"]["pronunciation"]["dictionary_fingerprint"] == fingerprint


async def test_voice_lab_rejects_script_without_openai_key(voice_lab_api, settings, monkeypatch):
    client, _, profile_id = voice_lab_api
    monkeypatch.setattr(settings, "openai_api_key", None)
    response = await client.post(
        "/api/v1/voice-lab/renders/script",
        json={"text": "No key", "voice_profile_id": profile_id, "voice": "marin"},
    )
    assert response.status_code == 409


async def test_voice_lab_rejects_pitch_outside_applio_range(voice_lab_api, tmp_path):
    client, _, profile_id = voice_lab_api
    wav = make_wav(tmp_path / "voice-lab-pitch.wav", duration_s=1.0)

    upload = await client.post(
        "/api/v1/voice-lab/renders/upload",
        data={"voice_profile_id": profile_id, "pitch_shift_semitones": "25"},
        files={"file": ("voice-lab-pitch.wav", wav.read_bytes(), "audio/wav")},
    )
    script = await client.post(
        "/api/v1/voice-lab/renders/script",
        json={
            "text": "Pitch validation",
            "voice_profile_id": profile_id,
            "pitch_shift_semitones": -25,
        },
    )

    assert upload.status_code == 422
    assert script.status_code == 422


async def test_voice_preview_is_generated_once_then_served_from_cache(
    voice_lab_api, settings, tmp_path, monkeypatch
):
    client, _, _ = voice_lab_api
    key = await client.put(
        "/api/v1/settings", json={"key": "openai_api_key", "value": "sk-preview-test"}
    )
    assert key.status_code == 200
    generated: list[dict] = []

    async def fake_generate_speech(**kwargs):
        generated.append(kwargs)
        make_wav(kwargs["out_path"], duration_s=1.0)
        streaming_wav = bytearray(kwargs["out_path"].read_bytes())
        data_offset = streaming_wav.index(b"data")
        streaming_wav[4:8] = (0xFFFFFFFF).to_bytes(4, "little")
        streaming_wav[data_offset + 4 : data_offset + 8] = (0xFFFFFFFF).to_bytes(4, "little")
        kwargs["out_path"].write_bytes(streaming_wav)

    monkeypatch.setattr(openai_speech, "generate_speech", fake_generate_speech)
    cache_root = settings.data_dir / "cache" / "openai-voice-previews"
    preview_path = openai_speech.voice_preview_path(cache_root, "coral")
    preview_path.unlink(missing_ok=True)

    first = await client.post("/api/v1/voice-lab/voices/coral/preview")
    assert first.status_code == 200, first.text
    assert first.json() == {
        "voice": "coral",
        "model": openai_speech.DEFAULT_MODEL,
        "revision": openai_speech.VOICE_PREVIEW_REVISION,
        "cached": False,
    }
    assert generated[0]["text"] == openai_speech.VOICE_PREVIEW_TEXT
    assert generated[0]["instructions"] == openai_speech.VOICE_PREVIEW_INSTRUCTIONS

    audio = await client.get("/api/v1/voice-lab/voices/coral/preview")
    assert audio.status_code == 200
    assert audio.headers["content-type"].startswith("audio/wav")
    assert audio.headers["cache-control"] == "private, max-age=31536000, immutable"
    data_offset = audio.content.index(b"data")
    assert int.from_bytes(audio.content[4:8], "little") == len(audio.content) - 8
    assert int.from_bytes(audio.content[data_offset + 4 : data_offset + 8], "little") == (
        len(audio.content) - data_offset - 8
    )

    second = await client.post("/api/v1/voice-lab/voices/coral/preview")
    assert second.status_code == 200
    assert second.json()["cached"] is True
    assert len(generated) == 1


async def test_voice_preview_validates_voice_and_configuration(
    voice_lab_api, settings, monkeypatch
):
    client, _, _ = voice_lab_api
    monkeypatch.setattr(settings, "openai_api_key", None)

    missing_key = await client.post("/api/v1/voice-lab/voices/marin/preview")
    unknown_voice = await client.post("/api/v1/voice-lab/voices/unknown/preview")

    assert missing_key.status_code == 409
    assert unknown_voice.status_code == 404
