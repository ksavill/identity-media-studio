"""OpenAI GPT-4o mini text-to-speech engine for Voice Lab."""

import asyncio
from pathlib import Path

from studio.engines.base import (
    RELEASE_CONFORMANCE,
    EngineStatus,
    Secrets,
    SpeechEngine,
)
from studio.services import openai_speech, speech_controls


class OpenAiTts(SpeechEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "openai-tts"
    display_name = "OpenAI text to speech (API)"
    local = False
    version = openai_speech.DEFAULT_MODEL
    speech_control_capabilities = speech_controls.OPENAI_CAPABILITIES
    description = (
        "Generates a controllable carrier performance from a script before RVC applies "
        "the selected target voice."
    )
    setup = [
        "Add an OpenAI API key in Settings or OPENAI_API_KEY in .env",
        "Use Settings -> Providers -> Test connection to verify model access",
    ]

    def status(self, secrets: Secrets) -> EngineStatus:
        if not secrets.get("openai_api_key"):
            return EngineStatus(False, "OpenAI API key not configured", self.setup)
        return EngineStatus(True)

    def generate(self, text: str, out_wav: Path, params: dict, secrets: Secrets) -> None:
        api_key = secrets.get("openai_api_key")
        if not api_key:
            raise RuntimeError("OpenAI API key is not configured")
        asyncio.run(
            openai_speech.generate_speech(
                api_key=api_key,
                text=text,
                voice=str(params.get("voice", "marin")),
                instructions=str(params.get("instructions", "")),
                speed=(
                    float(params["speed"])
                    if params.get("speed") is not None
                    else None
                ),
                out_path=out_wav,
                model=openai_speech.DEFAULT_MODEL,
            )
        )
