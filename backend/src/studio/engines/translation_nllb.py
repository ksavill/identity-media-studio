"""Optional local NLLB-200 transcript translation adapter."""

import re

from studio.engines.base import (
    RELEASE_CONFORMANCE,
    EngineCacheStatus,
    EngineStatus,
    Secrets,
    TranscriptTranslationEngine,
    TranslationDraft,
    module_missing,
)
from studio.services import transcript_translation

_MAX_CHARS = 800


def _bounded_chunks(text: str, maximum: int = _MAX_CHARS) -> list[str]:
    value = " ".join(text.split())
    if len(value) <= maximum:
        return [value]
    chunks: list[str] = []
    remaining = value
    while len(remaining) > maximum:
        boundary = max(
            remaining.rfind(mark, 0, maximum + 1)
            for mark in (". ", "! ", "? ", "; ", ", ", " ")
        )
        if boundary < maximum // 3:
            boundary = maximum
        else:
            boundary += 1
        chunks.append(remaining[:boundary].strip())
        remaining = remaining[boundary:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


class NllbTranscriptTranslation(TranscriptTranslationEngine):
    id = "nllb-200-distilled-600m"
    display_name = "NLLB-200 distilled 600M"
    description = "Local multilingual segment-preserving transcript translation"
    version = "facebook/nllb-200-distilled-600M"
    model_revision = "f8d333a098d19b4fd9a8b18f94170487ad3f821d"
    local = True
    release_evaluation = RELEASE_CONFORMANCE
    setup = [
        "Install the translation extra: uv sync --extra translation",
        "Allow first-use Hugging Face model download or pre-populate its cache.",
    ]

    cache_loaded_attribute = "_model"
    cache_identity_attribute = "version"
    supports_prewarm = True

    def __init__(self) -> None:
        self._model = None
        self._tokenizer = None
        self._device = None

    def status(self, secrets: Secrets) -> EngineStatus:
        del secrets
        missing = [
            package
            for package in ("torch", "transformers", "sentencepiece")
            if module_missing(package)
        ]
        if missing:
            return EngineStatus(
                False,
                f"Missing translation dependencies: {', '.join(missing)}",
                list(self.setup),
            )
        return EngineStatus(True)

    def _load(self):
        if self._model is not None:
            return self._model, self._tokenizer, self._device
        import torch
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained(
            self.version,
            revision=self.model_revision,
            trust_remote_code=False,
        )
        model = AutoModelForSeq2SeqLM.from_pretrained(
            self.version,
            revision=self.model_revision,
            trust_remote_code=False,
        )
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        model.to(device)
        model.eval()
        self._model = model
        self._tokenizer = tokenizer
        self._device = device
        return model, tokenizer, device

    def translate(
        self,
        units: list[dict],
        params: dict,
        secrets: Secrets,
    ) -> list[TranslationDraft]:
        del secrets
        model, tokenizer, device = self._load()
        source_code = transcript_translation.provider_language_code(
            params["source_language"]
        )
        target_code = transcript_translation.provider_language_code(
            params["target_language"]
        )
        tokenizer.src_lang = source_code
        target_token = tokenizer.convert_tokens_to_ids(target_code)
        if not isinstance(target_token, int) or target_token < 0:
            raise RuntimeError(f"NLLB tokenizer does not support target {target_code}")
        results: list[TranslationDraft] = []
        for unit in units:
            translated_chunks: list[str] = []
            chunks = _bounded_chunks(str(unit["text"]))
            for chunk in chunks:
                encoded = tokenizer(
                    chunk,
                    return_tensors="pt",
                    truncation=True,
                    max_length=512,
                )
                encoded = {key: value.to(device) for key, value in encoded.items()}
                generated = model.generate(
                    **encoded,
                    forced_bos_token_id=target_token,
                    max_new_tokens=512,
                    num_beams=4,
                )
                translated = tokenizer.batch_decode(
                    generated,
                    skip_special_tokens=True,
                )[0].strip()
                if not translated:
                    raise RuntimeError("NLLB returned an empty translation")
                translated_chunks.append(translated)
            results.append(
                TranslationDraft(
                    segment_id=str(unit["segment_id"]),
                    text=re.sub(r"\s+", " ", " ".join(translated_chunks)).strip(),
                    confidence=None,
                    attributes={
                        "model_id": self.version,
                        "source_language_code": source_code,
                        "target_language_code": target_code,
                        "source_chunk_count": len(chunks),
                    },
                )
            )
        return results

    def prewarm(self, secrets: Secrets, params: dict) -> EngineCacheStatus:
        del secrets
        if params:
            raise ValueError("NLLB prewarming does not accept runtime parameters")
        self._load()
        status = self.cache_status()
        assert status is not None
        return status

    def unload(self) -> None:
        self._model = None
        self._tokenizer = None
        self._device = None
