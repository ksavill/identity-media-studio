"""Validation and serialization for immutable word timing evidence."""

import math
from collections.abc import Iterable, Sequence

from studio.engines.base import WordTimingDraft

ALLOWED_ALIGNMENT_METHODS = frozenset({"model_timestamp", "forced_alignment"})
MAX_WORDS_PER_SEGMENT = 5_000
MAX_WORD_TEXT = 200


def validated_word_timings(
    words: Iterable[WordTimingDraft],
    *,
    segment_start_ms: int,
    segment_end_ms: int,
) -> list[dict]:
    rows = list(words)
    if len(rows) > MAX_WORDS_PER_SEGMENT:
        raise ValueError(f"segment exceeds the {MAX_WORDS_PER_SEGMENT}-word limit")
    output = []
    previous_start = segment_start_ms
    for word in rows:
        text = word.text.strip()
        if not text or len(text) > MAX_WORD_TEXT:
            raise ValueError("word text must contain 1-200 characters")
        if any(ord(char) < 32 for char in text):
            raise ValueError("word text contains unsupported control characters")
        if (
            isinstance(word.start_ms, bool)
            or isinstance(word.end_ms, bool)
            or not isinstance(word.start_ms, int)
            or not isinstance(word.end_ms, int)
            or word.start_ms < segment_start_ms
            or word.end_ms > segment_end_ms
            or word.end_ms <= word.start_ms
        ):
            raise ValueError("word timing must be positive and contained by its segment")
        if word.start_ms < previous_start:
            raise ValueError("word timings must be ordered by start time")
        if word.alignment not in ALLOWED_ALIGNMENT_METHODS:
            raise ValueError("word alignment method is unsupported")
        confidence = word.confidence
        if confidence is not None and (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not math.isfinite(confidence)
            or not 0 <= confidence <= 1
        ):
            raise ValueError("word confidence must be between zero and one")
        engine_id = (word.engine_id or "").strip() or None
        if engine_id is not None and len(engine_id) > 100:
            raise ValueError("word alignment engine id is too long")
        output.append(
            {
                "text": text,
                "start_ms": word.start_ms,
                "end_ms": word.end_ms,
                "confidence": float(confidence) if confidence is not None else None,
                "alignment": word.alignment,
                "engine_id": engine_id,
            }
        )
        previous_start = word.start_ms
    return output


def word_drafts_from_json(value: object) -> list[WordTimingDraft]:
    if not isinstance(value, list):
        return []
    words = []
    for item in value:
        if not isinstance(item, dict):
            return []
        try:
            words.append(
                WordTimingDraft(
                    text=str(item["text"]),
                    start_ms=int(item["start_ms"]),
                    end_ms=int(item["end_ms"]),
                    confidence=(
                        float(item["confidence"])
                        if item.get("confidence") is not None
                        else None
                    ),
                    alignment=str(item["alignment"]),
                    engine_id=(
                        str(item["engine_id"])
                        if item.get("engine_id") is not None
                        else None
                    ),
                )
            )
        except (KeyError, TypeError, ValueError):
            return []
    return words


def word_timings_from_token_spans(
    *,
    original_words: Sequence[str],
    token_labels: Sequence[str],
    token_spans: Sequence[object],
    emission_frames: int,
    segment_start_ms: int,
    segment_end_ms: int,
    engine_id: str,
    separator: str = "|",
) -> list[WordTimingDraft]:
    """Collapse aligned character/token spans into word ranges."""
    if len(token_labels) != len(token_spans) or emission_frames <= 0:
        raise ValueError("forced-alignment token evidence is inconsistent")
    duration_ms = segment_end_ms - segment_start_ms
    groups: list[list[object]] = [[]]
    for label, span in zip(token_labels, token_spans, strict=True):
        if label == separator:
            if groups[-1]:
                groups.append([])
            continue
        groups[-1].append(span)
    groups = [group for group in groups if group]
    if len(groups) != len(original_words):
        raise ValueError("forced alignment did not return one span group per word")

    output = []
    for text, spans in zip(original_words, groups, strict=True):
        starts = [int(span.start) for span in spans]
        ends = [int(span.end) for span in spans]
        scores = [
            float(span.score)
            for span in spans
            if getattr(span, "score", None) is not None
        ]
        start_ms = segment_start_ms + round(min(starts) * duration_ms / emission_frames)
        end_ms = segment_start_ms + round(max(ends) * duration_ms / emission_frames)
        start_ms = max(segment_start_ms, min(start_ms, segment_end_ms - 1))
        end_ms = max(start_ms + 1, min(end_ms, segment_end_ms))
        output.append(
            WordTimingDraft(
                text=text,
                start_ms=start_ms,
                end_ms=end_ms,
                confidence=(
                    max(0.0, min(1.0, sum(scores) / len(scores)))
                    if scores
                    else None
                ),
                alignment="forced_alignment",
                engine_id=engine_id,
            )
        )
    return output


def word_timings_from_aligned_word_spans(
    *,
    original_words: Sequence[str],
    word_spans: Sequence[Sequence[object]],
    emission_frames: int,
    segment_start_ms: int,
    segment_end_ms: int,
    engine_id: str,
) -> list[WordTimingDraft]:
    """Convert the grouped word spans returned by Wav2Vec2FABundle.Aligner."""
    if len(original_words) != len(word_spans) or emission_frames <= 0:
        raise ValueError("forced alignment did not return one span group per word")
    duration_ms = segment_end_ms - segment_start_ms
    output = []
    for text, spans in zip(original_words, word_spans, strict=True):
        if not spans:
            raise ValueError("forced alignment returned an empty word span")
        starts = [int(span.start) for span in spans]
        ends = [int(span.end) for span in spans]
        weighted_scores = [
            (float(span.score), max(1, int(span.end) - int(span.start)))
            for span in spans
            if getattr(span, "score", None) is not None
        ]
        start_ms = segment_start_ms + round(min(starts) * duration_ms / emission_frames)
        end_ms = segment_start_ms + round(max(ends) * duration_ms / emission_frames)
        start_ms = max(segment_start_ms, min(start_ms, segment_end_ms - 1))
        end_ms = max(start_ms + 1, min(end_ms, segment_end_ms))
        confidence = (
            sum(score * weight for score, weight in weighted_scores)
            / sum(weight for _score, weight in weighted_scores)
            if weighted_scores
            else None
        )
        output.append(
            WordTimingDraft(
                text=text,
                start_ms=start_ms,
                end_ms=end_ms,
                confidence=(
                    max(0.0, min(1.0, confidence))
                    if confidence is not None
                    else None
                ),
                alignment="forced_alignment",
                engine_id=engine_id,
            )
        )
    return output
