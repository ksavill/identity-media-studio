"""Process-local GPU and model-cache telemetry with fail-open collection."""

from __future__ import annotations

import csv
import shutil
import subprocess
from dataclasses import dataclass

from studio.engines.registry import EngineRegistry

_GPU_QUERY = (
    "index,uuid,name,utilization.gpu,memory.used,memory.total,temperature.gpu"
)


@dataclass(frozen=True)
class GpuDevice:
    index: int
    uuid: str
    name: str
    utilization_ratio: float
    memory_used_bytes: int
    memory_total_bytes: int
    temperature_celsius: float


@dataclass(frozen=True)
class GpuSnapshot:
    collector_available: bool
    devices: tuple[GpuDevice, ...] = ()


def _number(value: str) -> float:
    normalized = value.strip()
    if normalized.casefold() in {"", "n/a", "[n/a]", "not supported"}:
        return 0.0
    return float(normalized)


def parse_nvidia_smi_csv(output: str) -> tuple[GpuDevice, ...]:
    devices: list[GpuDevice] = []
    for row in csv.reader(output.splitlines(), skipinitialspace=True):
        if not row or all(not value.strip() for value in row):
            continue
        if len(row) != 7:
            raise ValueError("unexpected nvidia-smi telemetry column count")
        devices.append(
            GpuDevice(
                index=int(_number(row[0])),
                uuid=row[1].strip(),
                name=row[2].strip(),
                utilization_ratio=max(0.0, min(1.0, _number(row[3]) / 100)),
                memory_used_bytes=max(0, round(_number(row[4]) * 1024 * 1024)),
                memory_total_bytes=max(0, round(_number(row[5]) * 1024 * 1024)),
                temperature_celsius=_number(row[6]),
            )
        )
    return tuple(devices)


def gpu_snapshot() -> GpuSnapshot:
    executable = shutil.which("nvidia-smi")
    if executable is None:
        return GpuSnapshot(collector_available=False)
    try:
        result = subprocess.run(
            [
                executable,
                f"--query-gpu={_GPU_QUERY}",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            check=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
        return GpuSnapshot(
            collector_available=True,
            devices=parse_nvidia_smi_csv(result.stdout),
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return GpuSnapshot(collector_available=False)


def model_cache_snapshot(registry: EngineRegistry) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for engine in registry.all():
        status = engine.cache_status()
        if status is None:
            continue
        rows.append(
            {
                "engine_id": engine.id,
                "task": engine.task.value,
                "loaded": status.loaded,
                "entries": status.entries,
                "capacity": status.capacity,
                "policy": status.policy,
                "identity": status.identity,
            }
        )
    return rows
