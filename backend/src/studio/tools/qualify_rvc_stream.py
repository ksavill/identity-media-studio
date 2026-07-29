"""Exercise the managed native-RVC sidecar and emit framed continuity evidence."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from studio.services.rvc_stream_qualification import build_report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("input", type=Path)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--model-label")
    parser.add_argument("--sample-rate", type=int, default=48_000)
    parser.add_argument("--block-ms", type=int, default=250)
    parser.add_argument("--max-seconds", type=float, default=30)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--max-p95-block-rtf", type=float, default=1.0)
    parser.add_argument("--max-late-block-fraction", type=float, default=0.05)
    parser.add_argument("--max-boundary-jump", type=float, default=0.5)
    parser.add_argument("--min-output-rms", type=float, default=0.001)
    return parser


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _resample(audio: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    if source_rate == target_rate:
        return audio.astype(np.float32, copy=False)
    divisor = np.gcd(source_rate, target_rate)
    return resample_poly(
        audio,
        target_rate // divisor,
        source_rate // divisor,
    ).astype(np.float32, copy=False)


async def _run_sidecar(
    args, blocks: list[np.ndarray]
) -> tuple[list[np.ndarray], list[float], float]:
    script = Path(__file__).with_name("rvc_native_stream.py")
    started = time.perf_counter()
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(script),
        str(args.model),
        str(args.index) if args.index else "-",
        str(args.sample_rate),
        str(args.sample_rate),
        str(args.block_ms),
        "rmvpe",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert process.stdin is not None
    assert process.stdout is not None
    assert process.stderr is not None
    stderr_tail = []
    while True:
        line = await asyncio.wait_for(process.stderr.readline(), timeout=240)
        if not line:
            raise RuntimeError(f"stream sidecar exited during load: {' | '.join(stderr_tail[-5:])}")
        message = line.decode(errors="replace").strip()
        if message:
            stderr_tail.append(message)
        if message == "READY":
            break
    load_seconds = time.perf_counter() - started

    output_blocks = []
    conversion_seconds = []
    output_bytes = args.sample_rate * args.block_ms // 1000 * 2
    try:
        for block in blocks:
            raw = np.clip(block * 32767, -32768, 32767).astype(np.int16).tobytes()
            block_started = time.perf_counter()
            process.stdin.write(raw)
            await process.stdin.drain()
            converted = await asyncio.wait_for(
                process.stdout.readexactly(output_bytes),
                timeout=max(30, args.block_ms / 1000 * 20),
            )
            conversion_seconds.append(time.perf_counter() - block_started)
            output_blocks.append(
                np.frombuffer(converted, dtype=np.int16).astype(np.float32) / 32768
            )
    finally:
        process.stdin.close()
        await process.stdin.wait_closed()
        try:
            await asyncio.wait_for(process.wait(), timeout=30)
        except TimeoutError:
            process.kill()
            await process.wait()
    if process.returncode != 0:
        remaining = (await process.stderr.read()).decode(errors="replace")
        raise RuntimeError(
            f"stream sidecar exited {process.returncode}: "
            f"{' | '.join([*stderr_tail[-3:], remaining[-500:]])}"
        )
    return output_blocks, conversion_seconds, load_seconds


def main() -> None:
    parser = _parser()
    args = parser.parse_args()
    missing = [str(path) for path in (args.model, args.input) if not path.is_file()]
    if args.index is not None and not args.index.is_file():
        missing.append(str(args.index))
    if missing:
        parser.error(f"input files do not exist: {', '.join(missing)}")
    if args.sample_rate < 8_000 or args.sample_rate > 192_000:
        parser.error("--sample-rate must be between 8000 and 192000")
    if args.block_ms < 80 or args.block_ms > 1_000:
        parser.error("--block-ms must be between 80 and 1000")
    if args.max_seconds <= 0:
        parser.error("--max-seconds must be positive")

    audio, source_rate = sf.read(str(args.input), dtype="float32", always_2d=True)
    mono = audio.mean(axis=1)
    mono = _resample(mono, int(source_rate), args.sample_rate)
    mono = mono[: round(args.max_seconds * args.sample_rate)]
    block_samples = args.sample_rate * args.block_ms // 1000
    if mono.size < block_samples * 2:
        parser.error("stream qualification needs at least two complete audio blocks")
    block_count = int(np.ceil(mono.size / block_samples))
    mono = np.pad(mono, (0, block_count * block_samples - mono.size))
    blocks = list(mono.reshape(block_count, block_samples))

    try:
        output_blocks, elapsed, load_seconds = asyncio.run(_run_sidecar(args, blocks))
        report = build_report(
            output_blocks,
            elapsed,
            sample_rate=args.sample_rate,
            block_ms=args.block_ms,
            load_seconds=load_seconds,
            model_context={
                "generated_at": datetime.now(UTC).isoformat(),
                "model_label": args.model_label,
                "model_sha256": _sha256(args.model),
                "index_sha256": _sha256(args.index) if args.index else None,
                "input_sha256": _sha256(args.input),
            },
            max_p95_block_rtf=args.max_p95_block_rtf,
            max_late_block_fraction=args.max_late_block_fraction,
            max_boundary_jump=args.max_boundary_jump,
            min_output_rms=args.min_output_rms,
        )
    except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
        parser.error(str(exc))

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        sf.write(
            str(args.output),
            np.concatenate(output_blocks),
            args.sample_rate,
            subtype="PCM_16",
        )
    rendered = json.dumps(report, indent=2, allow_nan=False)
    print(rendered)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(rendered + "\n", encoding="utf-8")
    if not report["passed"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
