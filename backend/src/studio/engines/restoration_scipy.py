"""Local bounded spectral/IIR audio restoration provider."""

from pathlib import Path

from studio.engines.base import (
    RELEASE_CONFORMANCE,
    AudioRestorationEngine,
    Secrets,
)
from studio.services import audio_restoration


class ScipyAudioRestoration(AudioRestorationEngine):
    id = "studio-scipy-restoration"
    display_name = "Studio SciPy audio restoration"
    version = "1"
    description = (
        "Non-generative, channel-preserving denoise, dereverberation, declipping, "
        "and mains-hum removal with bounded chunk memory."
    )
    release_evaluation = RELEASE_CONFORMANCE
    license = "BSD-3-Clause"
    limitations = [
        "Restoration can introduce audible artifacts; preview the derived output.",
        "Dereverberation is spectral attenuation, not room impulse inversion.",
        "Declipping repairs short saturated runs and leaves long runs disclosed.",
    ]

    def restore(
        self,
        source_wav: Path,
        output_wav: Path,
        params: dict,
        secrets: Secrets,
    ) -> dict:
        del secrets
        return audio_restoration.restore_file(source_wav, output_wav, params)
