"""ffmpeg/ffprobe subprocess wrappers (no shell, args only)."""

import asyncio
import hashlib
import json
import math
import os
import re
import signal
from pathlib import Path

from studio.core.config import get_settings
from studio.media import decoder_sandbox


class FfmpegError(RuntimeError):
    pass


class _OutputLimitExceeded(RuntimeError):
    def __init__(self, stream: str, emitted_bytes: int, limit_bytes: int):
        self.stream = stream
        self.emitted_bytes = emitted_bytes
        self.limit_bytes = limit_bytes
        super().__init__(stream)


async def _read_bounded(
    stream: asyncio.StreamReader,
    *,
    name: str,
    limit_bytes: int,
) -> bytes:
    output = bytearray()
    while chunk := await stream.read(64 * 1024):
        output.extend(chunk)
        if len(output) > limit_bytes:
            raise _OutputLimitExceeded(name, len(output), limit_bytes)
    return bytes(output)


async def _kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        try:
            if os.name == "posix" and os.getpgid(proc.pid) == proc.pid:
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except ProcessLookupError:
            pass

    # A paused pipe can prevent wait() from finishing even after the child exits.
    # Discard pending bytes in fixed chunks once the original readers have stopped.
    async def discard(stream: asyncio.StreamReader) -> None:
        while await stream.read(64 * 1024):
            pass

    await asyncio.gather(*(discard(s) for s in (proc.stdout, proc.stderr) if s is not None))
    await proc.wait()


async def _communicate_bounded(
    proc: asyncio.subprocess.Process,
    *,
    timeout_seconds: float,
    stdout_limit_bytes: int,
    stderr_limit_bytes: int,
) -> tuple[bytes, bytes]:
    assert proc.stdout is not None
    assert proc.stderr is not None
    tasks = [
        asyncio.create_task(
            _read_bounded(proc.stdout, name="stdout", limit_bytes=stdout_limit_bytes)
        ),
        asyncio.create_task(
            _read_bounded(proc.stderr, name="stderr", limit_bytes=stderr_limit_bytes)
        ),
        asyncio.create_task(proc.wait()),
    ]
    try:
        stdout, stderr, _returncode = await asyncio.wait_for(
            asyncio.gather(*tasks),
            timeout=timeout_seconds,
        )
        return stdout, stderr
    except BaseException:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await _kill_process_tree(proc)
        raise


async def _start(args: list[str]) -> asyncio.subprocess.Process:
    settings = get_settings()
    try:
        command = decoder_sandbox.command(args, settings)
    except decoder_sandbox.DecoderSandboxUnavailableError as exc:
        raise FfmpegError(str(exc)) from None
    kwargs = {"start_new_session": True} if os.name == "posix" else {}
    return await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **kwargs,
    )


async def _run(args: list[str], *, max_output_bytes: int | None = None) -> bytes:
    settings = get_settings()
    stdout_limit = max_output_bytes or settings.decoder_max_probe_bytes
    proc = await _start(args)
    try:
        stdout, stderr = await _communicate_bounded(
            proc,
            timeout_seconds=settings.decoder_timeout_seconds,
            stdout_limit_bytes=stdout_limit,
            stderr_limit_bytes=settings.decoder_max_log_bytes,
        )
    except TimeoutError:
        raise FfmpegError(
            f"{args[0]} exceeded the {settings.decoder_timeout_seconds:g}s decoder limit"
        ) from None
    except _OutputLimitExceeded as exc:
        raise FfmpegError(
            f"{args[0]} emitted more than {exc.limit_bytes} bytes on {exc.stream}"
        ) from None
    if proc.returncode != 0:
        raise FfmpegError(
            f"{args[0]} failed ({proc.returncode}): {stderr.decode(errors='replace')[:2000]}"
        )
    return stdout


async def _run_with_stderr(
    args: list[str],
    *,
    max_stderr_bytes: int = 256 * 1024,
) -> tuple[bytes, bytes]:
    """Run FFmpeg while retaining bounded stderr for structured filter reports."""
    settings = get_settings()
    proc = await _start(args)
    try:
        stdout, stderr = await _communicate_bounded(
            proc,
            timeout_seconds=settings.decoder_timeout_seconds,
            stdout_limit_bytes=settings.decoder_max_probe_bytes,
            stderr_limit_bytes=max_stderr_bytes,
        )
    except TimeoutError:
        raise FfmpegError(
            f"{args[0]} exceeded the {settings.decoder_timeout_seconds:g}s decoder limit"
        ) from None
    except _OutputLimitExceeded as exc:
        raise FfmpegError(
            f"{args[0]} emitted more than {exc.limit_bytes} bytes on {exc.stream}"
        ) from None
    if proc.returncode != 0:
        raise FfmpegError(
            f"{args[0]} failed ({proc.returncode}): {stderr.decode(errors='replace')[:2000]}"
        )
    return stdout, stderr


async def version() -> str:
    settings = get_settings()
    output = await _run(
        [settings.ffmpeg_path, "-version"],
        max_output_bytes=16 * 1024,
    )
    first_line = output.decode(errors="replace").splitlines()
    return first_line[0][:500] if first_line else "unknown"


