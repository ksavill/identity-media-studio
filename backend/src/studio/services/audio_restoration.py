"""Bounded, channel-preserving non-generative audio restoration primitives."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import ndimage, signal

PRESETS: dict[str, dict[str, Any]] = {
    "denoise": {
        "denoise_strength": 0.65,
    },
    "dereverb": {
        "dereverb_strength": 0.55,
    },
    "declip": {
        "declip": True,
    },
    "remove_hum": {
        "hum_frequency": 60,
        "hum_harmonics": 5,
    },
    "dialogue_cleanup": {
        "denoise_strength": 0.45,
        "dereverb_strength": 0.30,
        "declip": True,
        "hum_frequency": 60,
        "hum_harmonics": 4,
    },
    "full_restoration": {
        "denoise_strength": 0.65,
        "dereverb_strength": 0.50,
        "declip": True,
        "hum_frequency": 60,
        "hum_harmonics": 5,
    },
}
DEFAULT_PRESET = "dialogue_cleanup"
CHUNK_SECONDS = 8
CONTEXT_SECONDS = 0.5
MAX_CHANNELS = 32


def _bounded_float(
    value: object,
    *,
    name: str,
    minimum: float,
    maximum: float,
) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number")
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number") from None
    if not math.isfinite(result) or not minimum <= result <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return result


def _bounded_int(
    value: object,
    *,
    name: str,
    minimum: int,
    maximum: int,
) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be an integer") from None
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{name} must be an integer")
    if not minimum <= result <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return result


def normalize_params(params: dict | None) -> dict[str, Any]:
    raw = dict(params or {})
    preset = str(raw.get("preset") or DEFAULT_PRESET).strip().lower()
    if preset not in PRESETS:
        raise ValueError(f"restoration preset must be one of {sorted(PRESETS)}")
    merged = {**PRESETS[preset], **raw, "preset": preset}
    normalized: dict[str, Any] = {
        "preset": preset,
        "denoise_strength": _bounded_float(
            merged.get("denoise_strength", 0),
            name="denoise strength",
            minimum=0,
            maximum=1,
        ),
        "dereverb_strength": _bounded_float(
            merged.get("dereverb_strength", 0),
            name="dereverb strength",
            minimum=0,
            maximum=1,
        ),
        "declip": bool(merged.get("declip", False)),
        "clip_threshold": _bounded_float(
            merged.get("clip_threshold", 0.985),
            name="clip threshold",
            minimum=0.8,
            maximum=1,
        ),
        "max_clip_ms": _bounded_float(
            merged.get("max_clip_ms", 20),
            name="maximum clipped run",
            minimum=0.1,
            maximum=100,
        ),
        "hum_frequency": (
            _bounded_int(
                merged["hum_frequency"],
                name="hum frequency",
                minimum=45,
                maximum=65,
            )
            if merged.get("hum_frequency") is not None
            else None
        ),
        "hum_harmonics": _bounded_int(
            merged.get("hum_harmonics", 0),
            name="hum harmonics",
            minimum=0,
            maximum=10,
        ),
        "hum_q": _bounded_float(
            merged.get("hum_q", 30),
            name="hum filter Q",
            minimum=5,
            maximum=100,
        ),
    }
    if normalized["hum_frequency"] is None:
        normalized["hum_harmonics"] = 0
    if not any(
        (
            normalized["denoise_strength"] > 0,
            normalized["dereverb_strength"] > 0,
            normalized["declip"],
            normalized["hum_harmonics"] > 0,
        )
    ):
        raise ValueError("restoration must enable at least one operation")
    return normalized


def _spectral_process(
    audio: np.ndarray,
    sample_rate: int,
    *,
    denoise_strength: float,
    dereverb_strength: float,
) -> np.ndarray:
    if denoise_strength <= 0 and dereverb_strength <= 0:
        return audio
    output = np.empty_like(audio, dtype=np.float32)
    window = min(2048, max(256, 2 ** int(math.log2(max(256, sample_rate // 20)))))
    overlap = window * 3 // 4
    for channel in range(audio.shape[1]):
        _frequencies, _times, spectrum = signal.stft(
            audio[:, channel],
            fs=sample_rate,
            nperseg=window,
            noverlap=overlap,
            boundary="zeros",
            padded=True,
        )
        magnitude = np.abs(spectrum)
        phase = np.exp(1j * np.angle(spectrum))
        gain = np.ones_like(magnitude)
        if denoise_strength > 0:
            noise = np.percentile(magnitude, 20, axis=1, keepdims=True)
            ratio = noise * (1.5 + 3.5 * denoise_strength) / (magnitude + 1e-10)
            denoise_gain = np.clip(
                1 - denoise_strength * ratio,
                0.08 + 0.22 * (1 - denoise_strength),
                1,
            )
            gain *= ndimage.uniform_filter(denoise_gain, size=(3, 3), mode="nearest")
        if dereverb_strength > 0:
            decay = 0.88
            late = signal.lfilter(
                [1 - decay],
                [1, -decay],
                magnitude,
                axis=1,
            )
            late = np.concatenate(
                [np.zeros_like(late[:, :1]), late[:, :-1]],
                axis=1,
            )
            dereverb_gain = np.clip(
                1 - dereverb_strength * late / (magnitude + late + 1e-10),
                0.20,
                1,
            )
            gain *= ndimage.uniform_filter(dereverb_gain, size=(3, 2), mode="nearest")
        _time, restored = signal.istft(
            magnitude * gain * phase,
            fs=sample_rate,
            nperseg=window,
            noverlap=overlap,
            input_onesided=True,
        )
        if restored.shape[0] < audio.shape[0]:
            restored = np.pad(restored, (0, audio.shape[0] - restored.shape[0]))
        output[:, channel] = restored[: audio.shape[0]]
    return output


def _remove_hum(
    audio: np.ndarray,
    sample_rate: int,
    *,
    base_frequency: int | None,
    harmonics: int,
    q: float,
) -> tuple[np.ndarray, list[float]]:
    if base_frequency is None or harmonics <= 0:
        return audio, []
    output = audio.astype(np.float64, copy=True)
    frequencies = [
        float(base_frequency * harmonic)
        for harmonic in range(1, harmonics + 1)
        if base_frequency * harmonic < sample_rate * 0.48
    ]
    for frequency in frequencies:
        numerator, denominator = signal.iirnotch(frequency, q, fs=sample_rate)
        pad_length = 3 * max(len(numerator), len(denominator))
        if output.shape[0] > pad_length:
            output = signal.filtfilt(
                numerator,
                denominator,
                output,
                axis=0,
                padlen=pad_length,
            )
        else:
            output = signal.lfilter(numerator, denominator, output, axis=0)
    return output.astype(np.float32), frequencies


def _declip(
    audio: np.ndarray,
    sample_rate: int,
    *,
    threshold: float,
    max_clip_ms: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    output = audio.copy()
    repaired = np.zeros(output.shape, dtype=bool)
    skipped_run_starts = np.zeros(output.shape, dtype=bool)
    maximum_run = max(1, round(max_clip_ms / 1000 * sample_rate))
    for channel in range(output.shape[1]):
        clipped = np.abs(output[:, channel]) >= threshold
        changes = np.diff(np.pad(clipped.astype(np.int8), (1, 1)))
        starts = np.flatnonzero(changes == 1)
        ends = np.flatnonzero(changes == -1)
        for start, end in zip(starts, ends, strict=True):
            if (
                end - start > maximum_run
                or start == 0
                or end >= output.shape[0]
            ):
                skipped_run_starts[start, channel] = True
                continue
            left = start - 1
            right = end
            output[start:end, channel] = np.linspace(
                output[left, channel],
                output[right, channel],
                end - start + 2,
                dtype=np.float32,
            )[1:-1]
            repaired[start:end, channel] = True
    return output, repaired, skipped_run_starts


def _restore_array(
    audio: np.ndarray,
    sample_rate: int,
    params: dict | None,
) -> tuple[np.ndarray, dict[str, Any], np.ndarray, np.ndarray]:
    if audio.ndim != 2 or audio.shape[0] == 0 or not 1 <= audio.shape[1] <= MAX_CHANNELS:
        raise ValueError("audio must be a non-empty samples-by-1..32-channels array")
    normalized = normalize_params(params)
    restored = audio
    repaired = np.zeros(restored.shape, dtype=bool)
    skipped_run_starts = np.zeros(restored.shape, dtype=bool)
    if normalized["declip"]:
        restored, repaired, skipped_run_starts = _declip(
            restored,
            sample_rate,
            threshold=normalized["clip_threshold"],
            max_clip_ms=normalized["max_clip_ms"],
        )
    restored, hum_frequencies = _remove_hum(
        restored,
        sample_rate,
        base_frequency=normalized["hum_frequency"],
        harmonics=normalized["hum_harmonics"],
        q=normalized["hum_q"],
    )
    restored = _spectral_process(
        restored,
        sample_rate,
        denoise_strength=normalized["denoise_strength"],
        dereverb_strength=normalized["dereverb_strength"],
    )
    restored = np.nan_to_num(restored, nan=0.0, posinf=1.0, neginf=-1.0)
    return np.clip(restored, -1, 1).astype(np.float32), {
        "parameters": normalized,
        "hum_notches_hz": hum_frequencies,
        "repaired_clipped_samples": int(np.count_nonzero(repaired)),
        "unrepaired_clipped_runs": int(np.count_nonzero(skipped_run_starts)),
    }, repaired, skipped_run_starts


def restore_array(
    audio: np.ndarray,
    sample_rate: int,
    params: dict | None,
) -> tuple[np.ndarray, dict[str, Any]]:
    restored, report, _repaired, _skipped = _restore_array(
        audio,
        sample_rate,
        params,
    )
    return restored, report


class _Metrics:
    def __init__(self, clip_threshold: float):
        self.clip_threshold = clip_threshold
        self.samples = 0
        self.sum_squares = 0.0
        self.peak = 0.0
        self.clipped = 0

    def add(self, audio: np.ndarray) -> None:
        self.samples += int(audio.size)
        self.sum_squares += float(np.sum(np.square(audio.astype(np.float64))))
        self.peak = max(self.peak, float(np.max(np.abs(audio), initial=0)))
        self.clipped += int(np.count_nonzero(np.abs(audio) >= self.clip_threshold))

    def report(self) -> dict[str, float]:
        rms = math.sqrt(self.sum_squares / max(self.samples, 1))
        return {
            "peak_dbfs": round(20 * math.log10(max(self.peak, 1e-12)), 3),
            "rms_dbfs": round(20 * math.log10(max(rms, 1e-12)), 3),
            "clipped_sample_fraction": round(self.clipped / max(self.samples, 1), 8),
        }


def restore_file(
    source: Path,
    output: Path,
    params: dict | None,
) -> dict[str, Any]:
    normalized = normalize_params(params)
    with sf.SoundFile(str(source), mode="r") as reader:
        if not 1 <= reader.channels <= MAX_CHANNELS:
            raise ValueError(f"restoration supports 1-{MAX_CHANNELS} channels")
        sample_rate = int(reader.samplerate)
        channels = int(reader.channels)
        frames = int(reader.frames)
        chunk_frames = max(1, sample_rate * CHUNK_SECONDS)
        context_frames = round(sample_rate * CONTEXT_SECONDS)
        input_metrics = _Metrics(normalized["clip_threshold"])
        output_metrics = _Metrics(normalized["clip_threshold"])
        repaired_samples = 0
        skipped_clip_runs = 0
        hum_notches: set[float] = set()
        output.parent.mkdir(parents=True, exist_ok=True)
        with sf.SoundFile(
            str(output),
            mode="w",
            samplerate=sample_rate,
            channels=channels,
            format="WAV",
            subtype="PCM_24",
        ) as writer:
            for center_start in range(0, frames, chunk_frames):
                center_end = min(frames, center_start + chunk_frames)
                read_start = max(0, center_start - context_frames)
                read_end = min(frames, center_end + context_frames)
                reader.seek(read_start)
                block = reader.read(
                    read_end - read_start,
                    dtype="float32",
                    always_2d=True,
                )
                restored, block_report, repaired, skipped = _restore_array(
                    block,
                    sample_rate,
                    normalized,
                )
                relative_start = center_start - read_start
                relative_end = relative_start + center_end - center_start
                source_center = block[relative_start:relative_end]
                restored_center = restored[relative_start:relative_end]
                input_metrics.add(source_center)
                output_metrics.add(restored_center)
                writer.write(restored_center)
                repaired_samples += int(
                    np.count_nonzero(repaired[relative_start:relative_end])
                )
                skipped_clip_runs += int(
                    np.count_nonzero(skipped[relative_start:relative_end])
                )
                hum_notches.update(block_report["hum_notches_hz"])
    info = sf.info(str(output))
    if info.frames != frames:
        raise RuntimeError(
            f"restoration changed frame count from {frames} to {info.frames}"
        )
    operations = []
    if normalized["hum_harmonics"]:
        operations.append("hum_removal")
    if normalized["declip"]:
        operations.append("declipping")
    if normalized["denoise_strength"] > 0:
        operations.append("denoise")
    if normalized["dereverb_strength"] > 0:
        operations.append("dereverberation")
    return {
        "schema": "identity-media-studio.audio-restoration.v1",
        "parameters": normalized,
        "operations": operations,
        "sample_rate": sample_rate,
        "channels": channels,
        "frames": frames,
        "duration_ms": round(frames / sample_rate * 1000),
        "chunk_seconds": CHUNK_SECONDS,
        "context_seconds": CONTEXT_SECONDS,
        "input_metrics": input_metrics.report(),
        "output_metrics": output_metrics.report(),
        "hum_notches_hz": sorted(hum_notches),
        "repaired_clipped_samples": repaired_samples,
        "unrepaired_clipped_runs": skipped_clip_runs,
        "generative": False,
    }
