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
    ALIGNMENT = "alignment"
    RESTORATION = "restoration"
    AUDIO_EVENTS = "audio_events"
    TRANSCRIPT_SAFETY = "transcript_safety"
    TRANSLATION = "translation"
    DIARIZE_TRANSCRIBE = "diarize_transcribe"
    EMBEDDING = "embedding"
    SEMANTIC_EMBEDDING = "semantic_embedding"
    DETECTION = "detection"
    TRACKING = "tracking"
    PERSON_SEGMENTATION = "person_segmentation"
    CAPTIONING = "captioning"
    GENERATION = "generation"
    REPLACEMENT = "replacement"
    VC = "vc"
    TTS = "tts"


@dataclass
class WordTimingDraft:
    text: str
    start_ms: int
    end_ms: int
    confidence: float | None = None
    alignment: str = "model_timestamp"
    engine_id: str | None = None


@dataclass
class SegmentDraft:
    start_ms: int
    end_ms: int
    speaker_label: str
    confidence: float | None = None
    text: str | None = None
    transcription_confidence: float | None = None
    words: list[WordTimingDraft] = field(default_factory=list)
    overlap_status: str = "none"
    overlap_confidence: float | None = None
    channel_index: int | None = None
    channel_label: str | None = None


@dataclass
class DetectionDraft:
    start_ms: int | None
    end_ms: int | None
    region: dict
    label: str
    confidence: float | None = None
    attributes: dict = field(default_factory=dict)


@dataclass
class AudioEventDraft:
    start_ms: int
    end_ms: int
    category: str
    label: str
    confidence: float | None = None
    attributes: dict = field(default_factory=dict)


@dataclass(frozen=True)
class TranscriptSafetyFinding:
    id: str
    segment_id: str
    segment_index: int
    start_char: int
    end_char: int
    start_ms: int
    end_ms: int
    kind: str
    category: str
    severity: str
    confidence: float
    preview: str
    timing_source: str


@dataclass(frozen=True)
class TranslationDraft:
    segment_id: str
    text: str
    confidence: float | None = None
    attributes: dict = field(default_factory=dict)


@dataclass
class TrackDraft:
    start_ms: int
    end_ms: int
    observations: list[DetectionDraft]
    confidence: float | None = None
    attributes: dict = field(default_factory=dict)


@dataclass
class MaskKeyframeDraft:
    """One bounded person mask at a source-media time range.

    ``mask`` uses a provider-neutral representation. Initial adapters must emit either
    normalized polygons or COCO-compatible RLE and declare the encoding explicitly.
    """

    start_ms: int
    end_ms: int
    bounds: dict
    encoding: str
    mask: dict
    confidence: float | None = None
    attributes: dict = field(default_factory=dict)


@dataclass
class PersonMaskTrackDraft:
    start_ms: int
    end_ms: int
    keyframes: list[MaskKeyframeDraft]
    confidence: float | None = None
    attributes: dict = field(default_factory=dict)


@dataclass
class EngineStatus:
    available: bool
    reason: str = ""
    guidance: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class EngineCacheStatus:
    """Process-local runtime cache telemetry exposed without loading a model."""

    loaded: bool
    entries: int
    capacity: int | None = 1
    policy: str = "lazy"
    identity: str | None = None


@dataclass
class VoiceProfileData:
    """What a VC engine needs to know about the target voice."""

    id: str
    name: str
    reference_wav: Path | None
    artifacts: dict


Secrets = dict[str, str | None]
RELEASE_CONFORMANCE = {
    "dataset_key": "studio-engine-contract",
    "dataset_version": "1",
    "metrics": {"adapter_conformance": 1.0},
    "thresholds": {"adapter_conformance": {"min": 1.0}},
}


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
    release_evaluation: dict | None = None
    cache_loaded_attribute: str | None = None
    cache_identity_attribute: str | None = None
    supports_prewarm: bool = False
    setup: list[str] = []  # human guidance shown in Settings → Engines

    def status(self, secrets: Secrets) -> EngineStatus:
        return EngineStatus(available=True)

    def cache_status(self) -> EngineCacheStatus | None:
        """Return process-local cache state without triggering a model load."""
        if self.cache_loaded_attribute is None:
            return None
        loaded = getattr(self, self.cache_loaded_attribute, None) is not None
        identity = (
            getattr(self, self.cache_identity_attribute, None)
            if self.cache_identity_attribute is not None
            else None
        )
        return EngineCacheStatus(
            loaded=loaded,
            entries=int(loaded),
            identity=str(identity) if identity is not None else None,
        )

    def prewarm(self, secrets: Secrets, params: dict) -> EngineCacheStatus:
        """Load an evaluated runtime cache without processing user media."""
        del secrets, params
        raise NotImplementedError(f"{self.id} does not support operator prewarming")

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