async def probe(path: Path) -> dict:
    settings = get_settings()
    out = await _run(
        [
            settings.ffprobe_path,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        max_output_bytes=settings.decoder_max_probe_bytes,
    )
    return json.loads(out)


def audio_stream(probe_data: dict) -> dict | None:
    return next((s for s in probe_data.get("streams", []) if s.get("codec_type") == "audio"), None)


def video_stream(probe_data: dict) -> dict | None:
    return next((s for s in probe_data.get("streams", []) if s.get("codec_type") == "video"), None)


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
            "-v",
            "error",
            "-i",
            str(src),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            str(channels),
            str(dst),
        ]
    )


def _atempo_chain(tempo: float) -> list[float]:
    if not math.isfinite(tempo) or tempo <= 0:
        raise ValueError("tempo must be a positive finite number")
    factors: list[float] = []
    while tempo > 2:
        factors.append(2)
        tempo /= 2
    while tempo < 0.5:
        factors.append(0.5)
        tempo /= 0.5
    factors.append(tempo)
    return factors


async def fit_audio_duration(
    src: Path,
    dst: Path,
    *,
    duration_ms: int,
    sample_rate: int = 48_000,
    channels: int = 1,
) -> dict:
    """Pitch-preserving tempo fit followed by exact sample padding/trimming."""

    if not 50 <= duration_ms <= 24 * 60 * 60 * 1000:
        raise ValueError("target duration must be between 50 ms and 24 hours")
    source_probe = await probe(src)
    source_duration_ms = globals()["duration_ms"](source_probe)
    if source_duration_ms is None or source_duration_ms <= 0:
        raise FfmpegError("generated speech has no measurable duration")
    tempo = source_duration_ms / duration_ms
    frames = round(duration_ms * sample_rate / 1000)
    filters = [
        *(f"atempo={factor:.12g}" for factor in _atempo_chain(tempo)),
        f"apad=whole_len={frames}",
        f"atrim=end_sample={frames}",
    ]
    settings = get_settings()
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-map",
            "0:a:0",
            "-af",
            ",".join(filters),
            "-c:a",
            "pcm_s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            str(channels),
            str(dst),
        ]
    )
    return {
        "source_duration_ms": source_duration_ms,
        "target_duration_ms": duration_ms,
        "tempo": tempo,
        "tempo_chain": _atempo_chain(tempo),
        "target_frames": frames,
    }


async def mux_video_with_audio(
    source_video: Path,
    dubbed_audio: Path,
    destination: Path,
    *,
    duration_ms: int,
) -> None:
    """Create a metadata-stripped browser-safe video with replaced program audio."""

    if duration_ms <= 0:
        raise ValueError("video duration must be positive")
    settings = get_settings()
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-i",
            str(source_video),
            "-i",
            str(dubbed_audio),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-map_metadata",
            "-1",
            "-t",
            f"{duration_ms / 1000:.6f}",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            str(destination),
        ]
    )


async def transcode_wav_channel(
    src: Path,
    dst: Path,
    *,
    sample_rate: int,
    channel_index: int,
) -> None:
    """Extract one bounded channel from the first audio stream as mono PCM."""
    if not 0 <= channel_index < 32:
        raise ValueError("audio channel index must be between 0 and 31")
    settings = get_settings()
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-map",
            "0:a:0",
            "-vn",
            "-af",
            f"pan=mono|c0=c{channel_index}",
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            str(dst),
        ]
    )


def _loudnorm_filter(
    *,
    integrated_lufs: float,
    loudness_range_lu: float,
    true_peak_dbfs: float,
    measured: dict | None = None,
) -> str:
    parts = [
        f"loudnorm=I={integrated_lufs:g}",
        f"LRA={loudness_range_lu:g}",
        f"TP={true_peak_dbfs:g}",
    ]
    if measured is not None:
        parts.extend(
            [
                f"measured_I={measured['input_i']:g}",
                f"measured_LRA={measured['input_lra']:g}",
                f"measured_TP={measured['input_tp']:g}",
                f"measured_thresh={measured['input_thresh']:g}",
                f"offset={measured['target_offset']:g}",
                "linear=true",
            ]
        )
    parts.append("print_format=json")
    return ":".join(parts)


async def measure_loudness(
    src: Path,
    *,
    integrated_lufs: float,
    loudness_range_lu: float,
    true_peak_dbfs: float,
) -> dict[str, float]:
    settings = get_settings()
    _stdout, stderr = await _run_with_stderr(
        [
            settings.ffmpeg_path,
            "-hide_banner",
            "-nostats",
            "-i",
            str(src),
            "-map",
            "0:a:0",
            "-af",
            _loudnorm_filter(
                integrated_lufs=integrated_lufs,
                loudness_range_lu=loudness_range_lu,
                true_peak_dbfs=true_peak_dbfs,
            ),
            "-f",
            "null",
            "-",
        ]
    )
    report = stderr.decode(errors="replace")
    start = report.rfind("{")
    end = report.find("}", start)
    if start < 0 or end < 0:
        raise FfmpegError("loudnorm did not emit a JSON measurement report")
    try:
        raw = json.loads(report[start : end + 1])
        result = {
            key: float(raw[key])
            for key in (
                "input_i",
                "input_tp",
                "input_lra",
                "input_thresh",
                "output_i",
                "output_tp",
                "output_lra",
                "output_thresh",
                "target_offset",
            )
        }
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise FfmpegError("loudnorm emitted an invalid measurement report") from exc
    if not all(math.isfinite(value) for value in result.values()):
        raise FfmpegError("loudnorm emitted non-finite measurement evidence")
    return result


