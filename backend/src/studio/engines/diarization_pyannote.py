"""Local diarization via pyannote.audio — version-adaptive (PLAN.md §7.5).

The local stack is pinned to torch 2.6, with pyannote 3.3.x running the V2-proven
`speaker-diarization-3.1` pipeline (MIT weights,
HF-gated). When pyannote 4.x becomes co-installable, this adapter automatically
switches to the better `community-1` pipeline — no code changes.
"""

from pathlib import Path

from studio.engines.base import (
    RELEASE_CONFORMANCE,
    DiarizationEngine,
    EngineCacheStatus,
    EngineStatus,
    Secrets,
    SegmentDraft,
    module_missing,
)

MODEL_V4 = "pyannote/speaker-diarization-community-1"
MODEL_V3 = "pyannote/speaker-diarization-3.1"
MODEL_V4_REVISION = "3533c8cf8e369892e6b79ff1bf80f7b0286a54ee"
MODEL_V3_REVISION = "84fd25912480287da0247647c3d2b4853cb3ee5d"


def _pyannote_major() -> int:
    from importlib.metadata import version

    try:
        return int(version("pyannote.audio").split(".")[0])
    except Exception:
        return 0


def _model_id() -> str:
    if _pyannote_major() >= 4:
        return f"{MODEL_V4}@{MODEL_V4_REVISION}"
    return f"{MODEL_V3}@{MODEL_V3_REVISION}"


def _segments_from_output(result) -> list[SegmentDraft]:
    """Use regular (overlap-preserving) output across pyannote 3.x and 4.x."""
    annotation = getattr(result, "speaker_diarization", result)
    if hasattr(annotation, "itertracks"):
        rows = (
            (turn, label)
            for turn, _, label in annotation.itertracks(yield_label=True)
        )
    else:
        rows = iter(annotation)
    segments = [
        SegmentDraft(
            round(turn.start * 1000),
            round(turn.end * 1000),
            str(label),
        )
        for turn, label in rows
        if turn.end > turn.start
    ]
    segments.sort(
        key=lambda segment: (
            segment.start_ms,
            segment.end_ms,
            segment.speaker_label,
        )
    )
    return segments


class PyannoteDiarization(DiarizationEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "pyannote-diarization"
    display_name = "pyannote (local)"
    description = (
        "Self-hosted, overlap-preserving speaker diarization on the GPU. Uses "
        "speaker-diarization-3.1 (community-1 automatically once pyannote 4.x "
        "is co-installable)."
    )
    setup = [
        "Install the extras: uv sync --extra engines",
        f"Accept the model terms at https://huggingface.co/{MODEL_V3}",
        "Accept the model terms at https://huggingface.co/pyannote/segmentation-3.0",
        "Provide an HF read token (Settings → Providers, or HF_AUTH_TOKEN/HF_TOKEN env)",
    ]

    cache_loaded_attribute = "_pipeline"
    cache_identity_attribute = "_loaded_model"
    supports_prewarm = True

    def __init__(self) -> None:
        self._pipeline = None
        self._loaded_model: str | None = None

    def status(self, secrets: Secrets) -> EngineStatus:
        if module_missing("pyannote.audio"):
            return EngineStatus(False, "pyannote.audio not installed", self.setup)
        if not secrets.get("hf_token"):
            return EngineStatus(False, "Hugging Face token not configured", self.setup[1:])
        return EngineStatus(True)

    def _load(self, token: str):
        model_id = _model_id()
        if self._pipeline is None or self._loaded_model != model_id:
            from studio.engines._hf_compat import ensure_hf_hub_compat

            ensure_hf_hub_compat()
            import torch
            from pyannote.audio import Pipeline

            try:
                pipeline = Pipeline.from_pretrained(model_id, token=token)
            except TypeError:  # pyannote 3.x kwarg name
                pipeline = Pipeline.from_pretrained(model_id, use_auth_token=token)
            if pipeline is None:
                raise RuntimeError(
                    f"could not load {model_id} — has this HF token accepted the model terms? "
                    f"({', '.join(self.setup[1:3])})"
                )
            if torch.cuda.is_available():
                pipeline.to(torch.device("cuda"))
            self._pipeline = pipeline
            self._loaded_model = model_id
        return self._pipeline

    def diarize(self, wav: Path, params: dict, secrets: Secrets) -> list[SegmentDraft]:
        token = secrets.get("hf_token")
        if not token:
            raise RuntimeError("Hugging Face token required for pyannote diarization")
        pipeline = self._load(token)
        kwargs = {}
        if params.get("num_speakers"):
            kwargs["num_speakers"] = int(params["num_speakers"])
        result = pipeline(str(wav), **kwargs)
        return _segments_from_output(result)

    def prewarm(self, secrets: Secrets, params: dict) -> EngineCacheStatus:
        if params:
            raise ValueError("pyannote prewarming does not accept runtime parameters")
        token = secrets.get("hf_token")
        if not token:
            raise RuntimeError("Hugging Face token required for pyannote prewarming")
        self._load(token)
        status = self.cache_status()
        assert status is not None
        return status

    def unload(self) -> None:
        self._pipeline = None
        self._loaded_model = None
        try:
            import torch

            torch.cuda.empty_cache()
        except ImportError:
            pass
