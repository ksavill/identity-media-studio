"""Studio-native RVC dataset, training, indexing, and inference orchestration."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path

import numpy as np
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.core.config import get_settings
from studio.db.models import AssetKind, MediaFile, Segment, Speaker
from studio.media import dsp
from studio.rvc_native.checkpoint import load_checkpoint
from studio.rvc_native.models import ensure
from studio.rvc_native.runtime import ConversionOptions, default_runtime
from studio.services import assets as assets_svc
from studio.services import overlap_diarization
from studio.storage import Storage

TRAIN_SAMPLE_RATE = 40_000
MIN_SLICE_SECONDS = 1.5
MAX_DATASET_SECONDS = 30 * 60


class NativeRvcError(RuntimeError):
    pass


async def _run_module(
    module: str,
    args: list[str],
    *,
    cwd: Path,
    progress=None,
    base: float = 0.0,
    span: float = 0.1,
) -> str:
    """Run a Studio-owned training stage with isolated process/GPU cleanup."""
    environment = os.environ.copy()
    environment.setdefault("TORCHDYNAMO_DISABLE", "1")
    # Librosa registers cache-enabled Numba functions at import time. A deployment
    # may make the virtualenv and the service user's home read-only, so give Numba
    # an explicit cache beneath the process temp directory.
    environment.setdefault(
        "NUMBA_CACHE_DIR",
        str(Path(tempfile.gettempdir()) / "studio-numba-cache"),
    )
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        module,
        *map(str, args),
        cwd=str(cwd),
        env=environment,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    tail: list[str] = []
    last_update = 0.0
    assert proc.stdout is not None
    while line := await proc.stdout.readline():
        # Native libraries occasionally emit embedded NUL bytes while tearing
        # down a failed multiprocessing worker. Keep logs/errors valid for
        # PostgreSQL text columns and downstream JSON encoders.
        text = line.decode(errors="replace").replace("\x00", "\N{REPLACEMENT CHARACTER}").strip()
        if not text:
            continue
        tail.append(text)
        tail = tail[-40:]
        now = time.monotonic()
        if progress and now - last_update > 2:
            last_update = now
            await progress(min(base + span, 0.99), text[:160])
    code = await proc.wait()
    if code != 0:
        raise NativeRvcError(
            f"native RVC stage {module.rsplit('.', 1)[-1]} failed ({code}): {' | '.join(tail[-8:])}"
        )
    if any("Traceback (most recent call last)" in line for line in tail):
        raise NativeRvcError(
            f"native RVC stage {module.rsplit('.', 1)[-1]} failed: {' | '.join(tail[-8:])}"
        )
    return "\n".join(tail)


async def build_dataset(
    session: AsyncSession,
    storage: Storage,
    global_id: uuid.UUID,
    out_dir: Path,
) -> float:
    """Slice usable current-revision speech for one global speaker into mono WAVs."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = (
        await session.execute(
            sa.select(MediaFile.id, Segment)
            .join(Speaker, Speaker.id == Segment.speaker_id)
            .join(MediaFile, MediaFile.current_revision_id == Segment.revision_id)
            .where(
                Speaker.global_speaker_id == global_id,
            )
            .order_by(sa.desc(Segment.end_ms - Segment.start_ms))
            .limit(2000)
        )
    ).all()
    revision_ids = {segment.revision_id for _media_id, segment in rows}
    all_segments = list(
        (
            await session.execute(
                sa.select(Segment).where(Segment.revision_id.in_(revision_ids))
            )
        ).scalars()
    )
    unsafe_ids = {
        all_segments[index].id
        for index in overlap_diarization.unsafe_speaker_audio_indexes(all_segments)
    }

    cache: dict[uuid.UUID, tuple[np.ndarray, int] | None] = {}
    total = 0.0
    count = 0
    for media_id, segment in rows:
        if segment.id in unsafe_ids:
            continue
        start_ms, end_ms = segment.start_ms, segment.end_ms
        if (end_ms - start_ms) / 1000 < MIN_SLICE_SECONDS or total >= MAX_DATASET_SECONDS:
            continue
        if media_id not in cache:
            master = await assets_svc.latest_of_kind(session, media_id, AssetKind.MASTER_WAV)
            if master is None:
                cache[media_id] = None
            else:
                data, sample_rate = dsp.read_wav(storage.path_for(master.uri))
                cache[media_id] = (data, sample_rate)
        entry = cache[media_id]
        if entry is None:
            continue
        data, sample_rate = entry
        if segment.channel_index is not None:
            if not 0 <= segment.channel_index < data.shape[1]:
                continue
            segment_audio = data[:, segment.channel_index : segment.channel_index + 1]
        else:
            segment_audio = data.mean(axis=1, keepdims=True)
        start = int(start_ms / 1000 * sample_rate)
        end = min(int(end_ms / 1000 * sample_rate), segment_audio.shape[0])
        if end <= start:
            continue
        dsp.write_wav(
            out_dir / f"slice_{count:04d}.wav",
            segment_audio[start:end],
            sample_rate,
        )
        total += (end - start) / sample_rate
        count += 1
    return round(total, 2)


