"""Optional OpenAI providers (never required — local engines are the default).

- OpenAiTranscribe: /v1/audio/transcriptions per diarized segment slice (the 4o
  transcribe models don't return word timestamps, so we slice per segment).
- OpenAiDiarizeTranscribe: the fused diarize+transcribe model — one call yields
  speaker-labeled segments AND text. Model id configurable; verify availability
  on your account.
"""

import io
import math
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf

from studio.engines.base import (
    RELEASE_CONFORMANCE,
    AsrEngine,
    EngineStatus,
    FusedDiarizeTranscribeEngine,
    Secrets,
    SegmentDraft,
)

API_URL = "https://api.openai.com/v1/audio/transcriptions"
# Speaker-aligned transcription issues one request per diarized segment. The hard
# cap is a runaway guard, not a cost policy: long recordings are legitimate, so it
# sits far above normal use. Callers warn the operator past WARN_SEGMENT_REQUESTS
# instead of refusing the work.
MAX_SEGMENT_REQUESTS = 9999
WARN_SEGMENT_REQUESTS = 500


def _transcription_confidence(result: dict) -> float | None:
    direct = result.get("confidence")
    if direct is not None:
        try:
            return min(1.0, max(0.0, float(direct)))
        except (TypeError, ValueError):
            pass
    values = []
    for item in result.get("logprobs") or []:
        raw = item.get("logprob") if isinstance(item, dict) else item
        try:
            values.append(float(raw))
        except (TypeError, ValueError):
            continue
    if not values:
        return None
    return min(1.0, max(0.0, math.exp(sum(values) / len(values))))


def _require_key(secrets: Secrets) -> str:
    key = secrets.get("openai_api_key")
    if not key:
        raise RuntimeError("OpenAI API key not configured (Settings → Providers)")
    return key


def _post_transcription(
    key: str, audio_bytes: bytes, filename: str, model: str, extra: dict | None = None
) -> dict:
    data = {"model": model, **(extra or {})}
    with httpx.Client(timeout=300) as client:
        resp = client.post(
            API_URL,
            headers={"Authorization": f"Bearer {key}"},
            data=data,
            files={"file": (filename, audio_bytes, "audio/wav")},
        )
    if resp.status_code != 200:
        raise RuntimeError(f"OpenAI transcription failed ({resp.status_code}): {resp.text[:500]}")
    return resp.json()


def _slice_wav_bytes(data: np.ndarray, sr: int, start_ms: int, end_ms: int) -> bytes:
    a, b = int(start_ms / 1000 * sr), int(end_ms / 1000 * sr)
    buf = io.BytesIO()
    sf.write(buf, data[a:b], sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class OpenAiTranscribe(AsrEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "openai-transcribe"
    display_name = "OpenAI transcription (API)"
    local = False
    description = "gpt-4o-(mini-)transcribe; transcribes each diarized segment slice."
    setup = ["Add your OpenAI API key in Settings → Providers"]

    def status(self, secrets: Secrets) -> EngineStatus:
        if not secrets.get("openai_api_key"):
            return EngineStatus(False, "OpenAI API key not configured", self.setup)
        return EngineStatus(True)

    def transcribe(
        self, wav: Path, segments: list[SegmentDraft], params: dict, secrets: Secrets
    ) -> list[SegmentDraft]:
        key = _require_key(secrets)
        model = str(params.get("model", "gpt-4o-mini-transcribe"))
        if not segments:
            result = _post_transcription(key, wav.read_bytes(), wav.name, model)
            text = (result.get("text") or "").strip()
            data, sr = sf.read(str(wav), dtype="float32", always_2d=True)
            total_ms = int(data.shape[0] / sr * 1000)
            return [
                SegmentDraft(
                    0,
                    max(total_ms, 1),
                    "SPEAKER_00",
                    text=text or None,
                    transcription_confidence=_transcription_confidence(result),
                )
            ]
        if len(segments) > MAX_SEGMENT_REQUESTS:
            raise RuntimeError(
                f"{len(segments)} segments would need {len(segments)} API calls "
                f"(cap {MAX_SEGMENT_REQUESTS}); use the local engine or the fused "
                "diarize+transcribe provider for recordings this long"
            )
        data, sr = sf.read(str(wav), dtype="float32", always_2d=True)
        for seg in segments:
            audio = _slice_wav_bytes(data, sr, seg.start_ms, seg.end_ms)
            result = _post_transcription(key, audio, "segment.wav", model)
            seg.text = (result.get("text") or "").strip() or None
            seg.transcription_confidence = _transcription_confidence(result)
        return segments


class OpenAiDiarizeTranscribe(FusedDiarizeTranscribeEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "openai-diarize-transcribe"
    display_name = "OpenAI diarize+transcribe (API)"
    local = False
    description = "Fused model: speaker-labeled segments and transcript from one call."
    setup = [
        "Add your OpenAI API key in Settings → Providers",
        "Confirm the fused model id on your account (default: gpt-4o-transcribe-diarize)",
    ]

    def status(self, secrets: Secrets) -> EngineStatus:
        if not secrets.get("openai_api_key"):
            return EngineStatus(False, "OpenAI API key not configured", self.setup)
        return EngineStatus(True)

    def diarize_transcribe(self, wav: Path, params: dict, secrets: Secrets) -> list[SegmentDraft]:
        key = _require_key(secrets)
        model = str(params.get("model", "gpt-4o-transcribe-diarize"))
        extra = {"response_format": str(params.get("response_format", "diarized_json"))}
        result = _post_transcription(key, wav.read_bytes(), wav.name, model, extra)
        raw_segments = result.get("segments")
        if not isinstance(raw_segments, list):
            raise RuntimeError(
                "unexpected response shape from fused model (no 'segments' list); "
                f"keys: {sorted(result.keys())}"
            )
        segments = []
        for item in raw_segments:
            try:
                start_ms = int(float(item["start"]) * 1000)
                end_ms = int(float(item["end"]) * 1000)
            except (KeyError, TypeError, ValueError) as exc:
                raise RuntimeError(f"unparseable segment from fused model: {item!r}") from exc
            if end_ms <= start_ms:
                continue
            speaker = str(item.get("speaker") or item.get("speaker_id") or "SPEAKER_00")
            text = (item.get("text") or "").strip() or None
            segments.append(
                SegmentDraft(
                    start_ms,
                    end_ms,
                    speaker,
                    text=text,
                    transcription_confidence=_transcription_confidence(item),
                )
            )
        segments.sort(key=lambda s: s.start_ms)
        return segments
