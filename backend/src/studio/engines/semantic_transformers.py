"""Local MiniLM semantic embeddings with explicit pooling and normalization."""

from __future__ import annotations

import threading

import numpy as np

from studio.engines.base import (
    EngineCacheStatus,
    EngineStatus,
    Secrets,
    SemanticEmbeddingEngine,
    module_missing,
)


class MiniLmSemanticEmbedding(SemanticEmbeddingEngine):
    id = "minilm-semantic-384"
    display_name = "Local MiniLM semantic search"
    local = True
    version = "all-MiniLM-L6-v2:mean-pool-v1:384"
    description = (
        "Local sentence-level semantic retrieval using all-MiniLM-L6-v2 with "
        "attention-mask mean pooling and L2 normalization."
    )
    setup = [
        "Install the Studio engines extra (torch and transformers)",
        "Allow the worker to download sentence-transformers/all-MiniLM-L6-v2 or prewarm its cache",
    ]
    limitations = [
        "Text-only retrieval; visual meaning depends on evaluated captions/descriptions",
        "The operator must evaluate and promote the exact cached model revision",
    ]
    source = "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2"
    license = "Apache-2.0"
    hardware = {"cpu": True, "gpu_optional": True}
    release_evaluation = None
    _model_id = "sentence-transformers/all-MiniLM-L6-v2"
    _model_revision = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"

    cache_loaded_attribute = "_model"
    cache_identity_attribute = "_model_id"
    supports_prewarm = True

    def __init__(self) -> None:
        self._tokenizer = None
        self._model = None
        self._lock = threading.Lock()

    def status(self, secrets: Secrets) -> EngineStatus:
        del secrets
        missing = [
            name for name in ("torch", "transformers") if module_missing(name)
        ]
        if missing:
            return EngineStatus(
                available=False,
                reason=f"missing optional packages: {', '.join(missing)}",
                guidance=self.setup,
            )
        return EngineStatus(available=True)

    def _load(self, secrets: Secrets):
        if self._model is not None and self._tokenizer is not None:
            return self._tokenizer, self._model
        with self._lock:
            if self._model is not None and self._tokenizer is not None:
                return self._tokenizer, self._model
            from transformers import AutoModel, AutoTokenizer

            token = secrets.get("hf_token")
            self._tokenizer = AutoTokenizer.from_pretrained(
                self._model_id,
                revision=self._model_revision,
                token=token,
                trust_remote_code=False,
            )
            self._model = AutoModel.from_pretrained(
                self._model_id,
                revision=self._model_revision,
                token=token,
                trust_remote_code=False,
            )
            self._model.eval()
        return self._tokenizer, self._model

    def embed_texts(
        self,
        texts: list[str],
        params: dict,
        secrets: Secrets,
    ) -> np.ndarray:
        del params
        if not texts or len(texts) > self.maximum_batch_size:
            raise ValueError("semantic embedding batch must contain 1-128 texts")
        import torch
        import torch.nn.functional as functional

        tokenizer, model = self._load(secrets)
        encoded = tokenizer(
            texts,
            padding=True,
            truncation=True,
            max_length=256,
            return_tensors="pt",
        )
        with torch.inference_mode():
            output = model(**encoded).last_hidden_state
            mask = encoded["attention_mask"].unsqueeze(-1).to(output.dtype)
            pooled = (output * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1e-9)
            normalized = functional.normalize(pooled, p=2, dim=1)
        return normalized.detach().cpu().numpy().astype(np.float32, copy=False)

    def prewarm(self, secrets: Secrets, params: dict) -> EngineCacheStatus:
        if params:
            raise ValueError("MiniLM prewarming does not accept runtime parameters")
        self._load(secrets)
        status = self.cache_status()
        assert status is not None
        return status

    def unload(self) -> None:
        with self._lock:
            self._tokenizer = None
            self._model = None