def _training_root(model_name: str) -> tuple[Path, Path]:
    root = get_settings().data_dir / "training" / "rvc"
    experiment = root / "logs" / model_name
    experiment.mkdir(parents=True, exist_ok=True)
    return root, experiment


def _trained_artifacts(experiment: Path) -> tuple[Path, Path]:
    weights = [path for path in experiment.glob("*.pth") if not path.name.startswith(("G_", "D_"))]
    indexes = list(experiment.glob("*.index"))
    if not weights:
        raise NativeRvcError(f"native training produced no inference weight in {experiment}")
    if not indexes:
        raise NativeRvcError(f"native training produced no retrieval index in {experiment}")
    return (
        max(weights, key=lambda path: path.stat().st_mtime_ns),
        max(indexes, key=lambda path: path.stat().st_mtime_ns),
    )


def _verify_training_epoch(experiment: Path, requested_epoch: int) -> Path:
    weights = [path for path in experiment.glob("*.pth") if not path.name.startswith(("G_", "D_"))]
    if not weights:
        raise NativeRvcError("native training produced no inference checkpoint")
    weight = max(weights, key=lambda path: path.stat().st_mtime_ns)
    payload, _ = load_checkpoint(weight)
    actual_epoch = int(payload.get("epoch", 0))
    if actual_epoch < requested_epoch:
        raise NativeRvcError(
            f"native training stopped at epoch {actual_epoch}; requested {requested_epoch}"
        )
    return weight


async def train(
    *,
    model_name: str,
    dataset_dir: Path,
    epochs: int,
    batch_size: int,
    progress,
) -> tuple[Path, Path]:
    """Run preprocess → RMVPE/ContentVec extraction → resumable train → FAISS index."""
    if not 1 <= epochs <= 10_000:
        raise NativeRvcError("epochs must be between 1 and 10000")
    if not 1 <= batch_size <= 128:
        raise NativeRvcError("batch_size must be between 1 and 128")
    await progress(0.06, "native RVC: verifying model assets")
    installed = await asyncio.to_thread(ensure, training=True)
    root, experiment = _training_root(model_name)

    await progress(0.10, "native RVC: preprocessing dataset")
    await _run_module(
        "studio.rvc_native.train.preprocess.preprocess",
        [
            str(experiment),
            str(dataset_dir),
            str(TRAIN_SAMPLE_RATE),
            "8",
            "Automatic",
            "False",
            "False",
            "0.7",
            "3.0",
            "0.3",
            "post",
        ],
        cwd=root,
        progress=progress,
        base=0.10,
        span=0.10,
    )
    await progress(0.22, "native RVC: extracting RMVPE pitch and ContentVec features")
    await _run_module(
        "studio.rvc_native.train.extract.extract",
        [str(experiment), "rmvpe", "8", "0", str(TRAIN_SAMPLE_RATE), "contentvec", "None", "0"],
        cwd=root,
        progress=progress,
        base=0.22,
        span=0.18,
    )
    await progress(0.42, f"native RVC: training or resuming through epoch {epochs}")
    save_every = min(max(epochs // 2, 1), 100)
    await _run_module(
        "studio.rvc_native.train.train",
        [
            model_name,
            str(save_every),
            str(epochs),
            str(installed["hifigan_g_40k"]),
            str(installed["hifigan_d_40k"]),
            "0",
            str(batch_size),
            str(TRAIN_SAMPLE_RATE),
            "True",
            "True",
            "False",
            "False",
            "50",
            "False",
            "HiFi-GAN",
            "False",
        ],
        cwd=root,
        progress=progress,
        base=0.42,
        span=0.45,
    )
    await asyncio.to_thread(_verify_training_epoch, experiment, epochs)
    await progress(0.90, "native RVC: building retrieval index")
    await _run_module(
        "studio.rvc_native.train.process.extract_index",
        [str(experiment), "Auto"],
        cwd=root,
        progress=progress,
        base=0.90,
        span=0.05,
    )
    return _trained_artifacts(experiment)


async def infer(
    src_wav: Path,
    out_wav: Path,
    model_path: Path,
    index_path: Path | None,
    params: dict,
) -> None:
    """Compatibility async API backed by the persistent native batch runtime."""
    try:
        ConversionOptions.from_params(params)
        await asyncio.to_thread(
            default_runtime().convert_many,
            [(src_wav, out_wav)],
            model_path=model_path,
            index_path=index_path,
            params=params,
        )
    except ValueError as exc:
        raise NativeRvcError(str(exc)) from None
