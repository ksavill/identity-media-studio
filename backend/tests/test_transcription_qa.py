from dataclasses import dataclass

from studio.services.transcription_qa import evaluate_transcription_confidence


@dataclass
class Segment:
    id: str
    start_ms: int
    end_ms: int
    text: str | None
    transcription_confidence: float | None


def test_transcription_confidence_qa_reports_only_scored_low_evidence():
    report = evaluate_transcription_confidence(
        [
            Segment("high", 0, 1000, "clear", 0.95),
            Segment("low", 1000, 2000, "uncertain", 0.42),
            Segment("manual", 2000, 3000, "human corrected", None),
            Segment("empty", 3000, 4000, None, 0.1),
        ]
    )
    assert report == {
        "passed": False,
        "threshold": 0.6,
        "scored_segment_count": 2,
        "unscored_segment_count": 1,
        "issue_count": 1,
        "issues": [
            {
                "code": "low_transcription_confidence",
                "segment_id": "low",
                "start_ms": 1000,
                "end_ms": 2000,
                "confidence": 0.42,
                "threshold": 0.6,
                "detail": "ASR confidence is 42%; review values below 60%.",
            }
        ],
    }
