"""Native RVC inference validation and runtime dispatch."""

import pytest

from studio.services import rvc


async def test_infer_dispatches_to_persistent_native_runtime(tmp_path, monkeypatch):
    source = tmp_path / "source.wav"
    output = tmp_path / "output.wav"
    model = tmp_path / "voice.pth"
    index = tmp_path / "voice.index"
    captured = {}

    class Runtime:
        def convert_many(self, pairs, **kwargs):
            captured["pairs"] = pairs
            captured.update(kwargs)

    monkeypatch.setattr(rvc, "default_runtime", lambda: Runtime())
    await rvc.infer(
        source,
        output,
        model,
        index,
        {"f0_method": "rmvpe", "pitch_shift_semitones": -7},
    )

    assert captured["pairs"] == [(source, output)]
    assert captured["model_path"] == model
    assert captured["params"]["pitch_shift_semitones"] == -7


@pytest.mark.parametrize("pitch", [-25, 25, 1.5, True, "not-a-number"])
async def test_infer_rejects_invalid_pitch_shift(tmp_path, pitch):
    with pytest.raises(rvc.NativeRvcError, match="whole number from -24 to 24"):
        await rvc.infer(
            tmp_path / "source.wav",
            tmp_path / "output.wav",
            tmp_path / "voice.pth",
            None,
            {"pitch_shift_semitones": pitch},
        )
