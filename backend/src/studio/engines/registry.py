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
    from studio.engines.asr_faster_whisper import FasterWhisperAsr
    from studio.engines.diarization_pyannote import PyannoteDiarization
    from studio.engines.embedding_wespeaker import WeSpeakerEmbedding
    from studio.engines.openai_audio import OpenAiDiarizeTranscribe, OpenAiTranscribe
    from studio.engines.openai_tts import OpenAiTts
    from studio.engines.separation_audio_separator import RoformerSeparation
    from studio.engines.vc_rvc import LegacyRvcVc, RvcVc

    registry = EngineRegistry()
    # Real local-first engines
    registry.register(RoformerSeparation())
    registry.register(PyannoteDiarization())
    registry.register(FasterWhisperAsr())
    registry.register(WeSpeakerEmbedding())
    registry.register(RvcVc())
    registry.register(LegacyRvcVc())
    # Optional commercial providers
    registry.register(OpenAiTranscribe())
    registry.register(OpenAiDiarizeTranscribe())
    registry.register(OpenAiTts())
    return registry
