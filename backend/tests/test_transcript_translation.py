import pytest

from studio.engines.base import EngineTask, TranslationDraft
from studio.engines.registry import build_default_registry
from studio.engines.translation_nllb import _bounded_chunks
from studio.services import transcript_translation


def _segments():
    return [
        {
            "id": "segment-1",
            "start_ms": 100,
            "end_ms": 1100,
            "speaker": "SPEAKER_00",
            "text": "Hello from the source transcript.",
            "words": [
                {"text": "Hello", "start_ms": 100, "end_ms": 300},
                {"text": "source", "start_ms": 500, "end_ms": 700},
                {"text": "transcript", "start_ms": 750, "end_ms": 1050},
            ],
        },
        {
            "id": "segment-2",
            "start_ms": 1200,
            "end_ms": 2200,
            "speaker": "SPEAKER_01",
            "text": "A second aligned segment.",
            "words": [],
        },
    ]


def test_language_parameters_normalize_bcp47_aliases_and_require_direction():
    assert transcript_translation.normalize_params(
        {"source_language": "en-US", "target_language": "es-MX"}
    ) == {"source_language": "en", "target_language": "es"}
    assert transcript_translation.provider_language_code("zh") == "zho_Hans"
    with pytest.raises(ValueError, match="must differ"):
        transcript_translation.normalize_params(
            {"source_language": "en", "target_language": "en-GB"}
        )
    with pytest.raises(ValueError, match="must be one of"):
        transcript_translation.normalize_params(
            {"source_language": "xx", "target_language": "en"}
        )
    with pytest.raises(ValueError, match="unknown translation"):
        transcript_translation.normalize_params(
            {"source_language": "en", "target_language": "es", "tone": "formal"}
        )


def test_provider_contract_requires_exactly_one_nonempty_result_per_source():
    units = transcript_translation.source_units(_segments())
    with pytest.raises(ValueError, match="omitted"):
        transcript_translation.normalize_translations(
            [
                TranslationDraft(
                    segment_id="segment-1",
                    text="Hola.",
                )
            ],
            units=units,
        )
    with pytest.raises(ValueError, match="unknown or duplicate"):
        transcript_translation.normalize_translations(
            [
                TranslationDraft(segment_id="segment-1", text="Hola."),
                TranslationDraft(segment_id="segment-1", text="Duplicado."),
            ],
            units=units,
        )
    with pytest.raises(ValueError, match="invalid translation confidence"):
        transcript_translation.normalize_translations(
            [
                TranslationDraft(segment_id="segment-1", text="Hola.", confidence=2),
                TranslationDraft(segment_id="segment-2", text="Segundo."),
            ],
            units=units,
        )


def test_translation_payload_preserves_source_alignment_without_claiming_word_alignment():
    segments = _segments()
    units = transcript_translation.source_units(segments)
    translations = transcript_translation.normalize_translations(
        [
            TranslationDraft(
                segment_id="segment-2",
                text="Un segundo segmento alineado.",
                confidence=0.8,
            ),
            TranslationDraft(
                segment_id="segment-1",
                text="Hola desde la transcripción de origen.",
                confidence=0.9,
            ),
        ],
        units=units,
    )
    payload = transcript_translation.translation_payload(
        media_file_id="media-1",
        revision_id="revision-1",
        segments=segments,
        units=units,
        translations=translations,
        parameters={"source_language": "en", "target_language": "es"},
        provider={"id": "stub", "version": "1"},
    )

    assert payload["schema"] == "identity-media-studio.transcript-translation.v1"
    assert [row["source_segment_id"] for row in payload["segments"]] == [
        "segment-1",
        "segment-2",
    ]
    first = payload["segments"][0]
    assert (first["start_ms"], first["end_ms"]) == (100, 1100)
    assert first["source_alignment"] == {
        "revision_id": "revision-1",
        "segment_id": "segment-1",
        "start_ms": 100,
        "end_ms": 1100,
        "word_timing_count": 3,
        "first_word_start_ms": 100,
        "last_word_end_ms": 1050,
        "translated_word_timing_claim": False,
    }
    assert "Hello from the source transcript." not in str(payload)


def test_nllb_chunking_is_bounded_and_preserves_normalized_text():
    text = ("A sentence with several words. " * 120).strip()
    chunks = _bounded_chunks(text, maximum=120)
    assert len(chunks) > 1
    assert all(0 < len(chunk) <= 120 for chunk in chunks)
    assert " ".join(chunks) == " ".join(text.split())


def test_nllb_translation_provider_is_registered():
    providers = build_default_registry().for_task(EngineTask.TRANSLATION)
    assert [provider.id for provider in providers] == ["nllb-200-distilled-600m"]