async def render_loudness_normalized(
    src: Path,
    dst: Path,
    *,
    sample_rate: int,
    channels: int,
    frames: int,
    integrated_lufs: float,
    loudness_range_lu: float,
    true_peak_dbfs: float,
    measured: dict[str, float],
) -> None:
    if frames <= 0:
        raise ValueError("audio frame count must be positive")
    settings = get_settings()
    filter_chain = ",".join(
        [
            _loudnorm_filter(
                integrated_lufs=integrated_lufs,
                loudness_range_lu=loudness_range_lu,
                true_peak_dbfs=true_peak_dbfs,
                measured=measured,
            ),
            f"apad=whole_len={frames}",
            f"atrim=end_sample={frames}",
        ]
    )
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-map",
            "0:a:0",
            "-af",
            filter_chain,
            "-c:a",
            "pcm_s24le",
            "-ar",
            str(sample_rate),
            "-ac",
            str(channels),
            str(dst),
        ]
    )


async def transcode_video_proxy(
    src: Path,
    dst: Path,
    *,
    maximum_width: int = 1280,
) -> None:
    """Create a browser-safe, fast-start H.264/AAC review proxy."""
    settings = get_settings()
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-vf",
            f"scale='min({maximum_width},iw)':-2:flags=lanczos",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(dst),
        ]
    )


async def generate_hls_variant(
    src: Path,
    output_dir: Path,
    *,
    name: str,
    maximum_width: int,
    video_bitrate_kbps: int,
) -> Path:
    """Create a bounded VOD HLS variant with independent two-second segments."""
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", name):
        raise ValueError("HLS variant name is invalid")
    if not 64 <= maximum_width <= 4096:
        raise ValueError("HLS maximum width must be between 64 and 4096")
    if not 100 <= video_bitrate_kbps <= 20000:
        raise ValueError("HLS video bitrate must be between 100 and 20000 kbps")
    output_dir.mkdir(parents=True, exist_ok=True)
    settings = get_settings()
    playlist = output_dir / f"{name}.m3u8"
    segment_pattern = output_dir / f"{name}-%05d.ts"
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-vf",
            f"scale='min({maximum_width},iw)':-2:flags=lanczos",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-pix_fmt",
            "yuv420p",
            "-b:v",
            f"{video_bitrate_kbps}k",
            "-maxrate",
            f"{round(video_bitrate_kbps * 1.07)}k",
            "-bufsize",
            f"{video_bitrate_kbps * 2}k",
            "-force_key_frames",
            "expr:gte(t,n_forced*2)",
            "-sc_threshold",
            "0",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-ac",
            "2",
            "-f",
            "hls",
            "-hls_time",
            "2",
            "-hls_playlist_type",
            "vod",
            "-hls_flags",
            "independent_segments",
            "-hls_segment_filename",
            str(segment_pattern),
            str(playlist),
        ]
    )
    return playlist


async def extract_video_poster(
    src: Path,
    dst: Path,
    *,
    at_ms: int = 0,
    maximum_width: int = 1280,
) -> None:
    settings = get_settings()
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-ss",
            f"{max(0, at_ms) / 1000:.3f}",
            "-i",
            str(src),
            "-frames:v",
            "1",
            "-vf",
            f"scale='min({maximum_width},iw)':-2:flags=lanczos:out_range=full",
            # When a seek lands past the last frame, FFmpeg 8 has no frame
            # to infer the JPEG pixel format from. Allow the caller's retry.
            "-pix_fmt",
            "yuvj420p",
            "-color_range",
            "pc",
            "-q:v",
            "2",
            str(dst),
        ]
    )


async def extract_video_filmstrip(
    src: Path,
    dst: Path,
    *,
    duration_ms: int,
    columns: int = 6,
    rows: int = 2,
    frame_width: int = 160,
) -> None:
    """Create an evenly sampled JPEG sprite for timeline navigation."""
    settings = get_settings()
    frame_count = max(1, columns * rows)
    interval_seconds = max(0.1, max(duration_ms, 1) / 1000 / frame_count)
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-vf",
            (
                f"fps=1/{interval_seconds:.6f},"
                f"scale={frame_width}:-2:flags=lanczos:out_range=full,"
                f"tile={columns}x{rows}:padding=2:margin=2"
            ),
            "-color_range",
            "pc",
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(dst),
        ]
    )


