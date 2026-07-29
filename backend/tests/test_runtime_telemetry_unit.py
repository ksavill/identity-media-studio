from studio.engines.asr_faster_whisper import FasterWhisperAsr
from studio.engines.registry import EngineRegistry
from studio.services.runtime_telemetry import (
    model_cache_snapshot,
    parse_nvidia_smi_csv,
)


def test_nvidia_smi_csv_is_bounded_and_converted_to_prometheus_units():
    devices = parse_nvidia_smi_csv(
        "0, GPU-abc, NVIDIA RTX Test, 37, 2048, 24576, 61\n"
        "1, GPU-def, NVIDIA RTX Idle, N/A, 0, 24576, 34\n"
    )
    assert devices[0].utilization_ratio == 0.37
    assert devices[0].memory_used_bytes == 2 * 1024**3
    assert devices[0].memory_total_bytes == 24 * 1024**3
    assert devices[0].temperature_celsius == 61
    assert devices[1].utilization_ratio == 0


def test_model_cache_snapshot_never_warms_an_engine():
    registry = EngineRegistry()
    engine = FasterWhisperAsr()
    registry.register(engine)
    cold = model_cache_snapshot(registry)
    assert cold == [
        {
            "engine_id": "faster-whisper",
            "task": "asr",
            "loaded": False,
            "entries": 0,
            "capacity": 1,
            "policy": "lazy",
            "identity": None,
        }
    ]
    sentinel = object()
    engine._model = sentinel
    engine._model_size = "small"
    warm = model_cache_snapshot(registry)
    assert warm[0]["loaded"] is True
    assert warm[0]["entries"] == 1
    assert warm[0]["identity"] == "small"
    assert engine._model is sentinel
