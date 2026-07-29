"""Normalize, validate, and review overlapping-speaker diarization evidence."""

from __future__ import annotations

from dataclasses import replace
from itertools import pairwise
from typing import Any, Literal, cast

from studio.engines.base import SegmentDraft

OverlapStatus = Literal["none", "detected", "confirmed"]
VALID_OVERLAP_STATUSES = frozenset({"none", "detected", "confirmed"})


def validate_overlap_evidence(
    status: str,
    confidence: float | None,
) -> tuple[OverlapStatus, float | None]:
    normalized = status.strip().lower()
    if normalized not in VALID_OVERLAP_STATUSES:
        raise ValueError(
            "overlap status must be one of none, detected, or confirmed"
        )
    if confidence is not None and (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not 0 <= confidence <= 1
    ):
        raise ValueError("overlap confidence must be between zero and one")
    if normalized == "none":
        confidence = None
    return cast(OverlapStatus, normalized), confidence


def _merge_adjacent(drafts: list[SegmentDraft]) -> list[SegmentDraft]:
    merged: list[SegmentDraft] = []
    for draft in sorted(
        drafts,
        key=lambda row: (row.start_ms, row.end_ms, row.speaker_label),
    ):
        if (
            merged
            and merged[-1].speaker_label == draft.speaker_label
            and merged[-1].end_ms == draft.start_ms
            and merged[-1].confidence == draft.confidence
            and merged[-1].overlap_status == draft.overlap_status
            and merged[-1].overlap_confidence == draft.overlap_confidence
            and merged[-1].text == draft.text
            and merged[-1].transcription_confidence
            == draft.transcription_confidence
            and merged[-1].words == draft.words
        ):
            merged[-1].end_ms = draft.end_ms
        else:
            merged.append(draft)
    return merged


def detect_overlapping_speech(
    drafts: list[SegmentDraft],
    *,
    split_regions: bool,
    minimum_overlap_ms: int = 1,
) -> list[SegmentDraft]:
    """Mark concurrent different-speaker activity.

    Diarization-only output can be split at every activity boundary so overlap
    evidence covers only the exact concurrent region. Text-bearing fused output
    is never split because doing so would fabricate word/text attribution.
    """

    if not 1 <= minimum_overlap_ms <= 10_000:
        raise ValueError("minimum overlap must be between 1 and 10000 milliseconds")
    if not drafts:
        return []
    for draft in drafts:
        validate_overlap_evidence(
            draft.overlap_status,
            draft.overlap_confidence,
        )
        if draft.end_ms <= draft.start_ms:
            raise ValueError("diarization segment end must be after start")

    can_split = split_regions and all(
        not (draft.text or "").strip() and not draft.words for draft in drafts
    )
    if not can_split:
        output = [replace(draft) for draft in drafts]
        for index, draft in enumerate(output):
            peers = [
                other
                for peer_index, other in enumerate(output)
                if peer_index != index
                and other.speaker_label != draft.speaker_label
                and min(draft.end_ms, other.end_ms)
                - max(draft.start_ms, other.start_ms)
                >= minimum_overlap_ms
            ]
            if peers and draft.overlap_status == "none":
                peer_confidences = [
                    value
                    for value in [draft.confidence, *(peer.confidence for peer in peers)]
                    if value is not None
                ]
                draft.overlap_status = "detected"
                draft.overlap_confidence = (
                    min(peer_confidences) if peer_confidences else None
                )
        return sorted(
            output,
            key=lambda row: (row.start_ms, row.end_ms, row.speaker_label),
        )

    boundaries = sorted(
        {point for draft in drafts for point in (draft.start_ms, draft.end_ms)}
    )
    output: list[SegmentDraft] = []
    for start_ms, end_ms in pairwise(boundaries):
        if end_ms <= start_ms:
            continue
        active_by_label: dict[str, SegmentDraft] = {}
        for draft in drafts:
            if draft.start_ms >= end_ms or draft.end_ms <= start_ms:
                continue
            current = active_by_label.get(draft.speaker_label)
            if current is None or (draft.confidence or -1) > (
                current.confidence or -1
            ):
                active_by_label[draft.speaker_label] = draft
        if not active_by_label:
            continue
        is_overlap = (
            len(active_by_label) > 1
            and end_ms - start_ms >= minimum_overlap_ms
        )
        confidences = [
            draft.confidence
            for draft in active_by_label.values()
            if draft.confidence is not None
        ]
        overlap_confidence = min(confidences) if is_overlap and confidences else None
        for draft in active_by_label.values():
            status = draft.overlap_status
            confidence = draft.overlap_confidence
            if is_overlap and status == "none":
                status = "detected"
                confidence = overlap_confidence
            output.append(
                replace(
                    draft,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    overlap_status=status,
                    overlap_confidence=confidence,
                    words=list(draft.words),
                )
            )
    return _merge_adjacent(output)


def _segment_label(segment: Any) -> str:
    label = getattr(segment, "speaker_label", None)
    if isinstance(label, str) and label:
        return label
    speaker = getattr(segment, "speaker", None)
    speaker_label = getattr(speaker, "label", None)
    return speaker_label if isinstance(speaker_label, str) else "SPEAKER_00"


def _segment_id(segment: Any, index: int) -> str:
    value = getattr(segment, "id", None)
    return str(value) if value is not None else f"segment-{index}"


def _speaker_key(segment: Any) -> str:
    speaker_id = getattr(segment, "speaker_id", None)
    if speaker_id is not None:
        return f"id:{speaker_id}"
    return f"label:{_segment_label(segment)}"


