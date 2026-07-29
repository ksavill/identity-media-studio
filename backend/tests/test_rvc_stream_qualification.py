import numpy as np

from studio.services.rvc_stream_qualification import build_report


def test_stream_qualification_reports_continuity_and_deadlines():
    blocks = [
        np.linspace(0, 0.1, 400, dtype=np.float32),
        np.linspace(0.1, 0.2, 400, dtype=np.float32),
        np.linspace(0.2, 0.1, 400, dtype=np.float32),
    ]

    report = build_report(
        blocks,
        [0.01, 0.012, 0.011],
        sample_rate=8_000,
        block_ms=50,
        load_seconds=1.2,
        model_context={"model_sha256": "a" * 64},
    )

    assert report["passed"] is True
    assert report["summary"]["block_count"] == 3
    assert report["summary"]["late_block_fraction"] == 0
    assert report["summary"]["maximum_boundary_jump"] == 0


def test_stream_qualification_fails_late_discontinuous_or_malformed_blocks():
    report = build_report(
        [
            np.full(400, -0.4, dtype=np.float32),
            np.full(399, 0.4, dtype=np.float32),
        ],
        [0.1, 0.1],
        sample_rate=8_000,
        block_ms=50,
        load_seconds=1,
        model_context={},
        max_boundary_jump=0.5,
    )

    assert report["passed"] is False
    assert {issue["code"] for issue in report["issues"]} == {
        "block_size",
        "p95_block_rtf",
        "late_block_fraction",
        "boundary_jump",
    }
