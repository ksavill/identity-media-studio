"""Provider-neutral low-confidence transcription review evidence."""

from __future__ import annotations

from typing import Protocol

LOW_CONFIDENCE_THRESHOLD = 0.6


class TranscriptSegment(Protocol):
    id: object
    start_ms: int
    end_ms: int
    text: str | None
    transcription_confidence: float | None


def evaluate_transcription_confidence(
    segments: list[TranscriptSegment],
    *,
    threshold: float = LOW_CONFIDENCE_THRESHOLD,
) -> dict:
    if threshold < 0 or threshold > 1:
        raise ValueError("transcription confidence threshold must be between 0 and 1")
    issues = []
    scored = 0
    unscored = 0
    for segment in sorted(segments, key=lambda row: (row.start_ms, str(row.id))):
        if not (segment.text or "").strip():
            continue
        confidence = segment.transcription_confidence
        if confidence is None:
            unscored += 1
            continue
        scored += 1
        if confidence < threshold:
            issues.append(
                {
                    "code": "low_transcription_confidence",
                    "segment_id": str(segment.id),
                    "start_ms": segment.start_ms,
                    "end_ms": segment.end_ms,
                    "confidence": round(float(confidence), 6),
                    "threshold": threshold,
                    "detail": (
                        f"ASR confidence is {confidence:.0%}; "
                        f"review values below {threshold:.0%}."
                    ),
                }
            )
    return {
        "passed": not issues,
        "threshold": threshold,
        "scored_segment_count": scored,
        "unscored_segment_count": unscored,
        "issue_count": len(issues),
        "issues": issues,
    }
