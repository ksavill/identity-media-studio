"""AudioSet AST adapter with deterministic silence evidence and label normalization."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf

from studio.engines.base import (
    RELEASE_CONFORMANCE,
    AudioEventDraft,
    AudioEventEngine,
    EngineCacheStatus,
    EngineStatus,
    Secrets,
    module_missing,
)
from studio.services import audio_events


def _category(label: str) -> str:
    value = label.casefold()
    if any(word in value for word in ("applause", "clapping", "cheering")):
        return "applause"
    if any(word in value for word in ("laughter", "giggle", "chuckle")):
        return "laughter"
    if any(
        word in value
        for word in (
            "music",
            "singing",
            "song",
            "musical instrument",
            "orchestra",
            "guitar",
            "piano",
            "drum",
        )
    ):
        return "music"
    if any(word in value for word in ("speech", "conversation", "narration")):
        return "speech"
    if "silence" in value:
        return "silence"
    if any(word in value for word in ("vehicle", "car", "engine", "aircraft", "train")):
        return "vehicle"
    if any(word in value for word in ("animal", "dog", "cat", "bird")):
        return "animal"
    if any(word in value for word in ("noise", "static", "wind", "bang", "alarm")):
        return "noise"
    return "other"


def _silence_events(
    source: sf.SoundFile,
    *,
    threshold_dbfs: float,
    minimum_ms: int,
) -> list[AudioEventDraft]:
    frame_ms = 100
    frame_size = max(1, round(source.samplerate * frame_ms / 1000))
    minimum_frames = max(1, round(minimum_ms / frame_ms))
    source.seek(0)
    flags = []
    while True:
        block = source.read(frame_size, dtype="float32", always_2d=True)
        if not block.size:
            break
        rms = float(np.sqrt(np.mean(np.square(block.astype(np.float64)))))
        dbfs = 20 * np.log10(max(rms, 1e-12))
        flags.append(dbfs <= threshold_dbfs)
    events = []
    start = None
    for index, silent in enumerate([*flags, False]):
        if silent and start is None:
            start = index
        elif not silent and start is not None:
            if index - start >= minimum_frames:
                events.append(
                    AudioEventDraft(
                        start_ms=start * frame_ms,
                        end_ms=min(index * frame_ms, round(source.frames / source.samplerate * 1000)),
                        category="silence",
                        label="Silence",
                        confidence=1.0,
                        attributes={
                            "method": "rms_threshold",
                            "threshold_dbfs": threshold_dbfs,
                        },
                    )
                )
            start = None
    return events


class AstAudioEvents(AudioEventEngine):
    id = "ast-audioset-events"
    display_name = "AudioSet AST event detection"
    version = "1"
    description = (
        "Sliding-window music, applause, speech, laughter, noise, animal, vehicle, "
        "and other sound detection plus deterministic silence regions."
    )
    release_evaluation = RELEASE_CONFORMANCE
    setup = [
        "Install the engines extra: uv sync --extra engines",
        "Allow first-use download of MIT/ast-finetuned-audioset-10-10-0.4593.",
    ]
    limitations = [
        "Overlapping labels are retained and require human interpretation.",
        "AudioSet windows are coarse evidence, not sample-accurate boundaries.",
    ]
    _model = None
    _extractor = None
    _device = None
    cache_loaded_attribute = "_model"
    supports_prewarm = True

    def status(self, secrets: Secrets) -> EngineStatus:
        del secrets
        missing = [
            module for module in ("torch", "transformers") if module_missing(module)
        ]
        if missing:
            return EngineStatus(
                False,
                f"missing optional packages: {', '.join(missing)}",
                self.setup,
            )
        return EngineStatus(True)

    def _load(self):
        if self._model is not None:
            return self._extractor, self._model, self._device
        import torch
        from transformers import ASTFeatureExtractor, ASTForAudioClassification

        model_id = "MIT/ast-finetuned-audioset-10-10-0.4593"
        revision = "f826b80d28226b62986cc218e5cec390b1096902"
        self._extractor = ASTFeatureExtractor.from_pretrained(
            model_id,
            revision=revision,
        )
        self._model = ASTForAudioClassification.from_pretrained(
            model_id,
            revision=revision,
            trust_remote_code=False,
        )
        self._device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self._model.to(self._device).eval()
        return self._extractor, self._model, self._device

    def detect_events(
        self,
        source_wav: Path,
        params: dict,
        secrets: Secrets,
    ) -> list[AudioEventDraft]:
        del secrets
        import torch

        threshold = float(params.get("confidence_threshold", 0.35))
        if not 0.05 <= threshold <= 0.95:
            raise ValueError("audio event confidence threshold must be between 0.05 and 0.95")
        window_seconds = int(params.get("window_seconds", 10))
        hop_seconds = int(params.get("hop_seconds", 5))
        if not 2 <= window_seconds <= 30 or not 1 <= hop_seconds <= window_seconds:
            raise ValueError("audio event windows must be 2-30s with a valid hop")
        silence_dbfs = float(params.get("silence_dbfs", -50))
        minimum_silence_ms = int(params.get("minimum_silence_ms", 1000))
        if not -100 <= silence_dbfs <= -5:
            raise ValueError("silence threshold must be between -100 and -5 dBFS")
        if not 100 <= minimum_silence_ms <= 60_000:
            raise ValueError("minimum silence must be between 100 and 60000 ms")
        extractor, model, device = self._load()
        events = []
        with sf.SoundFile(str(source_wav)) as source:
            if source.samplerate != 16_000:
                raise ValueError("AudioSet AST requires a 16 kHz analysis proxy")
            duration_ms = round(source.frames / source.samplerate * 1000)
            events.extend(
                _silence_events(
                    source,
                    threshold_dbfs=silence_dbfs,
                    minimum_ms=minimum_silence_ms,
                )
            )
            window_frames = source.samplerate * window_seconds
            hop_frames = source.samplerate * hop_seconds
            for start in range(0, source.frames, hop_frames):
                source.seek(start)
                audio = source.read(window_frames, dtype="float32", always_2d=True)
                if audio.shape[0] < source.samplerate:
                    break
                mono = audio.mean(axis=1)
                inputs = extractor(
                    mono,
                    sampling_rate=source.samplerate,
                    return_tensors="pt",
                )
                inputs = {key: value.to(device) for key, value in inputs.items()}
                with torch.inference_mode():
                    scores = torch.sigmoid(model(**inputs).logits)[0].cpu().numpy()
                top = np.argsort(scores)[-8:][::-1]
                for label_index in top:
                    confidence = float(scores[label_index])
                    if confidence < threshold:
                        continue
                    label = str(model.config.id2label[int(label_index)])
                    events.append(
                        AudioEventDraft(
                            start_ms=round(start / source.samplerate * 1000),
                            end_ms=min(
                                duration_ms,
                                round((start + audio.shape[0]) / source.samplerate * 1000),
                            ),
                            category=_category(label),
                            label=label,
                            confidence=confidence,
                            attributes={
                                "model_label_id": int(label_index),
                                "window_seconds": window_seconds,
                                "hop_seconds": hop_seconds,
                            },
                        )
                    )
        return audio_events.normalize_events(events, duration_ms=duration_ms)

    def prewarm(self, secrets: Secrets, params: dict) -> EngineCacheStatus:
        del secrets
        if params:
            raise ValueError("AST prewarming does not accept runtime parameters")
        self._load()
        status = self.cache_status()
        assert status is not None
        return status

    def unload(self) -> None:
        self._model = None
        self._extractor = None
        self._device = None
        try:
            import torch

            torch.cuda.empty_cache()
        except ImportError:
            pass
