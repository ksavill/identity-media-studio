"""pyannote 3.x compatibility shims for the unified torch-2.6 stack.

1. hub kwarg: pyannote 3.x forwards `use_auth_token` to newer huggingface_hub
   versions that removed it → translate the kwarg.
2. torch.load safety: torch 2.6 defaults to weights_only=True; pyannote 3.x official
   checkpoints reference a few benign globals (e.g. TorchVersion) → allowlist exactly
   those instead of disabling the protection.

Must run BEFORE pyannote.audio is imported. Idempotent. Remove on pyannote 4.x.
"""

import functools


def ensure_hf_hub_compat() -> None:
    _shim_hub_kwarg()
    _allowlist_torch_globals()


def _shim_hub_kwarg() -> None:
    import huggingface_hub

    if getattr(huggingface_hub, "_studio_use_auth_token_shim", False):
        return

    def _wrap(fn):
        @functools.wraps(fn)
        def shim(*args, use_auth_token=None, **kwargs):
            if use_auth_token is not None and kwargs.get("token") is None:
                kwargs["token"] = use_auth_token
            return fn(*args, **kwargs)

        return shim

    for name in ("hf_hub_download", "snapshot_download"):
        original = getattr(huggingface_hub, name, None)
        if original is not None:
            setattr(huggingface_hub, name, _wrap(original))

    huggingface_hub._studio_use_auth_token_shim = True


def _allowlist_torch_globals() -> None:
    import torch.serialization
    from torch.torch_version import TorchVersion

    safe = [TorchVersion]
    try:
        # pyannote 3.x checkpoints embed these benign dataclasses/enums of their own.
        from pyannote.audio.core.task import Problem, Resolution, Specifications

        safe += [Specifications, Problem, Resolution]
    except ImportError:
        pass
    try:
        from omegaconf import DictConfig, ListConfig
        from omegaconf.base import ContainerMetadata, Metadata
        from omegaconf.nodes import AnyNode, ValueNode

        safe += [DictConfig, ListConfig, ContainerMetadata, Metadata, AnyNode, ValueNode]
    except ImportError:
        pass
    torch.serialization.add_safe_globals(safe)