async def extract_video_thumbnails(
    src: Path,
    destination: Path,
    *,
    duration_ms: int,
    count: int,
    maximum_width: int = 320,
    concurrency: int = 4,
) -> list[dict]:
    """Extract independently addressable, evenly spaced source-time thumbnails."""
    if not 1 <= count <= 120:
        raise ValueError("video thumbnail count must be between 1 and 120")
    if not 80 <= maximum_width <= 1280:
        raise ValueError("video thumbnail width must be between 80 and 1280")
    if not 1 <= concurrency <= 8:
        raise ValueError("video thumbnail concurrency must be between 1 and 8")
    destination.mkdir(parents=True, exist_ok=True)
    if count == 1 or duration_ms <= 1:
        timestamps = [0]
    else:
        last_ms = max(0, duration_ms - 1)
        timestamps = [round(index * last_ms / (count - 1)) for index in range(count)]
    semaphore = asyncio.Semaphore(concurrency)

    async def extract(index: int, at_ms: int) -> dict:
        path = destination / f"thumbnail-{index:04d}.jpg"
        async with semaphore:
            await extract_video_poster(
                src,
                path,
                at_ms=at_ms,
                maximum_width=maximum_width,
            )
            if not path.is_file() or path.stat().st_size == 0:
                # Container duration may extend beyond the final video presentation
                # frame, especially for low-frame-rate or audio-padded sources.
                at_ms = max(0, min(at_ms, duration_ms - 250))
                await extract_video_poster(
                    src,
                    path,
                    at_ms=at_ms,
                    maximum_width=maximum_width,
                )
        if not path.is_file() or path.stat().st_size == 0:
            raise FfmpegError(f"could not extract video thumbnail {index} at {at_ms} ms")
        return {"index": index, "at_ms": at_ms, "path": path}

    return list(
        await asyncio.gather(*(extract(index, at_ms) for index, at_ms in enumerate(timestamps)))
    )


async def probe_video_keyframes(src: Path) -> list[dict]:
    """Return bounded source-time keyframe entries for seeking and later scene indexing."""
    settings = get_settings()
    out = await _run(
        [
            settings.ffprobe_path,
            "-v",
            "error",
            "-skip_frame",
            "nokey",
            "-select_streams",
            "v:0",
            "-show_frames",
            "-show_entries",
            "frame=best_effort_timestamp_time,pkt_duration_time,key_frame,pict_type",
            "-print_format",
            "json",
            str(src),
        ],
        max_output_bytes=settings.decoder_max_probe_bytes,
    )
    frames = json.loads(out).get("frames", [])
    entries = []
    for frame in frames[:10_000]:
        try:
            at_ms = round(float(frame["best_effort_timestamp_time"]) * 1000)
        except (KeyError, TypeError, ValueError):
            continue
        entries.append(
            {
                "at_ms": max(0, at_ms),
                "duration_ms": (
                    round(float(frame["pkt_duration_time"]) * 1000)
                    if frame.get("pkt_duration_time") is not None
                    else None
                ),
                "picture_type": frame.get("pict_type"),
            }
        )
    return entries


async def detect_video_scene_changes(
    path: Path,
    *,
    threshold: float = 0.35,
    maximum_changes: int = 5000,
) -> list[dict]:
    """Return bounded content-cut timestamps and FFmpeg scene scores."""
    if not 0 < threshold <= 1:
        raise ValueError("scene threshold must be greater than 0 and at most 1")
    if not 1 <= maximum_changes <= 10000:
        raise ValueError("maximum scene changes must be between 1 and 10000")
    settings = get_settings()
    output = await _run(
        [
            settings.ffmpeg_path,
            "-v",
            "error",
            "-i",
            str(path),
            "-vf",
            (f"select='gt(scene,{threshold:.6f})',metadata=print:file='pipe\\:1'"),
            "-an",
            "-f",
            "null",
            "-",
        ],
        max_output_bytes=settings.decoder_max_probe_bytes,
    )
    changes = []
    timestamp_ms = None
    for line in output.decode("utf-8", errors="replace").splitlines():
        if match := re.search(r"\bpts_time:(?P<value>[-+0-9.eE]+)", line):
            try:
                timestamp_ms = max(0, round(float(match["value"]) * 1000))
            except ValueError:
                timestamp_ms = None
        elif line.startswith("lavfi.scene_score=") and timestamp_ms is not None:
            try:
                score = float(line.split("=", 1)[1])
            except ValueError:
                timestamp_ms = None
                continue
            changes.append({"at_ms": timestamp_ms, "score": round(score, 6)})
            timestamp_ms = None
            if len(changes) >= maximum_changes:
                break
    return changes


def _effect_decimal(value: object) -> str:
    return f"{float(value):.6f}".rstrip("0").rstrip(".") or "0"


def sequence_title_font(settings=None) -> tuple[Path, dict]:
    """Resolve one explicit title font and return non-path provenance."""
    settings = settings or get_settings()
    candidates = [
        settings.title_font_path,
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    ]
    path = next((candidate for candidate in candidates if candidate and candidate.is_file()), None)
    if path is None:
        raise FfmpegError(
            "title rendering requires STUDIO_TITLE_FONT_PATH or the deployment's "
            "DejaVu Sans system font"
        )
    digest = hashlib.sha256()
    with path.open("rb") as font:
        while chunk := font.read(1024 * 1024):
            digest.update(chunk)
    return path, {
        "filename": path.name,
        "sha256": digest.hexdigest(),
    }


