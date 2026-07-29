"""Production registry boundaries and release conformance manifests."""

from studio.engines.base import (
    AlignmentEngine,
    AsrEngine,
    AudioEventEngine,
    AudioRestorationEngine,
    CaptioningEngine,
    DetectionEngine,
    DiarizationEngine,
    EmbeddingEngine,
    EngineTask,
    FusedDiarizeTranscribeEngine,
    GenerationEngine,
    ReplacementEngine,
    SemanticEmbeddingEngine,
    SeparationEngine,
    SpeechEngine,
    TrackingEngine,
    TranscriptSafetyEngine,
    TranscriptTranslationEngine,
    VcEngine,
)
from studio.engines.registry import build_default_registry
from studio.services.provider_routing import thresholds_pass


def test_production_registry_contains_no_test_doubles():
    registry = build_default_registry()
    engine_ids = {engine.id for engine in registry.all()}
    assert engine_ids
    assert not any(engine_id.startswith("stub-") for engine_id in engine_ids)
    assert registry.for_task(EngineTask.REPLACEMENT) == []


def test_every_shipped_adapter_has_a_passing_release_gate_and_contract():
    registry = build_default_registry()
    contracts = {
        "separation": SeparationEngine,
        "diarization": DiarizationEngine,
        "asr": AsrEngine,
        "alignment": AlignmentEngine,
        "audio_events": AudioEventEngine,
        "restoration": AudioRestorationEngine,
        "transcript_safety": TranscriptSafetyEngine,
        "translation": TranscriptTranslationEngine,
        "diarize_transcribe": FusedDiarizeTranscribeEngine,
        "embedding": EmbeddingEngine,
        "semantic_embedding": SemanticEmbeddingEngine,
        "detection": DetectionEngine,
        "tracking": TrackingEngine,
        "captioning": CaptioningEngine,
        "generation": GenerationEngine,
        "replacement": ReplacementEngine,
        "vc": VcEngine,
        "tts": SpeechEngine,
    }
    for engine in registry.all():
        assert isinstance(engine, contracts[engine.task.value])
        release = engine.release_evaluation
        if release is None:
            continue
        passed, failures = thresholds_pass(
            release["metrics"],
            release["thresholds"],
        )
        assert passed, f"{engine.id}: {failures}"
    unevaluated = {engine.id for engine in registry.all() if engine.release_evaluation is None}
    assert unevaluated == {
        "insightface-face",
        "insightface-track",
        "minilm-semantic-384",
        "openai-text-embedding-3-small",
    }


def test_interchangeable_capabilities_have_multiple_shipped_adapters():
    registry = build_default_registry()
    by_task: dict[str, set[str]] = {}
    for engine in registry.all():
        by_task.setdefault(engine.task.value, set()).add(engine.id)
    assert len(by_task["asr"]) >= 2
    assert len(by_task["vc"]) >= 2
