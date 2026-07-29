"""Validated transcript translation with immutable segment-source alignment."""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from typing import Any

from studio.engines.base import TranslationDraft
from studio.services.transcript_safety import transcript_fingerprint

SCHEMA = "identity-media-studio.transcript-translation.v1"
LANGUAGES: dict[str, tuple[str, str]] = {
    "ar": ("Arabic", "arb_Arab"),
    "de": ("German", "deu_Latn"),
    "en": ("English", "eng_Latn"),
    "es": ("Spanish", "spa_Latn"),
    "fr": ("French", "fra_Latn"),
    "hi": ("Hindi", "hin_Deva"),
    "it": ("Italian", "ita_Latn"),
    "ja": ("Japanese", "jpn_Jpan"),
    "ko": ("Korean", "kor_Hang"),
    "nl": ("Dutch", "nld_Latn"),
    "pl": ("Polish", "pol_Latn"),
    "pt": ("Portuguese", "por_Latn"),
    "ru": ("Russian", "rus_Cyrl"),
    "uk": ("Ukrainian", "ukr_Cyrl"),
    "zh": ("Chinese", "zho_Hans"),
}
_ALIASES = {
    "ar-sa": "ar",
    "de-de": "de",
    "en-gb": "en",
    "en-us": "en",
    "es-es": "es",
    "es-mx": "es",
    "fr-fr": "fr",
    "hi-in": "hi",
    "it-it": "it",
    "ja-jp": "ja",
    "ko-kr": "ko",
    "nl-nl": "nl",
    "pl-pl": "pl",
    "pt-br": "pt",
    "pt-pt": "pt",
    "ru-ru": "ru",
    "uk-ua": "uk",
    "zh-cn": "zh",
    "zh-hans": "zh",
}


def normalize_language(value: Any, *, field: str) -> str:
    language = str(value or "").strip().lower().replace("_", "-")
    language = _ALIASES.get(language, language)
    if language not in LANGUAGES:
        raise ValueError(
            f"{field} must be one of: {', '.join(sorted(LANGUAGES))}"
        )
    return language


def normalize_params(params: dict | None) -> dict[str, str]:
    values = dict(params or {})
    unknown = sorted(set(values) - {"source_language", "target_language"})
    if unknown:
        raise ValueError(f"unknown translation parameter(s): {', '.join(unknown)}")
    source = normalize_language(
        values.get("source_language"),
        field="source_language",
    )
    target = normalize_language(
        values.get("target_language"),
        field="target_language",
    )
    if source == target:
        raise ValueError("source_language and target_language must differ")
    return {
        "source_language": source,
        "target_language": target,
    }


def provider_language_code(language: str) -> str:
    try:
        return LANGUAGES[language][1]
    except KeyError:
        raise ValueError(f"unsupported normalized language {language!r}") from None


def source_units(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    units = [
        {
            "segment_id": str(segment["id"]),
            "segment_index": index,
            "start_ms": int(segment["start_ms"]),
            "end_ms": int(segment["end_ms"]),
            "text": str(segment.get("text") or "").strip(),
        }
        for index, segment in enumerate(segments)
        if str(segment.get("text") or "").strip()
    ]
    if not units:
        raise ValueError("the current transcript has no translatable text")
    if len(units) > 20_000:
        raise ValueError("the transcript exceeds the 20,000-segment translation limit")
    if sum(len(unit["text"]) for unit in units) > 5_000_000:
        raise ValueError("the transcript exceeds the 5,000,000-character translation limit")
    return units


def normalize_translations(
    translations: list[TranslationDraft],
    *,
    units: list[dict[str, Any]],
) -> list[TranslationDraft]:
    expected = {unit["segment_id"] for unit in units}
    seen: set[str] = set()
    normalized: list[TranslationDraft] = []
    for translation in translations:
        segment_id = str(translation.segment_id)
        text = str(translation.text or "").strip()
        confidence = translation.confidence
        if segment_id not in expected or segment_id in seen:
            raise ValueError("provider returned an unknown or duplicate source segment")
        if not text or len(text) > 100_000:
            raise ValueError("provider returned an empty or oversized translation")
        if (
            confidence is not None
            and (
                isinstance(confidence, bool)
                or not math.isfinite(float(confidence))
                or not 0 <= float(confidence) <= 1
            )
        ):
            raise ValueError("provider returned invalid translation confidence")
        if not isinstance(translation.attributes, dict):
            raise ValueError("provider returned invalid translation attributes")
        seen.add(segment_id)
        normalized.append(
            TranslationDraft(
                segment_id=segment_id,
                text=text,
                confidence=float(confidence) if confidence is not None else None,
                attributes=dict(translation.attributes),
            )
        )
    missing = expected - seen
    if missing:
        raise ValueError(
            f"provider omitted {len(missing)} source segment translation(s)"
        )
    order = {unit["segment_id"]: unit["segment_index"] for unit in units}
    return sorted(normalized, key=lambda row: order[row.segment_id])


def translation_payload(
    *,
    media_file_id: str,
    revision_id: str,
    segments: list[dict[str, Any]],
    units: list[dict[str, Any]],
    translations: list[TranslationDraft],
    parameters: dict[str, str],
    provider: dict[str, str],
) -> dict[str, Any]:
    by_segment = {translation.segment_id: translation for translation in translations}
    source_by_id = {str(segment["id"]): segment for segment in segments}
    rows = []
    for unit in units:
        translation = by_segment[unit["segment_id"]]
        source = source_by_id[unit["segment_id"]]
        words = list(source.get("words") or [])
        word_starts = [
            int(word["start_ms"])
            for word in words
            if isinstance(word, dict) and isinstance(word.get("start_ms"), int)
        ]
        word_ends = [
            int(word["end_ms"])
            for word in words
            if isinstance(word, dict) and isinstance(word.get("end_ms"), int)
        ]
        material = (
            f"{revision_id}:{unit['segment_id']}:{parameters['target_language']}:"
            f"{translation.text}"
        )
        rows.append(
            {
                "id": "trn_" + hashlib.sha256(material.encode()).hexdigest()[:24],
                "source_segment_id": unit["segment_id"],
                "source_segment_index": unit["segment_index"],
                "start_ms": unit["start_ms"],
                "end_ms": unit["end_ms"],
                "translated_text": translation.text,
                "confidence": translation.confidence,
                "source_alignment": {
                    "revision_id": revision_id,
                    "segment_id": unit["segment_id"],
                    "start_ms": unit["start_ms"],
                    "end_ms": unit["end_ms"],
                    "word_timing_count": len(words),
                    "first_word_start_ms": min(word_starts) if word_starts else None,
                    "last_word_end_ms": max(word_ends) if word_ends else None,
                    "translated_word_timing_claim": False,
                },
                "attributes": translation.attributes,
            }
        )
    confidence_counts = Counter(
        "scored" if row["confidence"] is not None else "unscored" for row in rows
    )
    return {
        "schema": SCHEMA,
        "media_file_id": media_file_id,
        "source_revision_id": revision_id,
        "source_transcript_fingerprint": transcript_fingerprint(segments),
        "source_language": parameters["source_language"],
        "target_language": parameters["target_language"],
        "provider": provider,
        "summary": {
            "translated_segment_count": len(rows),
            "confidence_evidence": dict(sorted(confidence_counts.items())),
        },
        "segments": rows,
    }
