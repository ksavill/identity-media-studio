"""Multi-resolution waveform peaks so the editor renders without decoding audio
client-side (PLAN.md §5.1). Output: compact JSON of int8 min/max pairs per zoom level."""

import json
from pathlib import Path

import numpy as np
import soundfile as sf

LEVELS = (256, 2048, 16384)  # samples per bucket, fine → coarse
_BLOCK = 1024 * 256


def compute_peaks(wav_path: Path) -> dict:
    finest = LEVELS[0]
    mins: list[np.ndarray] = []
    maxs: list[np.ndarray] = []
    carry = np.empty(0, dtype=np.float32)

    with sf.SoundFile(str(wav_path)) as f:
        sample_rate = f.samplerate
        frames = f.frames
        for block in f.blocks(blocksize=_BLOCK, dtype="float32", always_2d=True):
            mono = block.mean(axis=1)
            data = np.concatenate([carry, mono]) if carry.size else mono
            usable = (data.size // finest) * finest
            carry = data[usable:]
            if usable:
                chunk = data[:usable].reshape(-1, finest)
                mins.append(chunk.min(axis=1))
                maxs.append(chunk.max(axis=1))
    if carry.size:
        mins.append(np.array([carry.min()], dtype=np.float32))
        maxs.append(np.array([carry.max()], dtype=np.float32))

    fine_min = np.concatenate(mins) if mins else np.zeros(1, dtype=np.float32)
    fine_max = np.concatenate(maxs) if maxs else np.zeros(1, dtype=np.float32)

    levels = []
    cur_min, cur_max, cur_spb = fine_min, fine_max, finest
    for spb in LEVELS:
        factor = spb // cur_spb
        if factor > 1:
            usable = (cur_min.size // factor) * factor
            if usable == 0:
                red_min, red_max = cur_min.min(keepdims=True), cur_max.max(keepdims=True)
            else:
                red_min = cur_min[:usable].reshape(-1, factor).min(axis=1)
                red_max = cur_max[:usable].reshape(-1, factor).max(axis=1)
                if cur_min.size > usable:
                    red_min = np.append(red_min, cur_min[usable:].min())
                    red_max = np.append(red_max, cur_max[usable:].max())
            cur_min, cur_max, cur_spb = red_min, red_max, spb
        levels.append(
            {
                "spb": spb,
                "min": np.clip(np.round(cur_min * 127), -127, 127).astype(int).tolist(),
                "max": np.clip(np.round(cur_max * 127), -127, 127).astype(int).tolist(),
            }
        )

    return {
        "version": 1,
        "sample_rate": sample_rate,
        "frames": frames,
        "duration_ms": int(frames / sample_rate * 1000),
        "levels": levels,
    }


def write_peaks(wav_path: Path, out_path: Path) -> dict:
    peaks = compute_peaks(wav_path)
    out_path.write_text(json.dumps(peaks, separators=(",", ":")), encoding="utf-8")
    return peaks
