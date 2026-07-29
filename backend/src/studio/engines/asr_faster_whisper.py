"""Local transcription: faster-whisper (MIT). Aligns words to diarized segments."""

import math
from dataclasses import replace
from pathlib import Path

from studio.engines.base import (
    RELEASE_CONFORMANCE,
    AsrEngine,
    EngineCacheStatus,
    EngineStatus,
    Secrets,
    SegmentDraft,
    WordTimingDraft,
    module_missing,
)


def _probability(value: object) -> float | None:
    try:
        return min(1.0, max(0.0, float(value)))
    except (TypeError, ValueError):
        return None


def _log_probability(value: object) -> float | None:
    try:
        return _probability(math.exp(float(value)))
    except (TypeError, ValueError):
        return None


class FasterWhisperAsr(AsrEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "faster-whisper"
    display_name = "faster-whisper (local)"
    description = "Self-hosted Whisper transcription with word timestamps; GPU-accelerated."
    setup = ["Install the extra: uv sync --extra asr"]

    cache_loaded_attribute = "_model"
    cache_identity_attribute = "_model_size"
    supports_prewarm = True

    def __init__(self) -> None:
        self._model = None
        self._model_size: str | None = None

    def status(self, secrets: Secrets) -> EngineStatus:
        if module_missing("faster_whisper"):
            return EngineStatus(False, "faster-whisper not installed", self.setup)
        return EngineStatus(True)

    @staticmethod
    def _expose_torch_cuda_dlls() -> None:
        """ctranslate2 needs cuDNN/cuBLAS at load time. On Windows, torch's cu126 wheel
        bundles those DLLs in torch/lib — expose them so whisper runs on the GPU."""
        import os
        import sys

        if sys.platform != "win32":
            return
        try:
            import torch

            lib = Path(torch.__file__).parent / "lib"
            if lib.is_dir():
                os.add_dll_directory(str(lib))
        except ImportError:
            pass

    def _load(self, model_size: str):
        if self._model is None or self._model_size != model_size:
            import torch
            from faster_whisper import WhisperModel

            if torch.cuda.is_available():
                self._expose_torch_cuda_dlls()
                try:
                    self._model = WhisperModel(model_size, device="cuda", compute_type="float16")
                except Exception:
                    # cuDNN still missing — degrade to CPU rather than failing the job.
                    self._model = WhisperModel(model_size, device="cpu", compute_type="int8")
            else:
                self._model = WhisperModel(model_size, device="cpu", compute_type="int8")
            self._model_size = model_size
        return self._model

    def transcribe(
        self, wav: Path, segments: list[SegmentDraft], params: dict, secrets: Secrets
    ) -> list[SegmentDraft]:
        model = self._load(str(params.get("model", "small")))
        language = params.get("language")
        whisper_segments, _info = model.transcribe(
            str(wav), word_timestamps=True, vad_filter=True, language=language
        )
        words: list[tuple[float, str, WordTimingDraft]] = []
        own_segments: list[SegmentDraft] = []
        for ws in whisper_segments:
            segment_start_ms = max(0, round(float(ws.start) * 1000))
            segment_end_ms = max(segment_start_ms + 1, round(float(ws.end) * 1000))
            segment_words: list[WordTimingDraft] = []
            for word in ws.words or []:
                raw_text = str(word.word)
                text = raw_text.strip()
                start_ms = max(segment_start_ms, round(float(word.start) * 1000))
                end_ms = min(segment_end_ms, round(float(word.end) * 1000))
                if not text or end_ms <= start_ms:
                    continue
                timing = WordTimingDraft(
                    text=text,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    confidence=_probability(getattr(word, "probability", None)),
                    alignment="model_timestamp",
                    engine_id=self.id,
                )
                segment_words.append(timing)
                words.append(((start_ms + end_ms) / 2000, raw_text, timing))
            own_segments.append(
                SegmentDraft(
                    segment_start_ms,
                    segment_end_ms,
                    "SPEAKER_00",
                    text=ws.text.strip(),
                    transcription_confidence=_log_probability(
                        getattr(ws, "avg_logprob", None)
                    ),
                    words=segment_words,
                )
            )

        if not segments:
            return own_segments

        # Assign each word to the diarized segment containing its midpoint (nearest on miss).
        buckets: dict[int, list[tuple[str, WordTimingDraft]]] = {
            i: [] for i in range(len(segments))
        }
        ordered = sorted(range(len(segments)), key=lambda i: segments[i].start_ms)
        for mid_s, raw_text, timing in words:
            mid_ms = mid_s * 1000
            target = None
            for i in ordered:
                if segments[i].start_ms <= mid_ms < segments[i].end_ms:
                    target = i
                    break
            if target is None and ordered:
                target = min(
                    ordered,
                    key=lambda i: min(
                        abs(segments[i].start_ms - mid_ms), abs(segments[i].end_ms - mid_ms)
                    ),
                )
            if target is not None:
                segment = segments[target]
                start_ms = max(segment.start_ms, timing.start_ms)
                end_ms = min(segment.end_ms, timing.end_ms)
                if end_ms > start_ms:
                    buckets[target].append(
                        (
                            raw_text,
                            replace(timing, start_ms=start_ms, end_ms=end_ms),
                        )
                    )
        for i, seg in enumerate(segments):
            seg.text = "".join(word for word, _timing in buckets[i]).strip() or None
            seg.words = [timing for _word, timing in buckets[i]]
            scores = [
                timing.confidence
                for _word, timing in buckets[i]
                if timing.confidence is not None
            ]
            seg.transcription_confidence = (
                sum(scores) / len(scores) if scores else None
            )
        return segments

    def prewarm(self, secrets: Secrets, params: dict) -> EngineCacheStatus:
        del secrets
        model_size = str(params.get("model", "small"))
        if model_size != "small" or set(params) - {"model"}:
            raise ValueError("faster-whisper prewarming is pinned to the evaluated small model")
        self._load(model_size)
        status = self.cache_status()
        assert status is not None
        return status

    def unload(self) -> None:
        self._model = None
        self._model_size = None
