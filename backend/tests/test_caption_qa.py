from dataclasses import dataclass

from studio.services.caption_qa import (
    evaluate_caption_cues,
    evaluate_timeline_captions,
)


@dataclass
class Cue:
    id: str
    start_ms: int
    end_ms: int
    text: str | None


def test_caption_qa_reports_layout_speed_and_duration_with_stable_order():
    report = evaluate_caption_cues(
        [
            Cue("fast", 2_000, 2_500, "This caption is too fast."),
            Cue(
                "layout",
                0,
                900,
                "This first subtitle line is intentionally longer than forty-two characters.\n"
                "Second line\n"
                "Third line",
            ),
            Cue("empty", 3_000, 4_000, None),
        ]
    )
    assert report["passed"] is False
    assert report["checked_cues"] == 2
    assert report["counts"] == {
        "duration_too_short": 2,
        "line_too_long": 1,
        "reading_speed": 2,
        "too_many_lines": 1,
    }
    assert [(row["segment_id"], row["code"]) for row in report["issues"]] == [
        ("layout", "duration_too_short"),
        ("layout", "line_too_long"),
        ("layout", "reading_speed"),
        ("layout", "too_many_lines"),
        ("fast", "duration_too_short"),
        ("fast", "reading_speed"),
    ]
    assert report["profile"]["max_characters_per_line"] == 42
    assert report["maximum_characters_per_second"] > 20


def test_caption_qa_accepts_readable_two_line_cues():
    report = evaluate_caption_cues(
        [Cue("ok", 0, 3_000, "A readable first line\nand a concise second line")]
    )
    assert report["passed"] is True
    assert report["issue_count"] == 0


def test_caption_qa_evaluates_frame_bound_timeline_cues():
    report = evaluate_timeline_captions(
        [
            {
                "id": "frame-cue",
                "start_frame": 30,
                "end_frame": 90,
                "text": "Readable burned caption",
            }
        ],
        frame_rate_num=30_000,
        frame_rate_den=1_001,
    )
    assert report["passed"] is True
    assert report["issues"] == []
    assert report["checked_cues"] == 1
