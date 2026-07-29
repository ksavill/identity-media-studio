"""Speaker embeddings: WeSpeaker ResNet34-LM via pyannote wrapper (PLAN.md §7.5).

CC-BY-4.0, NOT gated — works without accepting terms; an HF token is still used if
present (helps with rate limits). 256-dim, matching EMBEDDING_DIM.
"""

from pathlib import Path

import numpy as np

from studio.engines.base import (
    RELEASE_CONFORMANCE,
    EmbeddingEngine,
    EngineCacheStatus,
    EngineStatus,
    Secrets,
    module_missing,
)

MODEL_ID = "pyannote/wespeaker-voxceleb-resnet34-LM"
MODEL_REVISION = "837717ddb9ff5507820346191109dc79c958d614"
MIN_SPAN_MS = 500  # embeddings on sub-0.5s spans are noise (V2 had the same floor)


class WeSpeakerEmbedding(EmbeddingEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "wespeaker-resnet34-lm"
    display_name = "WeSpeaker ResNet34-LM (local)"
    description = "Cross-file speaker matching embeddings. ~0.7% EER; ungated download."
    setup = ["Install the extra: uv sync --extra diarization"]

    cache_loaded_attribute = "_inference"
    cache_identity_attribute = "id"
    supports_prewarm = True

    def __init__(self) -> None:
        self._inference = None

    def status(self, secrets: Secrets) -> EngineStatus:
        if module_missing("pyannote.audio"):
            return EngineStatus(False, "pyannote.audio not installed", self.setup)
        return EngineStatus(True)

    def _load(self, token: str | None):
        if self._inference is None:
            from studio.engines._hf_compat import ensure_hf_hub_compat

            ensure_hf_hub_compat()
            import torch
            from pyannote.audio import Inference, Model

            try:
                model = Model.from_pretrained(
                    f"{MODEL_ID}@{MODEL_REVISION}",
                    token=token,
                )
            except TypeError:  # pyannote 3.x kwarg name
                model = Model.from_pretrained(
                    f"{MODEL_ID}@{MODEL_REVISION}",
                    use_auth_token=token,
                )
            inference = Inference(model, window="whole")
            if torch.cuda.is_available():
                inference.to(torch.device("cuda"))
            self._inference = inference
        return self._inference

    def embed_spans(
        self, wav: Path, spans_ms: list[tuple[int, int]], params: dict, secrets: Secrets
    ) -> np.ndarray | None:
        from pyannote.core import Segment

        inference = self._load(secrets.get("hf_token"))
        vectors = []
        for start_ms, end_ms in spans_ms:
            if end_ms - start_ms < MIN_SPAN_MS:
                continue
            emb = inference.crop(str(wav), Segment(start_ms / 1000, end_ms / 1000))
            vectors.append(np.asarray(emb, dtype=np.float32).reshape(-1))
        if not vectors:
            return None
        mean = np.mean(np.stack(vectors), axis=0)
        norm = float(np.linalg.norm(mean))
        return mean / norm if norm > 0 else None

    def prewarm(self, secrets: Secrets, params: dict) -> EngineCacheStatus:
        if params:
            raise ValueError("WeSpeaker prewarming does not accept runtime parameters")
        self._load(secrets.get("hf_token"))
        status = self.cache_status()
        assert status is not None
        return status

    def unload(self) -> None:
        self._inference = None
