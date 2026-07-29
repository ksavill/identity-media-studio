"""Vocal separation: Mel-Band RoFormer via the `audio-separator` package (PLAN.md §7.5).

The model filename is EXPLICITLY pinned — audio-separator's own default checkpoint
(viperx BS-RoFormer) has no stated weight license; the Kim Mel-Band vocal model is MIT.
Run `audio-separator --list_models` after installing the extra to browse alternatives.
"""

from pathlib import Path

from studio.core.config import get_settings
from studio.engines.base import (
    RELEASE_CONFORMANCE,
    EngineStatus,
    Secrets,
    SeparationEngine,
    module_missing,
)

# Kim Mel-Band RoFormer vocal model (MIT). Overridable via job params {"model_filename": ...}.
DEFAULT_MODEL_FILENAME = "vocals_mel_band_roformer.ckpt"


class RoformerSeparation(SeparationEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "melband-roformer"
    display_name = "Mel-Band RoFormer (local)"
    description = "Vocal/instrumental separation, near-SOTA vocals; GPU-accelerated."
    setup = [
        "Install the extra: uv sync --extra separation",
        "First run downloads the pinned MIT checkpoint (Kim Mel-Band RoFormer)",
        "To change models: audio-separator --list_models (check weight licenses!)",
    ]

    cache_loaded_attribute = "_separator"
    cache_identity_attribute = "_loaded_model"

    def __init__(self) -> None:
        self._separator = None
        self._loaded_model: str | None = None

    def status(self, secrets: Secrets) -> EngineStatus:
        if module_missing("audio_separator"):
            return EngineStatus(False, "audio-separator not installed", self.setup)
        return EngineStatus(True)

    # RoFormer models process ~11s chunks; shorter inputs crash audio-separator 0.30
    # with a tensor-size mismatch. Pad to a safe floor, then trim stems back.
    MIN_INPUT_SECONDS = 12.0

    def separate(self, wav: Path, out_dir: Path, params: dict, secrets: Secrets) -> dict[str, Path]:
        import soundfile as sf
        from audio_separator.separator import Separator

        model_filename = str(params.get("model_filename", DEFAULT_MODEL_FILENAME))
        model_dir = Path(get_settings().data_dir) / "models" / "audio-separator"
        model_dir.mkdir(parents=True, exist_ok=True)

        data, sr = sf.read(str(wav), dtype="float32", always_2d=True)
        orig_frames = data.shape[0]
        input_path = wav
        min_frames = int(self.MIN_INPUT_SECONDS * sr)
        if orig_frames < min_frames:
            import numpy as np

            padded = np.zeros((min_frames, data.shape[1]), dtype=np.float32)
            padded[:orig_frames] = data
            input_path = out_dir / "input_padded.wav"
            sf.write(str(input_path), padded, sr, subtype="PCM_16")

        separator = Separator(output_dir=str(out_dir), model_file_dir=str(model_dir))
        separator.load_model(model_filename=model_filename)
        self._separator, self._loaded_model = separator, model_filename
        outputs = separator.separate(str(input_path))

        # Outputs are named "<input>_(<stem>)_<model>.wav" — classify by the stem TAG,
        # not the whole name (the model name itself contains "vocals").
        vocals = instrumental = None
        for name in outputs:
            path = Path(name)
            if not path.is_absolute():
                path = out_dir / path
            lowered = path.name.lower()
            if "(vocals)" in lowered or "(vocal)" in lowered:
                vocals = path
            elif any(
                tag in lowered
                for tag in ("(other)", "(instrumental)", "(accompaniment)", "(no vocals)")
            ):
                instrumental = path
        if vocals is None and instrumental is not None and len(outputs) == 2:
            vocals = next(p for n in outputs if (p := out_dir / Path(n).name) != instrumental)
        if vocals is None or instrumental is None:
            raise RuntimeError(f"unexpected separator outputs: {outputs!r}")

        if orig_frames < min_frames:
            for stem in (vocals, instrumental):
                stem_data, stem_sr = sf.read(str(stem), dtype="float32", always_2d=True)
                keep = min(int(orig_frames * stem_sr / sr), stem_data.shape[0])
                sf.write(str(stem), stem_data[:keep], stem_sr, subtype="PCM_16")
        return {"vocals": vocals, "instrumental": instrumental}

    def unload(self) -> None:
        self._separator = None
        self._loaded_model = None
