"""Engine contracts (ADR-4).

Engines are synchronous (ML libraries are); handlers run them via asyncio.to_thread.
The gpu lane's concurrency of 1 serializes GPU work, so engines don't need locking.

Secrets are resolved by the caller (DB settings override env) and passed in — engines
never read config themselves.
"""

import importlib.util
from abc import ABC
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import numpy as np


class EngineTask(StrEnum):
    SEPARATION = "separation"
    DIARIZATION = "diarization"
    ASR = "asr"
    DIARIZE_TRANSCRIBE = "diarize_transcribe"
    EMBEDDING = "embedding"
    VC = "vc"
    TTS = "tts"


@dataclass
class SegmentDraft:
    start_ms: int
    end_ms: int
    speaker_label: str
    confidence: float | None = None
    text: str | None = None


@dataclass
class EngineStatus:
    available: bool
    reason: str = ""
    guidance: list[str] = field(default_factory=list)


@dataclass
class VoiceProfileData:
    """What a VC engine needs to know about the target voice."""

    id: str
    name: str
    reference_wav: Path | None
    artifacts: dict


Secrets = dict[str, str | None]


def module_missing(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is None
    except (ImportError, ValueError):
        return True


class BaseEngine(ABC):
    id: str
    task: EngineTask
    display_name: str
    local: bool = True
    version: str = "1"
    description: str = ""
    setup: list[str] = []  # human guidance shown in Settings → Engines

    def status(self, secrets: Secrets) -> EngineStatus:
        return EngineStatus(available=True)

    def unload(self) -> None:  # release VRAM; default no-op
        return


class SeparationEngine(BaseEngine):
    task = EngineTask.SEPARATION

    def separate(self, wav: Path, out_dir: Path, params: dict, secrets: Secrets) -> dict[str, Path]:
        """Returns {"vocals": path, "instrumental": path}."""
        raise NotImplementedError


class DiarizationEngine(BaseEngine):
    task = EngineTask.DIARIZATION

    def diarize(self, wav: Path, params: dict, secrets: Secrets) -> list[SegmentDraft]:
        raise NotImplementedError


class AsrEngine(BaseEngine):
    task = EngineTask.ASR

    def transcribe(
        self, wav: Path, segments: list[SegmentDraft], params: dict, secrets: Secrets
    ) -> list[SegmentDraft]:
        """Fill `text` on the given segments; with no segments, produce its own."""
        raise NotImplementedError


class FusedDiarizeTranscribeEngine(BaseEngine):
    task = EngineTask.DIARIZE_TRANSCRIBE

    def diarize_transcribe(self, wav: Path, params: dict, secrets: Secrets) -> list[SegmentDraft]:
        raise NotImplementedError


class EmbeddingEngine(BaseEngine):
    task = EngineTask.EMBEDDING

    def embed_spans(
        self, wav: Path, spans_ms: list[tuple[int, int]], params: dict, secrets: Secrets
    ) -> np.ndarray | None:
        """Mean-pooled, L2-normalized speaker embedding over the spans (or None)."""
        raise NotImplementedError


class VcEngine(BaseEngine):
    task = EngineTask.VC

    def convert(
        self, src_wav: Path, out_wav: Path, profile: VoiceProfileData, params: dict, secrets: Secrets
    ) -> None:
        """Convert src speech to the profile's voice. Output MUST be at src's sample
        rate and duration-preserving (the splicer fits length as a safety net)."""
        raise NotImplementedError

    def convert_batch(
        self,
        pairs: list[tuple[Path, Path]],
        profile: VoiceProfileData,
        params: dict,
        secrets: Secrets,
    ) -> None:
        """Convert a render's spans as one engine operation.

        Stateful engines should override this to load their model once. The default
        keeps other engines source compatible with the render batch contract.
        """
        for src_wav, out_wav in pairs:
            self.convert(src_wav, out_wav, profile, params, secrets)


class SpeechEngine(BaseEngine):
    task = EngineTask.TTS

    def generate(
        self, text: str, out_wav: Path, params: dict, secrets: Secrets
    ) -> None:
        """Generate lossless speech audio for the supplied text."""
        raise NotImplementedError