def _sequence_video_filter(
    width: int,
    height: int,
    frame_rate: str,
    effects: list[dict] | None = None,
) -> str:
    filters = [
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
        f"fps={frame_rate},setsar=1"
    ]
    for effect in effects or []:
        parameters = effect["parameters"]
        if effect["type"] == "transform":
            scale = float(parameters["scale"])
            scaled_width = max(2, round(width * scale / 2) * 2)
            scaled_height = max(2, round(height * scale / 2) * 2)
            rotation = _effect_decimal(parameters["rotation_degrees"])
            position_x = (float(parameters["position_x"]) + 1) / 2
            position_y = (float(parameters["position_y"]) + 1) / 2
            filters.extend(
                [
                    f"scale={scaled_width}:{scaled_height}:flags=lanczos",
                    f"rotate={rotation}*PI/180:ow=iw:oh=ih:c=black",
                ]
            )
            if scaled_width <= width and scaled_height <= height:
                x = round((width - scaled_width) * position_x)
                y = round((height - scaled_height) * position_y)
                filters.append(f"pad={width}:{height}:{x}:{y}:black")
            else:
                if scaled_width < width or scaled_height < height:
                    x = max(0, round((width - scaled_width) * position_x))
                    y = max(0, round((height - scaled_height) * position_y))
                    filters.append(
                        f"pad={max(width, scaled_width)}:{max(height, scaled_height)}:"
                        f"{x}:{y}:black"
                    )
                crop_x = max(0, round((scaled_width - width) * position_x))
                crop_y = max(0, round((scaled_height - height) * position_y))
                filters.append(f"crop={width}:{height}:{crop_x}:{crop_y}")
            filters.append("setsar=1")
        elif effect["type"] == "crop":
            filters.extend(
                [
                    "crop="
                    f"iw*{_effect_decimal(parameters['width'])}:"
                    f"ih*{_effect_decimal(parameters['height'])}:"
                    f"iw*{_effect_decimal(parameters['left'])}:"
                    f"ih*{_effect_decimal(parameters['top'])}",
                    f"scale={width}:{height}:flags=lanczos",
                    "setsar=1",
                ]
            )
        elif effect["type"] == "opacity":
            opacity = _effect_decimal(parameters["value"])
            filters.append(f"colorchannelmixer=rr={opacity}:gg={opacity}:bb={opacity}")
        elif effect["type"] == "blur":
            filters.append(f"boxblur={int(parameters['radius'])}:1")
        elif effect["type"] == "pixelate":
            block_size = int(parameters["block_size"])
            filters.extend(
                [
                    f"scale={max(1, width // block_size)}:"
                    f"{max(1, height // block_size)}:flags=neighbor",
                    f"scale={width}:{height}:flags=neighbor",
                ]
            )
        elif effect["type"] == "title":
            size = max(12, round(height * float(parameters["size"])))
            padding = max(4, round(height * 0.015))
            margin_x = max(8, round(width * 0.07))
            margin_y = max(8, round(height * 0.10))
            if parameters["layout"] == "lower_third":
                x = str(margin_x)
                y = f"h-text_h-{margin_y}"
            else:
                x = "(w-text_w)/2"
                y = "(h-text_h)/2"
            font_color = str(parameters["font_color"]).removeprefix("#")
            background_color = str(parameters["background_color"]).removeprefix("#")
            opacity = _effect_decimal(parameters["background_opacity"])
            textfile = _subtitle_filter_path(Path(parameters["_textfile"]))
            fontfile = _subtitle_filter_path(Path(parameters["_fontfile"]))
            filters.append(
                "drawtext="
                f"textfile='{textfile}':fontfile='{fontfile}':expansion=none:"
                f"fontcolor=0x{font_color}:fontsize={size}:"
                f"box=1:boxcolor=0x{background_color}@{opacity}:"
                f"boxborderw={padding}:x={x}:y={y}:fix_bounds=true"
            )
    filters.append("format=yuv420p")
    return ",".join(filters)


def sequence_audio_filter(
    audio_sample_rate: int,
    *,
    effects: list[dict] | None,
    source_start_frame: int,
    source_end_frame: int,
    frame_rate_num: int,
    frame_rate_den: int,
) -> str:
    """Build a deterministic audio graph for source-frame-bound clip effects."""
    from studio.services import timeline as timeline_svc

    filters = [f"aresample={audio_sample_rate}:async=1:first_pts=0"]
    for effect in effects or []:
        if not effect.get("enabled", True):
            continue
        if effect.get("type") == "volume":
            gain_db = float(effect["parameters"]["gain_db"])
            filters.append(f"volume={gain_db:g}dB")
            continue
        if effect.get("type") == "pan":
            balance = float(effect["parameters"]["balance"])
            filters.append(f"stereotools=balance_out={balance:g}")
            continue
        if effect.get("type") == "fade":
            fade_in = int(effect["parameters"]["in_frames"])
            fade_out = int(effect["parameters"]["out_frames"])
            clip_frames = source_end_frame - source_start_frame
            if fade_in:
                duration = timeline_svc.frames_to_seconds_text(
                    fade_in,
                    frame_rate_num,
                    frame_rate_den,
                )
                filters.append(f"afade=t=in:st=0:d={duration}")
            if fade_out:
                start = timeline_svc.frames_to_seconds_text(
                    clip_frames - fade_out,
                    frame_rate_num,
                    frame_rate_den,
                )
                duration = timeline_svc.frames_to_seconds_text(
                    fade_out,
                    frame_rate_num,
                    frame_rate_den,
                )
                filters.append(f"afade=t=out:st={start}:d={duration}")
            continue
        if effect.get("type") != "speech_mute":
            continue
        parameters = effect["parameters"]
        overlap_start = max(source_start_frame, int(parameters["source_start_frame"]))
        overlap_end = min(source_end_frame, int(parameters["source_end_frame"]))
        if overlap_end <= overlap_start:
            continue
        start = timeline_svc.frames_to_seconds_text(
            overlap_start - source_start_frame,
            frame_rate_num,
            frame_rate_den,
        )
        end = timeline_svc.frames_to_seconds_text(
            overlap_end - source_start_frame,
            frame_rate_num,
            frame_rate_den,
        )
        filters.append(f"volume=0:enable='between(t,{start},{end})'")
    return ",".join(filters)


