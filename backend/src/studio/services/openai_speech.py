"""OpenAI Speech API adapter used by Voice Lab.

The API key is supplied by the settings service and is never read from the
environment or logged here. Voice Lab requests WAV so RVC receives a lossless
carrier without an extra compressed-audio decode step.
"""

import asyncio
import hashlib
import uuid
from pathlib import Path

import httpx

API_ROOT = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini-tts"
VOICES = (
    "alloy",
    "ash",
    "ballad",
    "coral",
    "echo",
    "fable",
    "nova",
    "onyx",
    "sage",
    "shimmer",
    "verse",
    "marin",
    "cedar",
)
VOICE_PREVIEW_TEXT = (
    "This is an AI-generated OpenAI voice preview. Listen to my natural speaking pitch, "
    "tone, and cadence before selecting a performance voice."
)
VOICE_PREVIEW_INSTRUCTIONS = (
    "Speak naturally at your default pitch and pace. Do not imitate a character or alter "
    "your usual vocal register."
)
VOICE_PREVIEW_REVISION = hashlib.sha256(
    f"{DEFAULT_MODEL}\0{VOICE_PREVIEW_TEXT}\0{VOICE_PREVIEW_INSTRUCTIONS}".encode()
).hexdigest()[:12]
_preview_locks = {voice: asyncio.Lock() for voice in VOICES}


class OpenAiSpeechError(RuntimeError):
    pass


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
        detail = body.get("error", {}).get("message")
        if detail:
            return str(detail)[:1000]
    except (ValueError, AttributeError):
        pass
    return (response.text or response.reason_phrase)[:1000]


async def generate_speech(
    *,
    api_key: str,
    text: str,
    voice: str,
    instructions: str,
    speed: float | None = None,
    out_path: Path,
    model: str = DEFAULT_MODEL,
) -> None:
    if voice not in VOICES:
        raise OpenAiSpeechError(f"unsupported OpenAI voice {voice!r}")
    payload: dict[str, str | float] = {
        "model": model,
        "voice": voice,
        "input": text,
        "response_format": "wav",
    }
    if instructions.strip():
        payload["instructions"] = instructions.strip()
    if speed is not None:
        if isinstance(speed, bool) or not 0.25 <= float(speed) <= 4.0:
            raise OpenAiSpeechError("OpenAI speech speed must be from 0.25 to 4.0")
        payload["speed"] = float(speed)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=20.0)) as client:
            response = await client.post(
                f"{API_ROOT}/audio/speech",
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise OpenAiSpeechError(f"OpenAI speech request failed: {exc}") from None
    if response.status_code >= 400:
        raise OpenAiSpeechError(
            f"OpenAI speech request returned {response.status_code}: {_error_message(response)}"
        )
    if not response.content:
        raise OpenAiSpeechError("OpenAI speech request returned empty audio")
    await asyncio.to_thread(out_path.write_bytes, response.content)


def voice_preview_path(cache_root: Path, voice: str) -> Path:
    if voice not in VOICES:
        raise OpenAiSpeechError(f"unsupported OpenAI voice {voice!r}")
    return cache_root / f"{voice}-{VOICE_PREVIEW_REVISION}.wav"


def _finalize_streaming_wav(path: Path) -> None:
    """Replace OpenAI's open-ended streaming sizes with the cached file's exact sizes."""
    file_size = path.stat().st_size
    if file_size < 44 or file_size - 8 > 0xFFFFFFFF:
        raise OpenAiSpeechError("OpenAI voice preview returned an invalid WAV")

    with path.open("r+b") as wav:
        header = wav.read(12)
        if header[:4] != b"RIFF" or header[8:12] != b"WAVE":
            raise OpenAiSpeechError("OpenAI voice preview did not return a WAV")

        chunk_offset = 12
        while chunk_offset + 8 <= file_size:
            wav.seek(chunk_offset)
            chunk_header = wav.read(8)
            chunk_id = chunk_header[:4]
            chunk_size = int.from_bytes(chunk_header[4:8], "little")
            if chunk_id == b"data":
                data_size = file_size - chunk_offset - 8
                if data_size <= 0 or data_size > 0xFFFFFFFF:
                    raise OpenAiSpeechError("OpenAI voice preview returned empty audio")
                wav.seek(4)
                wav.write((file_size - 8).to_bytes(4, "little"))
                wav.seek(chunk_offset + 4)
                wav.write(data_size.to_bytes(4, "little"))
                return
            if chunk_size == 0xFFFFFFFF:
                break
            chunk_offset += 8 + chunk_size + (chunk_size & 1)

    raise OpenAiSpeechError("OpenAI voice preview WAV is missing audio data")


def _preview_is_ready(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size <= 44:
        return False
    try:
        _finalize_streaming_wav(path)
    except (OSError, OpenAiSpeechError):
        return False
    return True


async def ensure_voice_preview(*, api_key: str, voice: str, cache_root: Path) -> tuple[Path, bool]:
    """Generate one standardized preview per model/voice/prompt revision, then reuse it."""
    destination = voice_preview_path(cache_root, voice)
    if await asyncio.to_thread(_preview_is_ready, destination):
        return destination, True

    async with _preview_locks[voice]:
        if await asyncio.to_thread(_preview_is_ready, destination):
            return destination, True
        await asyncio.to_thread(cache_root.mkdir, parents=True, exist_ok=True)
        staged = cache_root / f".{voice}-{uuid.uuid4().hex}.wav"
        try:
            await generate_speech(
                api_key=api_key,
                text=VOICE_PREVIEW_TEXT,
                voice=voice,
                instructions=VOICE_PREVIEW_INSTRUCTIONS,
                out_path=staged,
            )
            await asyncio.to_thread(_finalize_streaming_wav, staged)
            await asyncio.to_thread(staged.replace, destination)
        finally:
            await asyncio.to_thread(staged.unlink, missing_ok=True)
    return destination, False


async def test_connection(api_key: str, model: str = DEFAULT_MODEL) -> str:
    """Verify authentication and access to the configured TTS model without generating audio."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0)) as client:
            response = await client.get(
                f"{API_ROOT}/models/{model}",
                headers={"Authorization": f"Bearer {api_key}"},
            )
    except httpx.HTTPError as exc:
        raise OpenAiSpeechError(f"OpenAI connection failed: {exc}") from None
    if response.status_code >= 400:
        raise OpenAiSpeechError(
            f"OpenAI returned {response.status_code}: {_error_message(response)}"
        )
    return model
