"""Hosted semantic-search embeddings through OpenAI's narrow embeddings API."""

from __future__ import annotations

import httpx
import numpy as np

from studio.engines.base import EngineStatus, Secrets, SemanticEmbeddingEngine


class OpenAiSemanticEmbedding(SemanticEmbeddingEngine):
    id = "openai-text-embedding-3-small"
    display_name = "OpenAI text-embedding-3-small"
    local = False
    version = "text-embedding-3-small:384"
    description = (
        "Hosted 384-dimensional semantic retrieval embeddings. Source text leaves "
        "the deployment only when an evaluated provider and routing policy "
        "decision, and explicit external-processing choice permit it."
    )
    setup = ["Add an OpenAI API key in Settings -> Providers"]
    limitations = [
        "Hosted processing; project policy must permit external processing",
        "Text-only retrieval embeddings; no image pixels are uploaded",
    ]
    source = "https://platform.openai.com/docs/api-reference/embeddings"
    license = "OpenAI service terms"
    data_locations = ["external"]
    release_evaluation = None

    def status(self, secrets: Secrets) -> EngineStatus:
        if not secrets.get("openai_api_key"):
            return EngineStatus(
                available=False,
                reason="OpenAI API key is not configured",
                guidance=self.setup,
            )
        return EngineStatus(available=True)

    def embed_texts(
        self,
        texts: list[str],
        params: dict,
        secrets: Secrets,
    ) -> np.ndarray:
        del params
        api_key = secrets.get("openai_api_key")
        if not api_key:
            raise RuntimeError("OpenAI API key is not configured")
        if not texts or len(texts) > self.maximum_batch_size:
            raise ValueError("semantic embedding batch must contain 1-128 texts")
        response = httpx.post(
            "https://api.openai.com/v1/embeddings",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": "text-embedding-3-small",
                "input": texts,
                "dimensions": self.dimension,
                "encoding_format": "float",
            },
            timeout=60,
        )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = response.text[:500]
            raise RuntimeError(
                f"OpenAI embedding request failed ({response.status_code}): {detail}"
            ) from exc
        payload = response.json()
        rows = sorted(payload.get("data") or [], key=lambda row: int(row.get("index", -1)))
        if len(rows) != len(texts):
            raise RuntimeError("OpenAI returned an incomplete embedding batch")
        return np.asarray([row.get("embedding") for row in rows], dtype=np.float32)
