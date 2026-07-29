"""Studio-native RVC voice conversion.

RVC needs a per-voice trained or imported model. Profiles carry the checkpoint and
optional retrieval index as content-addressed assets.
"""

from pathlib import Path

from studio.core.config import get_settings
from studio.engines.base import (
    RELEASE_CONFORMANCE,
    EngineCacheStatus,
    EngineStatus,
    Secrets,
    VcEngine,
    VoiceProfileData,
)
from studio.storage import build_storage


class RvcVc(VcEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "rvc-native"
    display_name = "RVC (native)"
    description = "Cached, Studio-native voice conversion using an imported or trained RVC model."
    setup = [
        "Install the engines extra and checksum-pinned native RVC model bundle",
        "Upload a model from Voices, or train one from the Speaker Hub",
        "Run the GPU worker; weights and indexes live in Studio storage",
    ]

    def status(self, secrets: Secrets) -> EngineStatus:
        from studio.rvc_native.status import runtime_status

        state = runtime_status()
        if not state["installed"]:
            return EngineStatus(False, "; ".join(state["missing"]), self.setup)
        return EngineStatus(True)

    def cache_status(self) -> EngineCacheStatus:
        from studio.rvc_native.runtime import default_runtime_cache_status

        state = default_runtime_cache_status()
        return EngineCacheStatus(
            loaded=bool(state["loaded"]),
            entries=int(state["entries"]),
            capacity=int(state["capacity"]),
            policy="bounded_lru",
            identity=str(state["identity"]) if state["identity"] is not None else None,
        )

    def unload(self) -> None:
        from studio.rvc_native.runtime import evict_default_runtime_cache

        evict_default_runtime_cache()

    @staticmethod
    def _artifacts(profile: VoiceProfileData) -> tuple[Path, Path | None]:
        model_uri = profile.artifacts.get("rvc_model_uri")
        if not model_uri:
            raise RuntimeError(
                f"voice profile {profile.name!r} has no trained RVC model — "
                "train it from the Speaker Hub or upload an RVC model from Voices"
            )
        storage = build_storage(get_settings())
        index_uri = profile.artifacts.get("rvc_index_uri")
        return (
            storage.path_for(str(model_uri)),
            storage.path_for(str(index_uri)) if index_uri else None,
        )

    def convert(
        self,
        src_wav: Path,
        out_wav: Path,
        profile: VoiceProfileData,
        params: dict,
        secrets: Secrets,
    ) -> None:
        self.convert_batch([(src_wav, out_wav)], profile, params, secrets)

    def convert_batch(
        self,
        pairs: list[tuple[Path, Path]],
        profile: VoiceProfileData,
        params: dict,
        secrets: Secrets,
    ) -> None:
        from studio.rvc_native.runtime import default_runtime

        model_path, index_path = self._artifacts(profile)
        default_runtime().convert_many(
            pairs,
            model_path=model_path,
            index_path=index_path,
            params=params,
        )


class LegacyRvcVc(RvcVc):
    """Compatibility alias for profiles made before the native runtime migration."""

    id = "rvc-applio"
    display_name = "RVC (native, legacy profile alias)"
