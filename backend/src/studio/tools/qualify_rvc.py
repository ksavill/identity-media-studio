"""Run real native-RVC conversion and emit bounded technical qualification evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import soundfile as sf
import torch

from studio.rvc_native.runtime import NativeRvcRuntime
from studio.services.rvc_qualification import build_report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--index", type=Path)
    parser.add_argument("--pitch", type=int, default=0)
    parser.add_argument("--model-label")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output-dir", type=Path, default=Path("rvc-benchmark-output"))
    parser.add_argument("--report", type=Path)
    parser.add_argument("--max-warm-rtf", type=float, default=1.0)
    parser.add_argument("--max-duration-drift-ms", type=float, default=30.0)
    parser.add_argument("--max-clipped-fraction", type=float, default=0.01)
    parser.add_argument("--min-output-rms", type=float, default=0.001)
    return parser


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main() -> None:
    parser = _parser()
    args = parser.parse_args()
    if args.repeats < 3:
        parser.error("--repeats must be at least 3 to estimate warm p95 latency")
    missing = [str(path) for path in [args.model, *args.inputs] if not path.is_file()]
    if args.index is not None and not args.index.is_file():
        missing.append(str(args.index))
    if missing:
        parser.error(f"input files do not exist: {', '.join(missing)}")
    for source in args.inputs:
        if sf.info(source).duration <= 0:
            parser.error(f"input audio is empty: {source}")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    pairs = [
        (source, args.output_dir / f"{number:03d}-{source.stem}-converted.wav")
        for number, source in enumerate(args.inputs)
    ]
    runtime = NativeRvcRuntime(max_cached_models=2)
    elapsed_runs = []
    if runtime.config.device.startswith("cuda"):
        torch.cuda.reset_peak_memory_stats()
    try:
        for _ in range(args.repeats):
            started = time.perf_counter()
            runtime.convert_many(
                pairs,
                model_path=args.model,
                index_path=args.index,
                params={"pitch_shift_semitones": args.pitch},
            )
            if runtime.config.device.startswith("cuda"):
                torch.cuda.synchronize()
            elapsed_runs.append(time.perf_counter() - started)
        peak_memory_mb = (
            torch.cuda.max_memory_allocated() / (1024 * 1024)
            if runtime.config.device.startswith("cuda")
            else None
        )
        report = build_report(
            pairs,
            cold_elapsed_seconds=elapsed_runs[0],
            warm_elapsed_seconds=sum(elapsed_runs[1:]) / len(elapsed_runs[1:]),
            warm_elapsed_runs_seconds=elapsed_runs[1:],
            peak_memory_mb=peak_memory_mb,
            device=runtime.config.device,
            model_loads=runtime.model_loads,
            max_warm_rtf=args.max_warm_rtf,
            max_duration_drift_ms=args.max_duration_drift_ms,
            max_clipped_fraction=args.max_clipped_fraction,
            min_output_rms=args.min_output_rms,
        )
        report["qualification_context"] = {
            "generated_at": datetime.now(UTC).isoformat(),
            "model_label": args.model_label,
            "model_sha256": _sha256(args.model),
            "index_sha256": _sha256(args.index) if args.index is not None else None,
            "pitch_shift_semitones": args.pitch,
            "repeats": args.repeats,
        }
    finally:
        runtime.close()

    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(rendered + "\n", encoding="utf-8")
    if not report["passed"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
