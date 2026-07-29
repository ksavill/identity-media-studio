"""Numpy DSP primitives for the replacement pipeline (PLAN.md §7.2).

All functions operate on float32 arrays shaped (samples, channels).
"""

from contextlib import ExitStack
from pathlib import Path

import numpy as np
import soundfile as sf


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    return data, sr


def write_wav(path: Path, data: np.ndarray, sample_rate: int) -> None:
    sf.write(str(path), data, sample_rate, subtype="PCM_16")


def concatenate_wav_slices(
    slices: list[tuple[Path, int, int] | tuple[Path, int, int, int | None]],
    output: Path,
) -> tuple[int, int]:
    """Read only requested millisecond ranges and write one concatenated WAV.

    Source handles are cached so several selected segments from one long recording do
    not repeatedly open or decode the complete master. Returns (sample_rate, frames).
    """
    parts: list[np.ndarray] = []
    sample_rate: int | None = None
    with ExitStack() as stack:
        sources: dict[Path, sf.SoundFile] = {}
        for item in slices:
            path, start_ms, end_ms = item[:3]
            channel_index = item[3] if len(item) == 4 else None
            source = sources.get(path)
            if source is None:
                source = stack.enter_context(sf.SoundFile(str(path), mode="r"))
                sources[path] = source
            if sample_rate is None:
                sample_rate = int(source.samplerate)
            if source.samplerate != sample_rate:
                continue
            if channel_index is not None and not 0 <= channel_index < source.channels:
                continue
            start = max(0, int(start_ms / 1000 * sample_rate))
            end = min(int(end_ms / 1000 * sample_rate), len(source))
            if end <= start:
                continue
            source.seek(start)
            part = source.read(end - start, dtype="float32", always_2d=True)
            if part.size:
                part = (
                    part[:, channel_index : channel_index + 1]
                    if channel_index is not None
                    else part.mean(axis=1, keepdims=True)
                )
                parts.append(part)
    if not parts or sample_rate is None:
        raise ValueError("no readable audio found for the selected speaker segments")
    data = np.concatenate(parts)
    write_wav(output, data, sample_rate)
    return sample_rate, int(data.shape[0])


def to_channels(data: np.ndarray, channels: int) -> np.ndarray:
    if data.shape[1] == channels:
        return data
    if channels == 1:
        return data.mean(axis=1, keepdims=True)
    if data.shape[1] == 1:
        return np.repeat(data, channels, axis=1)
    return data[:, :channels]


def rms(data: np.ndarray) -> float:
    if data.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(data))))


def match_rms(data: np.ndarray, target_rms: float, limit: float = 8.0) -> np.ndarray:
    """Scale `data` to the target RMS (gain clamped to ±limit×), soft-clipped to [-1, 1]."""
    current = rms(data)
    if current < 1e-8 or target_rms < 1e-8:
        return data
    gain = float(np.clip(target_rms / current, 1.0 / limit, limit))
    return np.clip(data * gain, -1.0, 1.0)


def fit_length(data: np.ndarray, length: int) -> np.ndarray:
    """Pad with silence or trim so data has exactly `length` samples (duration safety)."""
    if data.shape[0] == length:
        return data
    if data.shape[0] > length:
        return data[:length]
    pad = np.zeros((length - data.shape[0], data.shape[1]), dtype=data.dtype)
    return np.concatenate([data, pad])


def splice_with_crossfade(
    base: np.ndarray, replacement: np.ndarray, start: int, fade_samples: int
) -> None:
    """Write `replacement` into `base` at `start`, equal-power crossfading both edges.
    Mutates `base` in place. `replacement` must already be fit to the span length."""
    end = start + replacement.shape[0]
    if start < 0 or end > base.shape[0]:
        raise ValueError("replacement span out of bounds")
    span = replacement.copy()
    n = span.shape[0]
    fade = int(min(fade_samples, n // 2))
    if fade > 0:
        t = np.linspace(0.0, np.pi / 2, fade, dtype=np.float32)[:, None]
        fade_in = np.sin(t)
        fade_out = np.cos(t)
        span[:fade] = span[:fade] * fade_in + base[start : start + fade] * fade_out
        span[n - fade :] = (
            span[n - fade :] * fade_in[::-1] + base[end - fade : end] * fade_out[::-1]
        )
    base[start:end] = span


def plan_spans(
    target_segments_ms: list[tuple[int, int]],
    total_ms: int,
    *,
    merge_gap_ms: int = 250,
    pad_ms: int = 200,
    min_span_ms: int = 300,
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Merge close segments, add context padding, clamp, drop sub-floor spans.

    Returns (spans, skipped) in ms, both sorted and non-overlapping.
    """
    if not target_segments_ms:
        return [], []
    ordered = sorted(target_segments_ms)
    merged: list[list[int]] = [list(ordered[0])]
    for start, end in ordered[1:]:
        if start - merged[-1][1] <= merge_gap_ms:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])

    spans: list[tuple[int, int]] = []
    skipped: list[tuple[int, int]] = []
    for start, end in merged:
        if end - start < min_span_ms:
            skipped.append((start, end))
            continue
        padded = (max(0, start - pad_ms), min(total_ms, end + pad_ms))
        if spans and padded[0] <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], padded[1]))
        else:
            spans.append(padded)
    return spans, skipped


def find_overlaps(
    spans_ms: list[tuple[int, int]], other_segments_ms: list[tuple[int, int]]
) -> list[tuple[int, int]]:
    """Spans that overlap any other-speaker segment (for the overlap policy/QA list)."""
    overlapping = []
    for span in spans_ms:
        if any(span[0] < o_end and o_start < span[1] for o_start, o_end in other_segments_ms):
            overlapping.append(span)
    return overlapping
