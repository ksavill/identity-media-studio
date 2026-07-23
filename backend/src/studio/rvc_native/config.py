"""Small runtime configuration replacing Applio's cwd- and UI-dependent Config."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RuntimeConfig:
    device: str
    x_pad: int = 1
    x_query: int = 6
    x_center: int = 38
    x_max: int = 41

    @classmethod
    def detect(cls) -> RuntimeConfig:
        try:
            import torch
        except ImportError:
            return cls(device="cpu")
        if not torch.cuda.is_available():
            return cls(device="cpu")
        device = "cuda:0"
        memory_gib = torch.cuda.get_device_properties(0).total_memory // (1024**3)
        if memory_gib <= 4:
            return cls(device=device, x_query=5, x_center=30, x_max=32)
        return cls(device=device)

