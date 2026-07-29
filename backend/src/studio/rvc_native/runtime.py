"""Persistent native RVC model runtime shared by batch and realtime conversion."""

from __future__ import annotations

import math
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from studio.rvc_native.checkpoint import CheckpointInfo, load_checkpoint
from studio.rvc_native.config import RuntimeConfig


@dataclass(frozen=True)
class ConversionOptions:
    pitch_shift_semitones: int = 0
    index_rate: float = 0.5
    volume_envelope: float = 1.0
    protect: float = 0.5
    f0_method: str = "rmvpe"
    speaker_id: int = 0

    @classmethod
    def from_params(cls, params: dict | None) -> ConversionOptions:
        values = params or {}
        raw_pitch = values.get("pitch_shift_semitones", values.get("pitch", 0))
        if isinstance(raw_pitch, bool):
            raise ValueError("RVC pitch shift must be a whole number from -24 to 24 semitones")
        try:
            pitch = int(raw_pitch)
        except (TypeError, ValueError):
            raise ValueError(
                "RVC pitch shift must be a whole number from -24 to 24 semitones"
            ) from None
        if pitch != raw_pitch or not -24 <= pitch <= 24:
            raise ValueError("RVC pitch shift must be a whole number from -24 to 24 semitones")
        f0_method = str(values.get("f0_method", "rmvpe"))
        if f0_method != "rmvpe":
            raise ValueError("the native RVC runtime currently supports the RMVPE pitch extractor")

        def ratio(name: str, default: float) -> float:
            try:
                value = float(values.get(name, default))
            except (TypeError, ValueError):
                raise ValueError(f"{name} must be a number from 0 to 1") from None
            if not 0 <= value <= 1:
                raise ValueError(f"{name} must be a number from 0 to 1")
            return value

        speaker_id = int(values.get("speaker_id", 0))
        if speaker_id < 0:
            raise ValueError("speaker_id must be non-negative")
        return cls(
            pitch_shift_semitones=pitch,
            index_rate=ratio("index_rate", 0.5),
            volume_envelope=ratio("volume_envelope", 1.0),
            protect=ratio("protect", 0.5),
            f0_method=f0_method,
            speaker_id=speaker_id,
        )


class LoadedRvcModel:
    def __init__(
        self,
        model_path: Path,
        index_path: Path | None,
        config: RuntimeConfig,
        pitch_models: dict[str, Any],
    ):
        import torch

        from studio.rvc_native.infer.pipeline import Pipeline
        from studio.rvc_native.lib.algorithm.synthesizers import Synthesizer

        payload, info = load_checkpoint(model_path)
        self.info: CheckpointInfo = info
        self.model_path = model_path
        self.index_path = index_path
        self.config = config
        self.generator = Synthesizer(
            *info.config,
            use_f0=info.pitch_guidance,
            text_enc_hidden_dim=768 if info.version == "v2" else 256,
            vocoder=info.vocoder,
        )
        if hasattr(self.generator, "enc_q"):
            del self.generator.enc_q
        self.generator.load_state_dict(payload["weight"], strict=False)
        self.generator = self.generator.to(config.device).float().eval()
        self.pipeline = Pipeline(info.sample_rate, config, pitch_models=pitch_models)
        self.retrieval = self._load_retrieval(index_path)
        self._torch = torch

    @staticmethod
    def _load_retrieval(index_path: Path | None):
        if index_path is None:
            return None
        import faiss

        index = faiss.read_index(str(index_path))
        if index.ntotal <= 0:
            raise ValueError("RVC retrieval index contains no vectors")
        return index, index.reconstruct_n(0, index.ntotal)

    def convert(self, content_encoder, audio_16k, options: ConversionOptions):
        if options.speaker_id >= self.info.speakers:
            raise ValueError(
                f"speaker_id {options.speaker_id} is outside checkpoint range "
                f"0..{self.info.speakers - 1}"
            )
        return self.pipeline.pipeline(
            model=content_encoder,
            net_g=self.generator,
            sid=options.speaker_id,
            audio=audio_16k,
            pitch=options.pitch_shift_semitones,
            f0_method=options.f0_method,
            file_index="",
            index_rate=options.index_rate if self.retrieval is not None else 0.0,
            pitch_guidance=self.info.pitch_guidance,
            volume_envelope=options.volume_envelope,
            version=self.info.version,
            protect=options.protect,
            f0_autotune=False,
            f0_autotune_strength=1.0,
            proposed_pitch=False,
            proposed_pitch_threshold=155.0,
            retrieval=self.retrieval,
        )

    def close(self) -> None:
        del self.generator
        if self._torch.cuda.is_available():
            self._torch.cuda.empty_cache()


