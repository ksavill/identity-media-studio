"""Optional acoustic forced alignment through torchaudio's MMS_FA bundle."""

import re
import unicodedata
from pathlib import Path

import numpy as np
import soundfile as sf

from studio.engines.base import (
    RELEASE_CONFORMANCE,
    AlignmentEngine,
    EngineStatus,
    Secrets,
    SegmentDraft,
    module_missing,
)
from studio.services.word_alignment import word_timings_from_aligned_word_spans

MAX_ALIGNMENT_SEGMENTS = 1_000
MAX_ALIGNMENT_SEGMENT_MS = 120_000


def _alignment_input(
    text: str,
    dictionary: dict[str, int],
) -> tuple[list[str], list[str]]:
    originals = re.findall(r"\S+", text)
    normalized = []
    retained_originals = []
    for original in originals:
        value = unicodedata.normalize("NFKD", original)
        value = "".join(char for char in value if not unicodedata.combining(char))
        lower = "".join(char for char in value.lower() if char in dictionary and char != "|")
        upper = "".join(char for char in value.upper() if char in dictionary and char != "|")
        token = lower if len(lower) >= len(upper) else upper
        if token:
            retained_originals.append(original)
            normalized.append(token)
    return retained_originals, normalized


class MmsForcedAlignment(AlignmentEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "torchaudio-mms-forced-alignment"
    display_name = "MMS acoustic forced alignment (local)"
    description = (
        "Self-hosted English acoustic alignment of transcript words through "
        "torchaudio's MMS_FA bundle."
    )
    setup = ["Install the full engine extra: uv sync --extra engines"]

    cache_loaded_attribute = "_model"
    cache_identity_attribute = "_device"

    def __init__(self) -> None:
        self._bundle = None
        self._model = None
        self._device = None

    def status(self, secrets: Secrets) -> EngineStatus:
        if module_missing("torch") or module_missing("torchaudio"):
            return EngineStatus(False, "torch/torchaudio is not installed", self.setup)
        try:
            import torchaudio

            if not hasattr(torchaudio.pipelines, "MMS_FA"):
                return EngineStatus(
                    False,
                    "this torchaudio build does not expose MMS_FA",
                    self.setup,
                )
        except (ImportError, OSError) as exc:
            return EngineStatus(False, f"torchaudio could not load: {exc}", self.setup)
        return EngineStatus(True)

    def _load(self, requested_device: str):
        import torch
        import torchaudio

        device = (
            "cuda"
            if requested_device == "auto" and torch.cuda.is_available()
            else "cpu"
            if requested_device == "auto"
            else requested_device
        )
        if self._model is None or self._device != device:
            bundle = torchaudio.pipelines.MMS_FA
            model = bundle.get_model().to(device)
            model.eval()
            self._bundle = bundle
            self._model = model
            self._device = device
        return self._bundle, self._model, self._device

    def align(
        self,
        wav: Path,
        segments: list[SegmentDraft],
        params: dict,
        secrets: Secrets,
    ) -> list[SegmentDraft]:
        del secrets
        if len(segments) > MAX_ALIGNMENT_SEGMENTS:
            raise RuntimeError(
                f"forced alignment is capped at {MAX_ALIGNMENT_SEGMENTS} segments per job"
            )
        language = str(params.get("alignment_language") or params.get("language") or "en")
        if language.lower().split("-", 1)[0] != "en":
            raise RuntimeError("the torchaudio MMS forced-alignment adapter supports English")

        import torch
        import torchaudio

        bundle, model, device = self._load(str(params.get("alignment_device", "auto")))
        data, source_rate = sf.read(str(wav), dtype="float32", always_2d=True)
        mono = np.asarray(data.mean(axis=1), dtype=np.float32)
        dictionary = bundle.get_dict()
        tokenizer = bundle.get_tokenizer()
        aligner = bundle.get_aligner()

        for segment in segments:
            if not (segment.text or "").strip():
                segment.words = []
                continue
            if segment.end_ms - segment.start_ms > MAX_ALIGNMENT_SEGMENT_MS:
                raise RuntimeError(
                    "one transcript segment exceeds the 120-second forced-alignment limit"
                )
            originals, normalized_words = _alignment_input(
                segment.text or "",
                dictionary,
            )
            if not normalized_words or not originals:
                segment.words = []
                continue
            start_sample = max(0, round(segment.start_ms * source_rate / 1000))
            end_sample = min(len(mono), round(segment.end_ms * source_rate / 1000))
            if end_sample <= start_sample:
                raise RuntimeError("forced-alignment segment has no source audio")
            waveform = torch.from_numpy(mono[start_sample:end_sample]).unsqueeze(0)
            if source_rate != bundle.sample_rate:
                waveform = torchaudio.functional.resample(
                    waveform,
                    source_rate,
                    bundle.sample_rate,
                )
            waveform = waveform.to(device)
            with torch.inference_mode():
                emission, _ = model(waveform)
            token_ids = tokenizer(normalized_words)
            word_spans = aligner(emission[0], token_ids)
            segment.words = word_timings_from_aligned_word_spans(
                original_words=originals,
                word_spans=word_spans,
                emission_frames=emission.shape[1],
                segment_start_ms=segment.start_ms,
                segment_end_ms=segment.end_ms,
                engine_id=self.id,
            )
        return segments

    def unload(self) -> None:
        self._bundle = None
        self._model = None
        self._device = None