def _sequence_codec_args(
    *,
    video_codec: str,
    video_crf: int | None,
    audio_codec: str,
    audio_bitrate: str | None,
    audio_sample_rate: int,
    frame_rate_num: int,
    frame_rate_den: int,
    destination: Path,
) -> list[str]:
    if video_codec == "libx264":
        video = [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            str(video_crf if video_crf is not None else 20),
            "-g",
            str(max(1, round(frame_rate_num / frame_rate_den * 2))),
        ]
    elif video_codec == "ffv1":
        video = ["-c:v", "ffv1", "-level", "3", "-coder", "1", "-context", "1"]
    else:
        raise FfmpegError(f"unsupported sequence video codec {video_codec}")
    if audio_codec == "aac":
        audio = ["-c:a", "aac", "-b:a", audio_bitrate or "192k"]
    elif audio_codec == "pcm_s24le":
        audio = ["-c:a", "pcm_s24le"]
    else:
        raise FfmpegError(f"unsupported sequence audio codec {audio_codec}")
    output = [
        "-ar",
        str(audio_sample_rate),
        "-ac",
        "2",
    ]
    if destination.suffix.casefold() in {".mp4", ".m4a", ".mov"}:
        output.extend(["-movflags", "+faststart"])
    return [*video, *audio, *output]


async def render_sequence_clip(
    src: Path,
    dst: Path,
    *,
    source_start_frame: int,
    source_end_frame: int,
    width: int,
    height: int,
    frame_rate_num: int,
    frame_rate_den: int,
    audio_sample_rate: int,
    has_audio: bool,
    effects: list[dict] | None = None,
    title_font_path: Path | None = None,
    video_codec: str = "libx264",
    video_crf: int | None = 20,
    audio_codec: str = "aac",
    audio_bitrate: str | None = "192k",
) -> None:
    """Normalize one non-destructive source range for deterministic concatenation."""
    settings = get_settings()
    from studio.services import timeline as timeline_svc

    source_start = timeline_svc.frames_to_seconds_text(
        source_start_frame,
        frame_rate_num,
        frame_rate_den,
    )
    duration = timeline_svc.frames_to_seconds_text(
        source_end_frame - source_start_frame,
        frame_rate_num,
        frame_rate_den,
    )
    frame_rate = f"{frame_rate_num}/{frame_rate_den}"
    args = [
        settings.ffmpeg_path,
        "-y",
        "-v",
        "error",
        "-ss",
        source_start,
        "-t",
        duration,
        "-i",
        str(src),
    ]
    if not has_audio:
        args.extend(
            [
                "-f",
                "lavfi",
                "-t",
                duration,
                "-i",
                f"anullsrc=r={audio_sample_rate}:cl=stereo",
            ]
        )
    if any(effect.get("type") == "title" for effect in effects or []):
        title_font_path = title_font_path or sequence_title_font(settings)[0]
    render_effects = []
    for index, effect in enumerate(effects or []):
        prepared = {
            **effect,
            "parameters": dict(effect.get("parameters") or {}),
        }
        if effect.get("type") == "title":
            textfile = dst.with_name(f"{dst.stem}-title-{index:02d}.txt")
            textfile.write_text(
                str(prepared["parameters"]["text"]),
                encoding="utf-8",
                newline="\n",
            )
            prepared["parameters"]["_textfile"] = str(textfile)
            prepared["parameters"]["_fontfile"] = str(title_font_path)
        render_effects.append(prepared)
    args.extend(
        [
            "-map",
            "0:v:0",
            "-map",
            "0:a:0" if has_audio else "1:a:0",
            "-vf",
            _sequence_video_filter(width, height, frame_rate, render_effects),
            "-af",
            sequence_audio_filter(
                audio_sample_rate,
                effects=render_effects,
                source_start_frame=source_start_frame,
                source_end_frame=source_end_frame,
                frame_rate_num=frame_rate_num,
                frame_rate_den=frame_rate_den,
            ),
        ]
    )
    args.extend(
        _sequence_codec_args(
            video_codec=video_codec,
            video_crf=video_crf,
            audio_codec=audio_codec,
            audio_bitrate=audio_bitrate,
            audio_sample_rate=audio_sample_rate,
            frame_rate_num=frame_rate_num,
            frame_rate_den=frame_rate_den,
            destination=dst,
        )
    )
    args.append(str(dst))
    await _run(args)