class NativeRvcRuntime:
    """Bounded model cache with a single shared ContentVec and RMVPE instance."""

    def __init__(self, *, max_cached_models: int = 2, config: RuntimeConfig | None = None):
        if max_cached_models < 1:
            raise ValueError("max_cached_models must be positive")
        self.config = config or RuntimeConfig.detect()
        self.max_cached_models = max_cached_models
        self._models: OrderedDict[str, LoadedRvcModel] = OrderedDict()
        self._content_encoder = None
        self._pitch_models: dict[str, Any] = {}
        self._lock = threading.RLock()
        self.model_loads = 0

    @staticmethod
    def _key(model_path: Path, index_path: Path | None) -> str:
        model = model_path.resolve()
        model_stat = model.stat()
        index = index_path.resolve() if index_path else None
        index_part = "none"
        if index is not None:
            index_stat = index.stat()
            index_part = f"{index}:{index_stat.st_size}:{index_stat.st_mtime_ns}"
        return f"{model}:{model_stat.st_size}:{model_stat.st_mtime_ns}|{index_part}"

    def _encoder(self):
        if self._content_encoder is None:
            from studio.rvc_native.lib.utils import load_embedding

            self._content_encoder = load_embedding("contentvec")
            self._content_encoder = self._content_encoder.to(self.config.device).float().eval()
        return self._content_encoder

    def acquire(self, model_path: Path, index_path: Path | None = None) -> LoadedRvcModel:
        key = self._key(model_path, index_path)
        model = self._models.pop(key, None)
        if model is None:
            model = LoadedRvcModel(model_path, index_path, self.config, self._pitch_models)
            self.model_loads += 1
        self._models[key] = model
        while len(self._models) > self.max_cached_models:
            _, evicted = self._models.popitem(last=False)
            evicted.close()
        return model

    @staticmethod
    def _resample(audio, source_rate: int, target_rate: int):
        if source_rate == target_rate:
            return audio
        from scipy.signal import resample_poly

        divisor = math.gcd(source_rate, target_rate)
        return resample_poly(audio, target_rate // divisor, source_rate // divisor).astype(
            "float32", copy=False
        )

    def convert_many(
        self,
        pairs: list[tuple[Path, Path]],
        *,
        model_path: Path,
        index_path: Path | None = None,
        params: dict | None = None,
    ) -> list[Path]:
        import numpy as np
        import soundfile as sf

        options = ConversionOptions.from_params(params)
        if not pairs:
            return []
        with self._lock:
            model = self.acquire(model_path, index_path)
            encoder = self._encoder()
            outputs = []
            for source, destination in pairs:
                audio, source_rate = sf.read(str(source), dtype="float32", always_2d=True)
                mono = audio.mean(axis=1)
                if mono.size == 0:
                    raise ValueError(f"source audio is empty: {source}")
                peak = float(np.max(np.abs(mono))) / 0.95
                if peak > 1:
                    mono = mono / peak
                audio_16k = self._resample(mono, int(source_rate), 16_000)
                converted = model.convert(encoder, audio_16k, options)
                converted = self._resample(converted, model.info.sample_rate, int(source_rate))
                if converted.shape[0] < audio.shape[0]:
                    converted = np.pad(converted, (0, audio.shape[0] - converted.shape[0]))
                else:
                    converted = converted[: audio.shape[0]]
                destination.parent.mkdir(parents=True, exist_ok=True)
                sf.write(str(destination), converted, int(source_rate), subtype="PCM_16")
                outputs.append(destination)
            return outputs

    def close(self) -> None:
        with self._lock:
            for model in self._models.values():
                model.close()
            self._models.clear()
            self._content_encoder = None
            self._pitch_models.clear()


_DEFAULT_RUNTIME: NativeRvcRuntime | None = None
_DEFAULT_LOCK = threading.Lock()


def default_runtime_cache_status() -> dict[str, int | bool | str | None]:
    """Inspect the shared runtime cache without creating or warming it."""
    with _DEFAULT_LOCK:
        runtime = _DEFAULT_RUNTIME
        if runtime is None:
            return {
                "loaded": False,
                "entries": 0,
                "capacity": 2,
                "identity": None,
            }
        with runtime._lock:
            return {
                "loaded": bool(runtime._models),
                "entries": len(runtime._models),
                "capacity": runtime.max_cached_models,
                "identity": runtime.config.device,
            }


def evict_default_runtime_cache() -> None:
    """Release the shared model cache without changing its bounded policy."""
    with _DEFAULT_LOCK:
        if _DEFAULT_RUNTIME is not None:
            _DEFAULT_RUNTIME.close()


def default_runtime() -> NativeRvcRuntime:
    global _DEFAULT_RUNTIME
    with _DEFAULT_LOCK:
        if _DEFAULT_RUNTIME is None:
            _DEFAULT_RUNTIME = NativeRvcRuntime()
        return _DEFAULT_RUNTIME
