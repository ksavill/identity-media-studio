"""Pure decoder sandbox and bounded-subprocess security tests."""

import asyncio
import sys
from pathlib import Path

import pytest

from studio.core.config import Settings
from studio.media import decoder_sandbox, ffmpeg


def _settings(tmp_path: Path, mode: str) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    return Settings(
        data_dir=data_dir,
        decoder_sandbox_mode=mode,
        decoder_sandbox_path="bwrap",
    )


def test_required_decoder_sandbox_fails_closed_off_linux(tmp_path):
    settings = _settings(tmp_path, "required")
    with pytest.raises(
        decoder_sandbox.DecoderSandboxUnavailableError,
        match="supported only on Linux",
    ):
        decoder_sandbox.command(
            ["ffprobe", "-version"],
            settings,
            system=lambda: "Windows",
        )


def test_auto_decoder_sandbox_preserves_local_non_linux_development(tmp_path):
    settings = _settings(tmp_path, "auto")
    args = ["ffprobe", "-version"]
    assert (
        decoder_sandbox.command(args, settings, system=lambda: "Windows")
        == args
    )


def test_linux_decoder_sandbox_has_no_network_or_ambient_filesystem(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "required")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(decoder_sandbox, "_runtime_links", lambda: [])

    wrapped = decoder_sandbox.command(
        ["ffprobe", "-version"],
        settings,
        system=lambda: "Linux",
        which=lambda _name: "/usr/bin/bwrap",
        temp_root=scratch,
    )

    assert wrapped[0] == "/usr/bin/bwrap"
    assert "--unshare-all" in wrapped
    assert "--share-net" not in wrapped
    assert "--clearenv" in wrapped
    assert wrapped[
        wrapped.index("--ro-bind") : wrapped.index("--ro-bind") + 3
    ] == ["--ro-bind", "/usr", "/usr"]
    alternatives = wrapped.index("/etc/alternatives")
    assert wrapped[alternatives - 1 : alternatives + 2] == [
        "--ro-bind-try",
        "/etc/alternatives",
        "/etc/alternatives",
    ]
    writable = [
        wrapped[index + 1]
        for index, value in enumerate(wrapped)
        if value == "--bind"
    ]
    assert writable == []
    assert wrapped[
        wrapped.index("--tmpfs") : wrapped.index("--tmpfs") + 2
    ] == ["--tmpfs", "/tmp"]
    assert wrapped[-3:] == ["--", "ffprobe", "-version"]


def test_linux_decoder_only_mounts_the_output_directory_writable(tmp_path, monkeypatch):
    settings = _settings(tmp_path, "required")
    scratch = tmp_path / "scratch"
    job = scratch / "job-1"
    job.mkdir(parents=True)
    source = settings.data_dir / "source.wav"
    source.touch()
    output = job / "output.wav"
    monkeypatch.setattr(decoder_sandbox, "_runtime_links", lambda: [])

    wrapped = decoder_sandbox.command(
        ["ffmpeg", "-i", str(source), str(output)],
        settings,
        system=lambda: "Linux",
        which=lambda _name: "/usr/bin/bwrap",
        temp_root=scratch,
    )

    assert ["--ro-bind", str(source.parent), str(source.parent)] in [
        wrapped[index : index + 3] for index in range(len(wrapped) - 2)
    ]
    assert ["--bind", str(job), str(job)] in [
        wrapped[index : index + 3] for index in range(len(wrapped) - 2)
    ]


def test_required_linux_decoder_sandbox_rejects_missing_executable(tmp_path):
    settings = _settings(tmp_path, "required")
    with pytest.raises(
        decoder_sandbox.DecoderSandboxUnavailableError,
        match="executable is unavailable",
    ):
        decoder_sandbox.command(
            ["ffprobe", "-version"],
            settings,
            system=lambda: "Linux",
            which=lambda _name: None,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", ["stdout", "stderr"])
async def test_decoder_output_is_stopped_while_streaming_at_the_limit(stream):
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        f"import sys; sys.{stream}.buffer.write(b'x' * 2000000); sys.{stream}.flush()",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    async with asyncio.timeout(10):
        with pytest.raises(ffmpeg._OutputLimitExceeded, match=stream):
            await ffmpeg._communicate_bounded(
                process,
                timeout_seconds=5,
                stdout_limit_bytes=1024,
                stderr_limit_bytes=1024,
            )
    assert process.returncode is not None


@pytest.mark.asyncio
async def test_decoder_timeout_reaps_child_without_a_private_process_group():
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "import time; time.sleep(30)",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    async with asyncio.timeout(10):
        with pytest.raises(TimeoutError):
            await ffmpeg._communicate_bounded(
                process,
                timeout_seconds=0.1,
                stdout_limit_bytes=1024,
                stderr_limit_bytes=1024,
            )
    assert process.returncode is not None