async def render_sequence_gap(
    dst: Path,
    *,
    duration_frames: int,
    width: int,
    height: int,
    frame_rate_num: int,
    frame_rate_den: int,
    audio_sample_rate: int,
    video_codec: str = "libx264",
    video_crf: int | None = 20,
    audio_codec: str = "aac",
    audio_bitrate: str | None = "192k",
) -> None:
    settings = get_settings()
    from studio.services import timeline as timeline_svc

    duration = timeline_svc.frames_to_seconds_text(
        duration_frames,
        frame_rate_num,
        frame_rate_den,
    )
    frame_rate = f"{frame_rate_num}/{frame_rate_den}"
    args = [
        settings.ffmpeg_path,
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-t",
        duration,
        "-i",
        f"color=c=black:s={width}x{height}:r={frame_rate}",
        "-f",
        "lavfi",
        "-t",
        duration,
        "-i",
        f"anullsrc=r={audio_sample_rate}:cl=stereo",
        "-shortest",
        "-pix_fmt",
        "yuv420p",
    ]
    args.extend(
        _sequence_codec_args(
            video_codec=video_codec,
            video_crf=video_crf,
            audio_codec=audio_codec,
            audio_bitrate=audio_bitrate,
            audio_sample_rate=audio_sample_rate,
            frame_rate_num=frame_rate_num,
            frame_rate_den=frame_rate_den,
            destination=dst,
        )
    )
    args.append(str(dst))
    await _run(args)


async def concat_sequence_parts(parts: list[Path], dst: Path) -> None:
    if not parts:
        raise FfmpegError("a sequence render requires at least one clip")
    settings = get_settings()
    concat_file = dst.with_suffix(".concat.txt")
    concat_file.write_text(
        "".join(f"file '{str(path.resolve()).replace(chr(92), '/')}'\n" for path in parts),
        encoding="utf-8",
    )
    args = [
        settings.ffmpeg_path,
        "-y",
        "-v",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file),
        "-c",
        "copy",
    ]
    if dst.suffix.casefold() in {".mp4", ".mov"}:
        args.extend(["-movflags", "+faststart"])
    args.append(str(dst))
    await _run(args)


async def extract_sequence_audio(
    src: Path,
    dst: Path,
    *,
    audio_sample_rate: int,
    audio_bitrate: str = "256k",
) -> None:
    settings = get_settings()
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-map",
            "0:a:0",
            "-vn",
            "-c:a",
            "aac",
            "-b:a",
            audio_bitrate,
            "-ar",
            str(audio_sample_rate),
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            str(dst),
        ]
    )


def _subtitle_filter_path(path: Path) -> str:
    value = str(path.resolve()).replace("\\", "/")
    return value.replace(":", "\\:").replace("'", "\\'")


async def burn_sequence_captions(
    src: Path,
    dst: Path,
    *,
    captions: Path,
    video_codec: str,
    video_crf: int | None,
    audio_codec: str,
    audio_bitrate: str | None,
    audio_sample_rate: int,
    frame_rate_num: int,
    frame_rate_den: int,
) -> None:
    """Burn deterministic WebVTT cues while retaining the profile's A/V contract."""
    settings = get_settings()
    subtitle_filter = (
        f"subtitles=filename='{_subtitle_filter_path(captions)}':"
        "force_style='FontName=Arial,FontSize=24,PrimaryColour=&H00FFFFFF,"
        "OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=1,MarginV=36'"
    )
    args = [
        settings.ffmpeg_path,
        "-y",
        "-v",
        "error",
        "-i",
        str(src),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0",
        "-vf",
        subtitle_filter,
    ]
    args.extend(
        _sequence_codec_args(
            video_codec=video_codec,
            video_crf=video_crf,
            audio_codec=audio_codec,
            audio_bitrate=audio_bitrate,
            audio_sample_rate=audio_sample_rate,
            frame_rate_num=frame_rate_num,
            frame_rate_den=frame_rate_den,
            destination=dst,
        )
    )
    args.append(str(dst))
    await _run(args)


