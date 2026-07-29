from dataclasses import replace

import pytest

from studio.engines.base import SegmentDraft, WordTimingDraft
from studio.engines.diarization_pyannote import _segments_from_output
from studio.services.overlap_diarization import (
    detect_overlapping_speech,
    overlap_qa_report,
    unsafe_speaker_audio_indexes,
    validate_overlap_evidence,
)


def test_diarization_only_output_is_split_at_exact_overlap_boundaries():
    drafts = [
        SegmentDraft(0, 3000, "A", confidence=0.9),
        SegmentDraft(1000, 2000, "B", confidence=0.8),
    ]
    result = detect_overlapping_speech(drafts, split_regions=True)
    assert [
        (
            row.start_ms,
            row.end_ms,
            row.speaker_label,
            row.overlap_status,
            row.overlap_confidence,
        )
        for row in result
    ] == [
        (0, 1000, "A", "none", None),
        (1000, 2000, "A", "detected", 0.8),
        (1000, 2000, "B", "detected", 0.8),
        (2000, 3000, "A", "none", None),
    ]


def test_text_bearing_fused_output_is_marked_without_fabricating_splits():
    drafts = [
        SegmentDraft(
            0,
            3000,
            "A",
            text="one continuous utterance",
            words=[WordTimingDraft("one", 0, 500)],
        ),
        SegmentDraft(1000, 2000, "B", text="interjection"),
    ]
    result = detect_overlapping_speech(drafts, split_regions=True)
    assert [(row.start_ms, row.end_ms) for row in result] == [(0, 3000), (1000, 2000)]
    assert all(row.overlap_status == "detected" for row in result)
    assert result[0].text == "one continuous utterance"
    assert result[0].words[0].text == "one"


def test_overlap_qa_separates_detected_confirmed_and_invalid_geometry():
    detected = [
        SegmentDraft(0, 1000, "A", overlap_status="detected"),
        SegmentDraft(500, 1200, "B", overlap_status="detected"),
    ]
    report = overlap_qa_report(detected)
    assert report["passed"] is False
    assert report["detected_pair_count"] == 1
    assert report["total_overlap_ms"] == 500
    assert report["issues"][0]["code"] == "detected_overlap_needs_review"

    confirmed = [
        replace(row, overlap_status="confirmed")
        for row in detected
    ]
    report = overlap_qa_report(confirmed)
    assert report["passed"] is True
    assert report["confirmed_pair_count"] == 1

    invalid = [
        SegmentDraft(0, 1000, "A"),
        SegmentDraft(500, 1200, "A"),
        SegmentDraft(2000, 2500, "B", overlap_status="confirmed"),
    ]
    report = overlap_qa_report(invalid)
    assert {issue["code"] for issue in report["issues"]} == {
        "same_speaker_overlap",
        "orphan_overlap_mark",
    }


def test_overlap_evidence_validation_is_fail_closed():
    assert validate_overlap_evidence("CONFIRMED", 0.75) == ("confirmed", 0.75)
    assert validate_overlap_evidence("none", None) == ("none", None)
    with pytest.raises(ValueError, match="status"):
        validate_overlap_evidence("maybe", None)
    with pytest.raises(ValueError, match="confidence"):
        validate_overlap_evidence("detected", 1.1)


def test_speaker_audio_safety_rejects_marks_and_unmarked_cross_speaker_geometry():
    segments = [
        SegmentDraft(0, 1000, "A"),
        SegmentDraft(500, 1200, "B"),
        SegmentDraft(2000, 3000, "C", overlap_status="confirmed"),
        SegmentDraft(4000, 5000, "D"),
    ]
    assert unsafe_speaker_audio_indexes(segments) == {0, 1, 2}


def test_speaker_audio_safety_accepts_concurrency_on_distinct_known_channels():
    segments = [
        SegmentDraft(
            0,
            1000,
            "CH01_A",
            overlap_status="detected",
            channel_index=0,
            channel_label="Channel 1",
        ),
        SegmentDraft(
            0,
            1000,
            "CH02_B",
            overlap_status="detected",
            channel_index=1,
            channel_label="Channel 2",
        ),
        SegmentDraft(
            2000,
            3000,
            "CH01_A",
            overlap_status="detected",
            channel_index=0,
            channel_label="Channel 1",
        ),
        SegmentDraft(
            2500,
            3500,
            "CH01_C",
            overlap_status="detected",
            channel_index=0,
            channel_label="Channel 1",
        ),
    ]
    assert unsafe_speaker_audio_indexes(segments) == {2, 3}


def test_pyannote_version_adapter_prefers_regular_overlap_preserving_output():
    class Turn:
        def __init__(self, start, end):
            self.start = start
            self.end = end

    class V4Output:
        speaker_diarization = [
            (Turn(0.0, 2.0), "A"),
            (Turn(1.0, 1.5), "B"),
        ]
        exclusive_speaker_diarization = [(Turn(0.0, 2.0), "A")]

    segments = _segments_from_output(V4Output())
    assert [
        (row.start_ms, row.end_ms, row.speaker_label)
        for row in segments
    ] == [(0, 2000, "A"), (1000, 1500, "B")]
