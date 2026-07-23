"""Voice Lab API/job coverage for upload and OpenAI-script modes."""

from datetime import UTC, datetime

import httpx
import pytest

from studio.db.models import (
    ConsentType,
    Job,
    RenderStatus,
    VoiceLabRender,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.openai_tts import OpenAiTts
from studio.services import openai_speech
from tests.conftest import drain_jobs, make_test_app, make_wav, requires_db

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
                consent_type=ConsentType.SELF,
                consent_reference="test owner consent",
                consent_attested_by="Test Admin",
                consent_attested_at=datetime.now(UTC),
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
        make_wav(out_wav, duration_s=1.0)

    monkeypatch.setattr(OpenAiTts, "generate", fake_generate)
    response = await client.post(
        "/api/v1/voice-lab/renders/script",
        json={
            "text": "A private test script.",
            "voice_profile_id": profile_id,
            "voice": "cedar",
            "instructions": "Speak clearly.",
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
        assert job.payload["script"] == "[redacted after dispatch]"
        assert "A private test script" not in str(render.params)

    listing = await client.get("/api/v1/voice-lab/renders")
    assert listing.status_code == 200
    assert listing.json()[0]["mode"] == "script"
    assert listing.json()[0]["job"]["status"] == "succeeded"
    assert listing.json()[0]["job"]["progress_message"] == "saving Voice Lab result"


async def test_voice_lab_rejects_script_without_openai_key(
    voice_lab_api, settings, monkeypatch
):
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
        streaming_wav[data_offset + 4 : data_offset + 8] = (0xFFFFFFFF).to_bytes(
            4, "little"
        )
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