def unsafe_speaker_audio_indexes(segments: list[Any]) -> set[int]:
    """Segments unsafe for embeddings, references, training, or isolated export.

    Concurrent speakers remain clean when both turns have explicit, different source
    channels. Mixdown, missing-channel, and same-channel collisions fail closed.
    """

    unsafe: set[int] = set()
    cross_speaker_channel_safety: dict[int, list[bool]] = {}
    ordered = sorted(
        enumerate(segments),
        key=lambda row: (row[1].start_ms, row[1].end_ms),
    )
    for ordered_index, (source_index, segment) in enumerate(ordered):
        for peer_index, peer in ordered[ordered_index + 1 :]:
            if peer.start_ms >= segment.end_ms:
                break
            if (
                peer.end_ms > segment.start_ms
                and _speaker_key(peer) != _speaker_key(segment)
            ):
                channel_index = getattr(segment, "channel_index", None)
                peer_channel_index = getattr(peer, "channel_index", None)
                isolated = (
                    isinstance(channel_index, int)
                    and not isinstance(channel_index, bool)
                    and isinstance(peer_channel_index, int)
                    and not isinstance(peer_channel_index, bool)
                    and channel_index != peer_channel_index
                )
                cross_speaker_channel_safety.setdefault(source_index, []).append(
                    isolated
                )
                cross_speaker_channel_safety.setdefault(peer_index, []).append(
                    isolated
                )
                if not isolated:
                    unsafe.update((source_index, peer_index))
    for index, segment in enumerate(segments):
        if str(getattr(segment, "overlap_status", "none")) == "none":
            continue
        peer_safety = cross_speaker_channel_safety.get(index, [])
        if not peer_safety or not all(peer_safety):
            unsafe.add(index)
    return unsafe


def _union_duration(spans: list[tuple[int, int]]) -> int:
    total = 0
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    for start, end in merged:
        total += end - start
    return total


def overlap_qa_report(segments: list[Any]) -> dict:
    """Return machine-readable human-review evidence for concurrent speech."""

    ordered = sorted(
        enumerate(segments),
        key=lambda row: (
            int(row[1].start_ms),
            int(row[1].end_ms),
        ),
    )
    issues: list[dict] = []
    overlap_spans: list[tuple[int, int]] = []
    paired_indexes: set[int] = set()
    detected_pairs = 0
    confirmed_pairs = 0
    pair_count = 0
    for ordered_index, (source_index, segment) in enumerate(ordered):
        start = int(segment.start_ms)
        end = int(segment.end_ms)
        label = _segment_label(segment)
        status, _ = validate_overlap_evidence(
            str(getattr(segment, "overlap_status", "none")),
            getattr(segment, "overlap_confidence", None),
        )
        for peer_index, peer in ordered[ordered_index + 1 :]:
            peer_start = int(peer.start_ms)
            if peer_start >= end:
                break
            peer_end = int(peer.end_ms)
            overlap_start = max(start, peer_start)
            overlap_end = min(end, peer_end)
            if overlap_end <= overlap_start:
                continue
            peer_label = _segment_label(peer)
            peer_status, _ = validate_overlap_evidence(
                str(getattr(peer, "overlap_status", "none")),
                getattr(peer, "overlap_confidence", None),
            )
            pair_count += 1
            paired_indexes.update((source_index, peer_index))
            overlap_spans.append((overlap_start, overlap_end))
            ids = [
                _segment_id(segment, source_index),
                _segment_id(peer, peer_index),
            ]
            labels = [label, peer_label]
            if label == peer_label:
                code = "same_speaker_overlap"
                detail = (
                    f"{label} has duplicate concurrent segments; merge, retime, "
                    "or delete one."
                )
            elif status == peer_status == "confirmed":
                confirmed_pairs += 1
                continue
            elif "detected" in (status, peer_status):
                detected_pairs += 1
                code = "detected_overlap_needs_review"
                detail = (
                    f"Detected concurrent speech from {label} and {peer_label}; "
                    "confirm it or correct the speaker/timing."
                )
            else:
                code = "unmarked_overlap"
                detail = (
                    f"{label} and {peer_label} overlap without confirmed "
                    "concurrent-speech evidence."
                )
            issues.append(
                {
                    "code": code,
                    "segment_ids": ids,
                    "speaker_labels": labels,
                    "start_ms": overlap_start,
                    "end_ms": overlap_end,
                    "detail": detail,
                }
            )
    for index, segment in enumerate(segments):
        status, _ = validate_overlap_evidence(
            str(getattr(segment, "overlap_status", "none")),
            getattr(segment, "overlap_confidence", None),
        )
        if status == "none" or index in paired_indexes:
            continue
        issues.append(
            {
                "code": "orphan_overlap_mark",
                "segment_ids": [_segment_id(segment, index)],
                "speaker_labels": [_segment_label(segment)],
                "start_ms": int(segment.start_ms),
                "end_ms": int(segment.end_ms),
                "detail": (
                    "This segment is marked as overlapping speech but has no "
                    "concurrent speaker segment."
                ),
            }
        )
    issues.sort(key=lambda issue: (issue["start_ms"], issue["code"]))
    return {
        "passed": not issues,
        "issue_count": len(issues),
        "overlap_pair_count": pair_count,
        "detected_pair_count": detected_pairs,
        "confirmed_pair_count": confirmed_pairs,
        "total_overlap_ms": _union_duration(overlap_spans),
        "issues": issues,
    }
