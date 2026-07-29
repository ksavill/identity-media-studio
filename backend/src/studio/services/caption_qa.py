"""Deterministic subtitle layout and reading-speed checks."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

MAX_CHARACTERS_PER_LINE = 42
MAX_LINES = 2
MAX_CHARACTERS_PER_SECOND = 20.0
MIN_DURATION_MS = 1_000


class CaptionCue(Protocol):
    id: object
    start_ms: int
    end_ms: int
    text: str | None


@dataclass(frozen=True)
class CaptionQaIssue:
    code: str
    segment_id: str
    start_ms: int
    end_ms: int
    detail: str
    measured: float
    limit: float


@dataclass(frozen=True)
class _FrameCaptionCue:
    id: object
    start_ms: int
    end_ms: int
    text: str | None


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.replace("\r\n", "\n").split("\n")]


def evaluate_caption_cues(cues: Iterable[CaptionCue]) -> dict:
    issues: list[CaptionQaIssue] = []
    checked_cues = 0
    maximum_characters_per_second = 0.0
    maximum_line_length = 0
    for cue in cues:
        text = (cue.text or "").strip()
        if not text:
            continue
        checked_cues += 1
        duration_ms = max(1, cue.end_ms - cue.start_ms)
        lines = _lines(text)
        line_length = max((len(line) for line in lines), default=0)
        visible_character_count = len(text.replace("\n", "").replace("\r", ""))
        characters_per_second = visible_character_count / (duration_ms / 1000)
        maximum_characters_per_second = max(
            maximum_characters_per_second,
            characters_per_second,
        )
        maximum_line_length = max(maximum_line_length, line_length)
        common = {
            "segment_id": str(cue.id),
            "start_ms": cue.start_ms,
            "end_ms": cue.end_ms,
        }
        if duration_ms < MIN_DURATION_MS:
            issues.append(
                CaptionQaIssue(
                    code="duration_too_short",
                    detail=f"Cue is {duration_ms} ms; minimum is {MIN_DURATION_MS} ms.",
                    measured=float(duration_ms),
                    limit=float(MIN_DURATION_MS),
                    **common,
                )
            )
        if len(lines) > MAX_LINES:
            issues.append(
                CaptionQaIssue(
                    code="too_many_lines",
                    detail=f"Cue uses {len(lines)} lines; maximum is {MAX_LINES}.",
                    measured=float(len(lines)),
                    limit=float(MAX_LINES),
                    **common,
                )
            )
        if line_length > MAX_CHARACTERS_PER_LINE:
            issues.append(
                CaptionQaIssue(
                    code="line_too_long",
                    detail=(
                        f"Longest line is {line_length} characters; "
                        f"maximum is {MAX_CHARACTERS_PER_LINE}."
                    ),
                    measured=float(line_length),
                    limit=float(MAX_CHARACTERS_PER_LINE),
                    **common,
                )
            )
        if characters_per_second > MAX_CHARACTERS_PER_SECOND:
            issues.append(
                CaptionQaIssue(
                    code="reading_speed",
                    detail=(
                        f"Reading speed is {characters_per_second:.1f} characters/second; "
                        f"maximum is {MAX_CHARACTERS_PER_SECOND:.1f}."
                    ),
                    measured=round(characters_per_second, 3),
                    limit=MAX_CHARACTERS_PER_SECOND,
                    **common,
                )
            )
    ordered = sorted(issues, key=lambda issue: (issue.start_ms, issue.code, issue.segment_id))
    counts: dict[str, int] = {}
    for issue in ordered:
        counts[issue.code] = counts.get(issue.code, 0) + 1
    return {
        "passed": not ordered,
        "checked_cues": checked_cues,
        "issue_count": len(ordered),
        "counts": counts,
        "profile": {
            "max_characters_per_line": MAX_CHARACTERS_PER_LINE,
            "max_lines": MAX_LINES,
            "max_characters_per_second": MAX_CHARACTERS_PER_SECOND,
            "min_duration_ms": MIN_DURATION_MS,
        },
        "maximum_characters_per_second": round(maximum_characters_per_second, 3),
        "maximum_line_length": maximum_line_length,
        "issues": [issue.__dict__ for issue in ordered],
    }


def evaluate_timeline_captions(
    captions: Iterable[dict],
    *,
    frame_rate_num: int,
    frame_rate_den: int,
) -> dict:
    """Evaluate immutable frame-bound cues against the delivery profile."""

    def milliseconds(frames: int) -> int:
        numerator = int(frames) * 1000 * int(frame_rate_den)
        return (2 * numerator + int(frame_rate_num)) // (2 * int(frame_rate_num))

    return evaluate_caption_cues(
        _FrameCaptionCue(
            id=caption["id"],
            start_ms=milliseconds(int(caption["start_frame"])),
            end_ms=milliseconds(int(caption["end_frame"])),
            text=str(caption.get("text") or ""),
        )
        for caption in captions
    )
