import numpy as np
import pytest

from studio.rvc_native.checkpoint import inspect_payload
from studio.rvc_native.runtime import ConversionOptions, NativeRvcRuntime


class _Weight:
    shape = (3, 256)


def _payload(**overrides):
    payload = {
        "weight": {"emb_g.weight": _Weight()},
        "config": [1, 2, 3, 4, 5, 6, 7, 8, 9, "1", [3], [[1]], [2], 4, [4], 3, 256, 40_000],
        "version": "v2",
        "f0": 1,
        "vocoder": "HiFi-GAN",
    }
    payload.update(overrides)
    return payload


def test_checkpoint_inspection_accepts_existing_rvc_shape():
    info = inspect_payload(_payload())

    assert info.version == "v2"
    assert info.sample_rate == 40_000
    assert info.speakers == 3
    assert info.config[-3] == 3


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"version": "v3"}, "unsupported RVC checkpoint version"),
        ({"vocoder": "unknown"}, "unsupported RVC vocoder"),
        ({"config": [1, 2, 22_050]}, "unsupported RVC sample rate"),
    ],
)
def test_checkpoint_inspection_rejects_unsupported_variants(override, message):
    with pytest.raises(ValueError, match=message):
        inspect_payload(_payload(**override))


@pytest.mark.parametrize("name", ["index_rate", "volume_envelope", "protect"])
def test_conversion_options_validate_ratios(name):
    with pytest.raises(ValueError, match=name):
        ConversionOptions.from_params({name: 1.1})


def test_runtime_lru_reuses_and_evicts_models(tmp_path, monkeypatch):
    first = tmp_path / "one.pth"
    second = tmp_path / "two.pth"
    first.write_bytes(b"one")
    second.write_bytes(b"two")
    created = []

    class Loaded:
        def __init__(self, model_path, index_path, config, pitch_models):
            self.path = model_path
            self.closed = False
            created.append(self)

        def close(self):
            self.closed = True

    monkeypatch.setattr("studio.rvc_native.runtime.LoadedRvcModel", Loaded)
    runtime = NativeRvcRuntime(max_cached_models=1)

    assert runtime.acquire(first) is runtime.acquire(first)
    runtime.acquire(second)

    assert runtime.model_loads == 2
    assert created[0].closed is True
    assert created[1].closed is False


def test_resample_preserves_float32():
    audio = np.linspace(-1, 1, 1600, dtype=np.float32)
    converted = NativeRvcRuntime._resample(audio, 16_000, 48_000)

    assert converted.dtype == np.float32
    assert converted.shape == (4800,)
