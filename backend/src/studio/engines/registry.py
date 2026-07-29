"""Engine registry: every capability enumerable with an honest readiness status."""

from studio.engines.base import BaseEngine, EngineTask


class EngineRegistry:
    def __init__(self) -> None:
        self._engines: dict[str, BaseEngine] = {}

    def register(self, engine: BaseEngine) -> None:
        if engine.id in self._engines:
            raise ValueError(f"duplicate engine id {engine.id!r}")
        self._engines[engine.id] = engine

    def get(self, engine_id: str) -> BaseEngine:
        try:
            return self._engines[engine_id]
        except KeyError:
            raise KeyError(f"unknown engine {engine_id!r}") from None

    def for_task(self, task: EngineTask) -> list[BaseEngine]:
        return [e for e in self._engines.values() if e.task == task]

    def all(self) -> list[BaseEngine]:
        return list(self._engines.values())


def build_default_registry() -> EngineRegistry:
    from studio.engines.alignment_mms import MmsForcedAlignment
    from studio.engines.asr_faster_whisper import FasterWhisperAsr
    from studio.engines.audio_events_ast import AstAudioEvents
    from studio.engines.diarization_pyannote import PyannoteDiarization
    from studio.engines.embedding_wespeaker import WeSpeakerEmbedding
    from studio.engines.face_insight import InsightFaceDetection, InsightFaceTracking
    from studio.engines.face_opencv import OpenCvFaceDetection, OpenCvFaceTracking
    from studio.engines.openai_audio import OpenAiDiarizeTranscribe, OpenAiTranscribe
    from studio.engines.openai_tts import OpenAiTts
    from studio.engines.restoration_scipy import ScipyAudioRestoration
    from studio.engines.semantic_openai import OpenAiSemanticEmbedding
    from studio.engines.semantic_transformers import MiniLmSemanticEmbedding
    from studio.engines.separation_audio_separator import RoformerSeparation
    from studio.engines.transcript_safety_local import LocalTranscriptSafety
    from studio.engines.translation_nllb import NllbTranscriptTranslation
    from studio.engines.vc_rvc import LegacyRvcVc, RvcVc

    registry = EngineRegistry()
    # Real local-first engines
    registry.register(RoformerSeparation())
    registry.register(PyannoteDiarization())
    registry.register(FasterWhisperAsr())
    registry.register(AstAudioEvents())
    registry.register(LocalTranscriptSafety())
    registry.register(NllbTranscriptTranslation())
    registry.register(MmsForcedAlignment())
    registry.register(ScipyAudioRestoration())
    registry.register(WeSpeakerEmbedding())
    registry.register(MiniLmSemanticEmbedding())
    registry.register(OpenCvFaceDetection())
    registry.register(OpenCvFaceTracking())
    registry.register(InsightFaceDetection())
    registry.register(InsightFaceTracking())
    registry.register(RvcVc())
    registry.register(LegacyRvcVc())
    # Optional commercial providers
    registry.register(OpenAiTranscribe())
    registry.register(OpenAiDiarizeTranscribe())
    registry.register(OpenAiTts())
    registry.register(OpenAiSemanticEmbedding())
    return registry
