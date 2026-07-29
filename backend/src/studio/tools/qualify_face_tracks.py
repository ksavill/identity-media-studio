"""Compare exported video face tracks with reviewed ground truth."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from studio.services.face_track_qualification import evaluate, qualify


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prediction", type=Path)
    parser.add_argument("ground_truth", type=Path)
    parser.add_argument("--latency-ms-p95", type=float, required=True)
    parser.add_argument("--peak-memory-mb", type=float, required=True)
    parser.add_argument("--iou-threshold", type=float, default=0.5)
    parser.add_argument("--min-tracking-idf1", type=float, default=0.8)
    parser.add_argument("--max-fragmentation-rate", type=float, default=0.1)
    parser.add_argument("--max-latency-ms-p95", type=float, default=1000)
    parser.add_argument("--max-peak-memory-mb", type=float, default=8192)
    parser.add_argument("--report", type=Path)
    return parser


def main() -> None:
    parser = _parser()
    args = parser.parse_args()
    try:
        prediction = json.loads(args.prediction.read_text(encoding="utf-8"))
        ground_truth = json.loads(args.ground_truth.read_text(encoding="utf-8"))
        report = qualify(
            evaluate(
                prediction,
                ground_truth,
                iou_threshold=args.iou_threshold,
                latency_ms_p95=args.latency_ms_p95,
                peak_memory_mb=args.peak_memory_mb,
            ),
            min_tracking_idf1=args.min_tracking_idf1,
            max_fragmentation_rate=args.max_fragmentation_rate,
            max_latency_ms_p95=args.max_latency_ms_p95,
            max_peak_memory_mb=args.max_peak_memory_mb,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    rendered = json.dumps(report, indent=2, allow_nan=False)
    print(rendered)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(rendered + "\n", encoding="utf-8")
    if not report["passed"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
