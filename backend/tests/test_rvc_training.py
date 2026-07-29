import tempfile
from pathlib import Path

from studio.services import rvc


async def test_native_stage_uses_writable_numba_cache(tmp_path, monkeypatch):
    captured = {}

    class EmptyStdout:
        async def readline(self):
            return b""

    class SuccessfulProcess:
        stdout = EmptyStdout()

        async def wait(self):
            return 0

    async def create_subprocess_exec(*args, **kwargs):
        captured.update(kwargs)
        return SuccessfulProcess()

    monkeypatch.delenv("NUMBA_CACHE_DIR", raising=False)
    monkeypatch.setattr(rvc.asyncio, "create_subprocess_exec", create_subprocess_exec)

    await rvc._run_module("studio.rvc_native.train.extract.extract", [], cwd=tmp_path)

    assert captured["env"]["NUMBA_CACHE_DIR"] == str(
        Path(tempfile.gettempdir()) / "studio-numba-cache"
    )


async def test_native_training_uses_owned_modules_and_persistent_workspace(tmp_path, monkeypatch):
    root = tmp_path / "training"
    experiment = root / "logs" / "voice"
    experiment.mkdir(parents=True)
    installed = {
        "hifigan_g_40k": tmp_path / "g.pth",
        "hifigan_d_40k": tmp_path / "d.pth",
    }
    calls = []

    monkeypatch.setattr(rvc, "ensure", lambda **_kwargs: installed)
    monkeypatch.setattr(rvc, "_training_root", lambda _name: (root, experiment))
    monkeypatch.setattr(
        rvc, "_verify_training_epoch", lambda *_args: experiment / "voice_1e_1s.pth"
    )

    async def run_module(module, args, **kwargs):
        calls.append((module, args, kwargs["cwd"]))
        if module.endswith("train.train"):
            (experiment / "voice_1e_1s.pth").write_bytes(b"weight")
        if module.endswith("extract_index"):
            (experiment / "voice.index").write_bytes(b"index")
        return ""

    async def progress(_value, _message):
        return None

    monkeypatch.setattr(rvc, "_run_module", run_module)
    weight, index = await rvc.train(
        model_name="voice",
        dataset_dir=tmp_path / "dataset",
        epochs=2,
        batch_size=4,
        progress=progress,
    )

    assert [call[0] for call in calls] == [
        "studio.rvc_native.train.preprocess.preprocess",
        "studio.rvc_native.train.extract.extract",
        "studio.rvc_native.train.train",
        "studio.rvc_native.train.process.extract_index",
    ]
    assert all(call[2] == root for call in calls)
    assert calls[2][1][3:5] == [str(installed["hifigan_g_40k"]), str(installed["hifigan_d_40k"])]
    assert weight.name == "voice_1e_1s.pth"
    assert index.name == "voice.index"


async def test_native_training_rejects_unbounded_parameters(tmp_path):
    async def progress(_value, _message):
        return None

    for epochs, batch_size in ((0, 8), (10_001, 8), (1, 0), (1, 129)):
        try:
            await rvc.train(
                model_name="voice",
                dataset_dir=Path(tmp_path),
                epochs=epochs,
                batch_size=batch_size,
                progress=progress,
            )
        except rvc.NativeRvcError:
            pass
        else:
            raise AssertionError("invalid training bounds were accepted")
