"""Local diarization via pyannote.audio — version-adaptive (PLAN.md §7.5).

The local stack is pinned to torch 2.6, with pyannote 3.3.x running the V2-proven
`speaker-diarization-3.1` pipeline (MIT weights,
HF-gated). When pyannote 4.x becomes co-installable, this adapter automatically
switches to the better `community-1` pipeline — no code changes.
"""

from pathlib import Path

from studio.engines.base import (
    DiarizationEngine,
    EngineStatus,
    Secrets,
    SegmentDraft,
    module_missing,
)

MODEL_V4 = "pyannote/speaker-diarization-community-1"
MODEL_V3 = "pyannote/speaker-diarization-3.1"


def _pyannote_major() -> int:
    from importlib.metadata import version

    try:
        return int(version("pyannote.audio").split(".")[0])
    except Exception:
        return 0


def _model_id() -> str:
    return MODEL_V4 if _pyannote_major() >= 4 else MODEL_V3


class PyannoteDiarization(DiarizationEngine):
    id = "pyannote-diarization"
    display_name = "pyannote (local)"
    description = (
        "Self-hosted speaker diarization on the GPU. Uses speaker-diarization-3.1 "
        "(community-1 automatically once pyannote 4.x is co-installable)."
    )
    setup = [
        "Install the extras: uv sync --extra engines",
        f"Accept the model terms at https://huggingface.co/{MODEL_V3}",
        "Accept the model terms at https://huggingface.co/pyannote/segmentation-3.0",
        "Provide an HF read token (Settings → Providers, or HF_AUTH_TOKEN/HF_TOKEN env)",
    ]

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
        segments = [
            SegmentDraft(int(turn.start * 1000), int(turn.end * 1000), str(label))
            for turn, _, label in result.itertracks(yield_label=True)
            if turn.end > turn.start
        ]
        segments.sort(key=lambda s: s.start_ms)
        return segments

    def unload(self) -> None:
        self._pipeline = None
        self._loaded_model = None
        try:
            import torch

            torch.cuda.empty_cache()
        except ImportError:
            pass
