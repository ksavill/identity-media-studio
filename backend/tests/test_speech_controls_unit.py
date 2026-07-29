"""Provider-aware speech control normalization and resolution."""

from pathlib import Path

import pytest

from studio.engines.openai_tts import OpenAiTts
from studio.services import openai_speech, speech_controls


def test_openai_controls_distinguish_native_and_instruction_guided_modes():
    resolution = speech_controls.resolve(
        {
            "pace": 0.85,
            "emotion": "warm",
            "style": "documentary",
            "intonation": "expressive",
            "tone": "authoritative",
        },
        custom_instructions="Pause briefly after the title.",
        engine=OpenAiTts(),
    )

    assert resolution["provider_parameters"]["speed"] == 0.85
    assert resolution["applied"]["pace"] == {
        "mode": "native",
        "provider_parameter": "speed",
        "value": 0.85,
    }
    assert resolution["applied"]["emotion"]["deterministic"] is False
    assert resolution["unapplied"] == []
    assert resolution["compiled_instructions"] == (
        "Use a warm emotional delivery. Use a documentary speaking style. "
        "Use expressive intonation. Use the authoritative tone. "
        "Pause briefly after the title."
    )
    assert len(resolution["compiled_instructions_sha256"]) == 64


def test_control_validation_is_bounded_and_rejects_unknown_values():
    assert speech_controls.normalize_request({"pace": 4, "emotion": "calm"}) == {
        "pace": 4.0,
        "emotion": "calm",
    }
    for value in (
        {"pace": True},
        {"pace": 0.24},
        {"emotion": "melancholy"},
        {"unknown": "value"},
    ):
        with pytest.raises(speech_controls.SpeechControlError):
            speech_controls.normalize_request(value)


def test_unavailable_controls_are_explicit_and_fail_closed():
    class MinimalSpeech:
        id = "minimal"
        version = "1"
        speech_control_capabilities = {
            "schema": speech_controls.SCHEMA,
            "provider": "minimal",
            "model": "1",
            "controls": {},
        }

    resolution = speech_controls.resolve(
        {"pace": 1.1, "emotion": "calm"},
        custom_instructions="Read this clearly.",
        engine=MinimalSpeech(),
    )
    assert {item["control"] for item in resolution["unapplied"]} == {
        "pace",
        "emotion",
        "custom_instructions",
    }
    with pytest.raises(speech_controls.SpeechControlError, match="cannot apply"):
        speech_controls.require_supported(resolution)


def test_openai_adapter_forwards_resolved_native_speed(monkeypatch, tmp_path: Path):
    captured = {}

    async def fake_generate_speech(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(openai_speech, "generate_speech", fake_generate_speech)
    OpenAiTts().generate(
        "Provider-neutral input",
        tmp_path / "speech.wav",
        {
            "voice": "marin",
            "speed": 1.25,
            "instructions": "Use calm intonation.",
        },
        {"openai_api_key": "sk-test"},
    )

    assert captured["speed"] == 1.25
    assert captured["instructions"] == "Use calm intonation."
    assert captured["model"] == openai_speech.DEFAULT_MODEL