class AlignmentEngine(BaseEngine):
    task = EngineTask.ALIGNMENT

    def align(
        self,
        wav: Path,
        segments: list[SegmentDraft],
        params: dict,
        secrets: Secrets,
    ) -> list[SegmentDraft]:
        """Acoustically align known segment text and replace each segment's words."""
        raise NotImplementedError


class AudioRestorationEngine(BaseEngine):
    task = EngineTask.RESTORATION

    def restore(
        self,
        source_wav: Path,
        output_wav: Path,
        params: dict,
        secrets: Secrets,
    ) -> dict:
        """Restore audio without changing its sample rate, channels, or frame count."""
        raise NotImplementedError


class AudioEventEngine(BaseEngine):
    task = EngineTask.AUDIO_EVENTS

    def detect_events(
        self,
        source_wav: Path,
        params: dict,
        secrets: Secrets,
    ) -> list[AudioEventDraft]:
        raise NotImplementedError


class TranscriptSafetyEngine(BaseEngine):
    task = EngineTask.TRANSCRIPT_SAFETY

    def analyze(
        self,
        segments: list[dict],
        params: dict,
        secrets: Secrets,
    ) -> list[TranscriptSafetyFinding]:
        raise NotImplementedError


class TranscriptTranslationEngine(BaseEngine):
    task = EngineTask.TRANSLATION

    def translate(
        self,
        units: list[dict],
        params: dict,
        secrets: Secrets,
    ) -> list[TranslationDraft]:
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


class SemanticEmbeddingEngine(BaseEngine):
    """One evaluated text-retrieval embedding space.

    Implementations must return one finite, L2-normalized 384-dimensional row for
    every input in the same order. Provider/model changes require a new engine
    version and evaluation; callers never mix spaces.
    """

    task = EngineTask.SEMANTIC_EMBEDDING
    dimension = 384
    maximum_batch_size = 128

    def embed_texts(
        self,
        texts: list[str],
        params: dict,
        secrets: Secrets,
    ) -> np.ndarray:
        raise NotImplementedError


class VcEngine(BaseEngine):
    task = EngineTask.VC

    def convert(
        self,
        src_wav: Path,
        out_wav: Path,
        profile: VoiceProfileData,
        params: dict,
        secrets: Secrets,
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
    supported_pronunciation_alphabets: frozenset[str] = frozenset()
    speech_control_capabilities: dict = {}

    def generate(self, text: str, out_wav: Path, params: dict, secrets: Secrets) -> None:
        """Generate speech from resolved provider params and pronunciation hints."""
        raise NotImplementedError


class DetectionEngine(BaseEngine):
    task = EngineTask.DETECTION

    def detect(
        self,
        media: Path,
        params: dict,
        secrets: Secrets,
    ) -> list[DetectionDraft]:
        raise NotImplementedError


class TrackingEngine(BaseEngine):
    task = EngineTask.TRACKING

    def track(
        self,
        video: Path,
        params: dict,
        secrets: Secrets,
    ) -> list[TrackDraft]:
        raise NotImplementedError


class PersonSegmentationEngine(BaseEngine):
    task = EngineTask.PERSON_SEGMENTATION
    supported_mask_encodings = frozenset({"normalized_polygon", "coco_rle"})

    def segment_people(
        self,
        video: Path,
        params: dict,
        secrets: Secrets,
    ) -> list[PersonMaskTrackDraft]:
        raise NotImplementedError


class CaptioningEngine(BaseEngine):
    task = EngineTask.CAPTIONING

    def caption(self, media: Path, params: dict, secrets: Secrets) -> dict:
        raise NotImplementedError


class GenerationEngine(BaseEngine):
    task = EngineTask.GENERATION

    def generate_media(
        self,
        prompt: str,
        output: Path,
        params: dict,
        secrets: Secrets,
    ) -> dict:
        raise NotImplementedError


class ReplacementEngine(BaseEngine):
    task = EngineTask.REPLACEMENT
    supported_media_kinds = frozenset({"image"})

    def replace(
        self,
        source: Path,
        target_reference: Path,
        output: Path,
        params: dict,
        secrets: Secrets,
    ) -> dict:
        raise NotImplementedError

    def replace_video(
        self,
        source: Path,
        target_reference: Path,
        output: Path,
        params: dict,
        secrets: Secrets,
    ) -> dict:
        """Generate a full-frame candidate; Studio applies only selected track masks."""
        raise NotImplementedError
