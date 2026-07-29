"""Deterministic two-pass loudness normalization with immutable evidence."""

import asyncio
import uuid

import soundfile as sf

from studio.db.models import Asset, AssetKind, MediaFile
from studio.jobs.context import JobContext
from studio.media import ffmpeg
from studio.services import assets as assets_svc
from studio.services import loudness

_INPUT_KINDS = {
    AssetKind.MASTER_WAV,
    AssetKind.RESTORED_AUDIO,
    AssetKind.NORMALIZED_AUDIO,
}


async def _input_asset(session, media_id: uuid.UUID, params: dict) -> Asset | None:
    requested = params.get("input_asset_id")
    if requested:
        try:
            asset_id = uuid.UUID(str(requested))
        except ValueError:
            raise RuntimeError("input asset ID must be a UUID") from None
        asset = await session.get(Asset, asset_id)
        if (
            asset is None
            or asset.media_file_id != media_id
            or asset.kind not in _INPUT_KINDS
        ):
            raise RuntimeError(
                "loudness input must be this media's master, restored, or normalized audio"
            )
        return asset
    return await assets_svc.latest_of_kind(session, media_id, AssetKind.MASTER_WAV)


async def handle_normalize_audio(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    raw_params = dict(ctx.job.payload.get("params") or {})
    fixed_preset = ctx.job.payload.get("loudness_preset")
    if fixed_preset:
        raw_params = {
            key: value
            for key, value in raw_params.items()
            if key in {"input_asset_id", "force"}
        }
        raw_params["preset"] = fixed_preset

    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        source = await _input_asset(session, media_id, raw_params)
        if media is None or source is None:
            raise RuntimeError("media not ingested (no audio master)")
        source_path = ctx.storage.path_for(source.uri)
        source_info = await asyncio.to_thread(sf.info, str(source_path))
        try:
            normalized = loudness.normalize_params(
                {
                    key: value
                    for key, value in raw_params.items()
                    if key not in {"input_asset_id", "force"}
                },
                channels=source_info.channels,
            )
        except ValueError as exc:
            raise RuntimeError(str(exc)) from None
        ffmpeg_version = await ffmpeg.version()
        stored_params = {
            **normalized,
            "input_asset_id": str(source.id),
            "input_sha256": source.sha256,
            "ffmpeg_version": ffmpeg_version,
        }
        parameter_hash = assets_svc.params_hash(None, None, stored_params)
        cached = await assets_svc.find_cached(
            session,
            media_id,
            AssetKind.NORMALIZED_AUDIO,
            parameter_hash,
        )
        if cached is not None and not raw_params.get("force"):
            await session.commit()
            await ctx.progress(0.98, "matching loudness render already exists")
            return
        await session.commit()

    targets = {
        "integrated_lufs": float(normalized["integrated_lufs"]),
        "loudness_range_lu": float(normalized["loudness_range_lu"]),
        "true_peak_dbfs": float(normalized["true_peak_dbfs"]),
    }
    await ctx.progress(0.12, "measuring source loudness")
    first_pass = await ffmpeg.measure_loudness(source_path, **targets)
    output = ctx.work_dir / "loudness-normalized.wav"
    await ctx.progress(0.42, "rendering two-pass loudness target")
    await ffmpeg.render_loudness_normalized(
        source_path,
        output,
        sample_rate=source_info.samplerate,
        channels=source_info.channels,
        frames=source_info.frames,
        measured=first_pass,
        **targets,
    )
    await ctx.progress(0.78, "verifying output loudness and topology")
    output_info, verification = await asyncio.gather(
        asyncio.to_thread(sf.info, str(output)),
        ffmpeg.measure_loudness(output, **targets),
    )
    if (
        output_info.samplerate != source_info.samplerate
        or output_info.channels != source_info.channels
        or output_info.frames != source_info.frames
    ):
        raise RuntimeError(
            "loudness renderer changed sample rate, channel count, or duration"
        )
    integrated_delta = verification["input_i"] - targets["integrated_lufs"]
    true_peak_overshoot = verification["input_tp"] - targets["true_peak_dbfs"]
    if abs(integrated_delta) > 1.0:
        raise RuntimeError(
            f"loudness verification missed the integrated target by {integrated_delta:+.2f} LU"
        )
    if true_peak_overshoot > 0.2:
        raise RuntimeError(
            f"loudness verification exceeded the true-peak ceiling by "
            f"{true_peak_overshoot:.2f} dB"
        )

    report = {
        "schema": "identity-media-studio.loudness.v1",
        "preset": normalized["preset"],
        "targets": targets,
        "first_pass": first_pass,
        "verification_pass": verification,
        "integrated_delta_lu": integrated_delta,
        "true_peak_overshoot_db": true_peak_overshoot,
        "ffmpeg_version": ffmpeg_version,
    }
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        current_source = await session.get(Asset, source.id)
        if media is None:
            raise RuntimeError("media was deleted while loudness rendering was running")
        if current_source is None or current_source.sha256 != source.sha256:
            raise RuntimeError("loudness input changed while processing")
        await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=media.project_id,
            media_file_id=media.id,
            kind=AssetKind.NORMALIZED_AUDIO,
            src=output,
            ext="wav",
            job=ctx.job,
            params=stored_params,
            parents=[current_source],
            meta={
                "content_type": "audio/wav",
                "transformation": "two_pass_loudness_normalization",
                "source_asset_id": str(current_source.id),
                "source_sha256": current_source.sha256,
                "preset": normalized["preset"],
                "report": report,
                "sample_rate": output_info.samplerate,
                "channels": output_info.channels,
                "frames": output_info.frames,
                "generative": False,
            },
        )
        await session.commit()
