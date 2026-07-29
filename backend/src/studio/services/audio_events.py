"""Validation and deterministic consolidation for time-bounded audio events."""

from __future__ import annotations

from dataclasses import replace

from studio.engines.base import AudioEventDraft

CATEGORIES = frozenset(
    {
        "silence",
        "speech",
        "music",
        "applause",
        "laughter",
        "noise",
        "animal",
        "vehicle",
        "other",
    }
)


def normalize_events(
    events: list[AudioEventDraft],
    *,
    duration_ms: int,
    merge_gap_ms: int = 500,
) -> list[AudioEventDraft]:
    if duration_ms <= 0:
        raise ValueError("audio event duration must be positive")
    normalized = []
    for event in events:
        category = event.category.strip().lower()
        label = event.label.strip()
        if category not in CATEGORIES:
            raise ValueError(f"unknown audio event category {category!r}")
        if not label or len(label) > 200:
            raise ValueError("audio event label must contain 1-200 characters")
        start = max(0, min(int(event.start_ms), duration_ms))
        end = max(0, min(int(event.end_ms), duration_ms))
        if end <= start:
            continue
        confidence = event.confidence
        if confidence is not None and (
            isinstance(confidence, bool) or not 0 <= confidence <= 1
        ):
            raise ValueError("audio event confidence must be between 0 and 1")
        confidence = float(confidence) if confidence is not None else None
        normalized.append(
            replace(
                event,
                start_ms=start,
                end_ms=end,
                category=category,
                label=label,
                confidence=confidence,
                attributes=dict(event.attributes),
            )
        )
    merged: list[AudioEventDraft] = []
    groups: dict[tuple[str, str], list[AudioEventDraft]] = {}
    for event in normalized:
        groups.setdefault((event.category, event.label), []).append(event)
    for group in groups.values():
        for event in sorted(group, key=lambda row: (row.start_ms, row.end_ms)):
            previous = merged[-1] if merged else None
            if (
                previous is not None
                and previous.category == event.category
                and previous.label == event.label
                and event.start_ms <= previous.end_ms + merge_gap_ms
            ):
                confidences = [
                    value
                    for value in (previous.confidence, event.confidence)
                    if value is not None
                ]
                merged[-1] = replace(
                    previous,
                    end_ms=max(previous.end_ms, event.end_ms),
                    confidence=max(confidences) if confidences else None,
                    attributes={
                        **previous.attributes,
                        **event.attributes,
                        "merged_windows": int(
                            previous.attributes.get("merged_windows", 1)
                        )
                        + int(event.attributes.get("merged_windows", 1)),
                    },
                )
            else:
                merged.append(event)
    return sorted(
        merged,
        key=lambda event: (
            event.start_ms,
            event.end_ms,
            event.category,
            event.label,
        ),
    )
