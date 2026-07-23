"""Measure native RVC cold/warm batch throughput on real voice assets.

Example:
  uv run --extra engines python tools/benchmark_rvc.py voice.pth input.wav --index voice.index
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import soundfile as sf

from studio.rvc_native.runtime import NativeRvcRuntime


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--index", type=Path)
    parser.add_argument("--pitch", type=int, default=0)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--output-dir", type=Path, default=Path("rvc-benchmark-output"))
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    pairs = [
        (source, args.output_dir / f"{number:03d}-{source.stem}.wav")
        for number, source in enumerate(args.inputs)
    ]
    audio_seconds = sum(sf.info(source).duration for source in args.inputs)
    runtime = NativeRvcRuntime(max_cached_models=2)
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    elapsed_runs = []
    for _ in range(args.repeats):
        started = time.perf_counter()
        runtime.convert_many(
            pairs,
            model_path=args.model,
            index_path=args.index,
            params={"pitch_shift_semitones": args.pitch},
        )
        elapsed_runs.append(time.perf_counter() - started)
    warm_elapsed = (
        sum(elapsed_runs[1:]) / len(elapsed_runs[1:])
        if len(elapsed_runs) > 1
        else elapsed_runs[0]
    )
    print(
        json.dumps(
            {
                "files": len(pairs),
                "audio_seconds": round(audio_seconds, 3),
                "cold_elapsed_seconds": round(elapsed_runs[0], 3),
                "cold_real_time_factor": round(elapsed_runs[0] / audio_seconds, 4),
                "warm_elapsed_seconds": round(warm_elapsed, 3),
                "warm_real_time_factor": round(warm_elapsed / audio_seconds, 4),
                "repeats": args.repeats,
                "model_loads": runtime.model_loads,
                "device": runtime.config.device,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
