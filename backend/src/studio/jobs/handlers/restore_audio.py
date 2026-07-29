"""Provider-routed, channel-preserving non-generative audio restoration."""

import asyncio
import uuid

import soundfile as sf

from studio.db.models import Asset, AssetKind, MediaFile
from studio.engines.base import AudioRestorationEngine, EngineTask
from studio.jobs.context import JobContext
from studio.services import assets as assets_svc
from studio.services import audio_restoration
from studio.services.engine_select import select_engine

_INPUT_KINDS = {AssetKind.MASTER_WAV, AssetKind.RESTORED_AUDIO}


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
                "restoration input must be this media's master or restored audio"
            )
        return asset
    return await assets_svc.latest_of_kind(session, media_id, AssetKind.MASTER_WAV)


async def handle_restore_audio(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    raw_params = dict(ctx.job.payload.get("params") or {})
    fixed_preset = ctx.job.payload.get("restoration_preset")
    if fixed_preset:
        raw_params["preset"] = fixed_preset
    try:
        normalized = audio_restoration.normalize_params(raw_params)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from None

    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        source = await _input_asset(session, media_id, raw_params)
        if media is None or source is None:
            raise RuntimeError("media not ingested (no audio master)")
        engine, secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.RESTORATION,
            ctx.settings,
            raw_params.get("engine"),
            project_id=ctx.job.project_id,
            job_id=ctx.job.id,
        )
        stored_params = {
            **normalized,
            "input_asset_id": str(source.id),
            "input_sha256": source.sha256,
        }
        parameter_hash = assets_svc.params_hash(
            engine.id,
            engine.version,
            stored_params,
        )
        cached = await assets_svc.find_cached(
            session,
            media_id,
            AssetKind.RESTORED_AUDIO,
            parameter_hash,
        )
        if cached is not None and not raw_params.get("force"):
            await session.commit()
            await ctx.progress(0.98, "matching restored audio already exists")
            return
        await session.commit()

    assert isinstance(engine, AudioRestorationEngine)
    await ctx.progress(0.08, f"restoring with {engine.id}")
    output = ctx.work_dir / "restored.wav"
    report = await asyncio.to_thread(
        engine.restore,
        ctx.storage.path_for(source.uri),
        output,
        normalized,
        secrets,
    )
    await ctx.progress(0.9, "validating restored audio")
    source_info, output_info = await asyncio.gather(
        asyncio.to_thread(sf.info, str(ctx.storage.path_for(source.uri))),
        asyncio.to_thread(sf.info, str(output)),
    )
    if (
        output_info.samplerate != source_info.samplerate
        or output_info.channels != source_info.channels
        or output_info.frames != source_info.frames
    ):
        raise RuntimeError(
            "restoration provider changed sample rate, channel count, or duration"
        )

    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None:
            raise RuntimeError("media was deleted while restoration was running")
        current_source = await session.get(Asset, source.id)
        if current_source is None:
            raise RuntimeError("restoration input was deleted while processing")
        await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=media.project_id,
            media_file_id=media.id,
            kind=AssetKind.RESTORED_AUDIO,
            src=output,
            ext="wav",
            job=ctx.job,
            engine=engine,
            params=stored_params,
            parents=[current_source],
            meta={
                "content_type": "audio/wav",
                "transformation": "non_generative_audio_restoration",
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
