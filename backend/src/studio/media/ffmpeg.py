"""ffmpeg/ffprobe subprocess wrappers (no shell, args only)."""

import asyncio
import json
from pathlib import Path

from studio.core.config import get_settings


class FfmpegError(RuntimeError):
    pass


async def _run(args: list[str]) -> bytes:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise FfmpegError(f"{args[0]} failed ({proc.returncode}): {stderr.decode(errors='replace')[:2000]}")
    return stdout


async def probe(path: Path) -> dict:
    settings = get_settings()
    out = await _run(
        [
            settings.ffprobe_path,
            "-v", "error",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
    )
    return json.loads(out)


def audio_stream(probe_data: dict) -> dict | None:
    return next(
        (s for s in probe_data.get("streams", []) if s.get("codec_type") == "audio"), None
    )


def video_stream(probe_data: dict) -> dict | None:
    return next(
        (s for s in probe_data.get("streams", []) if s.get("codec_type") == "video"), None
    )


def duration_ms(probe_data: dict) -> int | None:
    dur = probe_data.get("format", {}).get("duration")
    if dur is None:
        stream = audio_stream(probe_data)
        dur = stream.get("duration") if stream else None
    try:
        return int(float(dur) * 1000)
    except (TypeError, ValueError):
        return None


async def transcode_wav(src: Path, dst: Path, sample_rate: int, channels: int) -> None:
    settings = get_settings()
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v", "error",
            "-i", str(src),
            "-vn",
            "-acodec", "pcm_s16le",
            "-ar", str(sample_rate),
            "-ac", str(channels),
            str(dst),
        ]
    )