async def render_video_redaction(
    src: Path,
    dst: Path,
    *,
    regions: list[dict],
    mode: str,
) -> None:
    """Render time-bounded moving regions into a browser-safe review video."""
    if not regions:
        raise FfmpegError("video redaction requires at least one tracked region")
    settings = get_settings()
    if mode == "black":
        filters = []
        for region in regions:
            start = max(0, int(region["start_ms"])) / 1000
            end = max(int(region["end_ms"]), int(region["start_ms"]) + 1) / 1000
            filters.append(
                "drawbox="
                f"x={int(region['x'])}:y={int(region['y'])}:"
                f"w={int(region['width'])}:h={int(region['height'])}:"
                f"color=black@1:t=fill:enable='between(t,{start:.6f},{end:.6f})'"
            )
        filter_complex = f"[0:v]{','.join(filters)}[vout]"
    else:
        chains = ["[0:v]setpts=PTS-STARTPTS[base0]"]
        for index, region in enumerate(regions):
            x = int(region["x"])
            y = int(region["y"])
            width = int(region["width"])
            height = int(region["height"])
            start = max(0, int(region["start_ms"])) / 1000
            end = max(int(region["end_ms"]), int(region["start_ms"]) + 1) / 1000
            treatment = (
                f"scale={max(1, width // 16)}:{max(1, height // 16)}:"
                f"flags=bilinear,scale={width}:{height}:flags=neighbor"
                if mode == "pixelate"
                else "boxblur=12:2"
            )
            chains.extend(
                [
                    f"[base{index}]split=2[main{index}][cropin{index}]",
                    (f"[cropin{index}]crop={width}:{height}:{x}:{y},{treatment}[patch{index}]"),
                    (
                        f"[main{index}][patch{index}]overlay={x}:{y}:"
                        f"enable='between(t,{start:.6f},{end:.6f})'"
                        f"[base{index + 1}]"
                    ),
                ]
            )
        chains.append(f"[base{len(regions)}]format=yuv420p[vout]")
        filter_complex = ";".join(chains)
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "0:a:0?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "21",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(dst),
        ]
    )


async def composite_video_replacement(
    source: Path,
    provider_candidate: Path,
    destination: Path,
    *,
    regions: list[dict],
) -> None:
    """Apply candidate pixels only inside selected time-bounded track rectangles."""
    if not regions:
        raise FfmpegError("video replacement requires at least one tracked region")
    settings = get_settings()
    chains = ["[0:v]setpts=PTS-STARTPTS[base0]"]
    if len(regions) == 1:
        chains.append("[1:v]setpts=PTS-STARTPTS[candidate0]")
    else:
        outputs = "".join(f"[candidate{index}]" for index in range(len(regions)))
        chains.append(f"[1:v]setpts=PTS-STARTPTS,split={len(regions)}{outputs}")
    for index, region in enumerate(regions):
        x = max(0, int(region["x"]))
        y = max(0, int(region["y"]))
        width = max(2, int(region["width"]))
        height = max(2, int(region["height"]))
        start = max(0, int(region["start_ms"])) / 1000
        end = max(int(region["end_ms"]), int(region["start_ms"]) + 1) / 1000
        chains.extend(
            [
                f"[candidate{index}]crop={width}:{height}:{x}:{y}[patch{index}]",
                (
                    f"[base{index}][patch{index}]overlay={x}:{y}:"
                    f"enable='between(t,{start:.6f},{end:.6f})'[base{index + 1}]"
                ),
            ]
        )
    chains.append(f"[base{len(regions)}]format=yuv420p[vout]")
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-i",
            str(provider_candidate),
            "-filter_complex",
            ";".join(chains),
            "-map",
            "[vout]",
            "-map",
            "0:a:0?",
            "-map_metadata",
            "-1",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(destination),
        ]
    )


async def media_audio_packet_sha256(source: Path) -> str | None:
    """Hash encoded audio packet payloads so a stream-copy can be proven unchanged."""
    details = await probe(source)
    if audio_stream(details) is None:
        return None
    settings = get_settings()
    output = await _run(
        [
            settings.ffmpeg_path,
            "-v",
            "error",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-c",
            "copy",
            "-f",
            "hash",
            "-hash",
            "sha256",
            "-",
        ],
        max_output_bytes=1024,
    )
    match = re.fullmatch(rb"SHA256=([0-9a-fA-F]{64})\r?\n?", output)
    if match is None:
        raise FfmpegError("ffmpeg returned an invalid audio packet hash")
    return match.group(1).decode("ascii").lower()


async def render_synthetic_video_preview(
    source: Path,
    disclosure_overlay: Path,
    destination: Path,
    *,
    width: int,
    height: int,
) -> None:
    """Create a metadata-free, visibly disclosed, low-resolution review MP4."""
    if width < 2 or height < 2 or width > 1024 or height > 1024:
        raise ValueError("video preview dimensions must be between 2 and 1024")
    settings = get_settings()
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-loop",
            "1",
            "-i",
            str(disclosure_overlay),
            "-filter_complex",
            f"[0:v]scale={width}:{height}:flags=lanczos[scaled];"
            "[scaled][1:v]overlay=0:0:shortest=1[vout]",
            "-map",
            "[vout]",
            "-map",
            "0:a:0?",
            "-map_metadata",
            "-1",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "26",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(destination),
        ]
    )


async def render_watermarked_audio_preview(
    source: Path,
    disclosure_overlay: Path,
    destination: Path,
    *,
    width: int,
    height: int,
) -> None:
    """Wrap audio in a metadata-free MP4 carrying a persistent visible watermark."""
    if width < 2 or height < 2 or width > 1920 or height > 1920:
        raise ValueError("audio review dimensions must be between 2 and 1920")
    settings = get_settings()
    await _run(
        [
            settings.ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-loop",
            "1",
            "-i",
            str(disclosure_overlay),
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-map_metadata",
            "-1",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-tune",
            "stillimage",
            "-crf",
            "28",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(destination),
        ]
    )
