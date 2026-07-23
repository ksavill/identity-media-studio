"""Local transcription: faster-whisper (MIT). Aligns words to diarized segments."""

from pathlib import Path

from studio.engines.base import (
    AsrEngine,
    EngineStatus,
    Secrets,
    SegmentDraft,
    module_missing,
)


class FasterWhisperAsr(AsrEngine):
    id = "faster-whisper"
    display_name = "faster-whisper (local)"
    description = "Self-hosted Whisper transcription with word timestamps; GPU-accelerated."
    setup = ["Install the extra: uv sync --extra asr"]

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
        words: list[tuple[float, str]] = []  # (midpoint_s, word)
        own_segments: list[SegmentDraft] = []
        for ws in whisper_segments:
            own_segments.append(
                SegmentDraft(int(ws.start * 1000), int(ws.end * 1000), "SPEAKER_00", text=ws.text.strip())
            )
            for w in ws.words or []:
                words.append(((w.start + w.end) / 2, w.word))

        if not segments:
            return own_segments

        # Assign each word to the diarized segment containing its midpoint (nearest on miss).
        buckets: dict[int, list[str]] = {i: [] for i in range(len(segments))}
        ordered = sorted(range(len(segments)), key=lambda i: segments[i].start_ms)
        for mid_s, word in words:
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
                buckets[target].append(word)
        for i, seg in enumerate(segments):
            seg.text = "".join(buckets[i]).strip() or None
        return segments

    def unload(self) -> None:
        self._model = None
        self._model_size = None
