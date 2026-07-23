"""Voice Lab job: uploaded speech or OpenAI TTS -> whole-file RVC WAV."""

import asyncio
import uuid

import numpy as np

from studio import events
from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    RenderStatus,
    VoiceLabMode,
    VoiceLabRender,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.base import (
    EngineTask,
    SeparationEngine,
    SpeechEngine,
    VcEngine,
    VoiceProfileData,
)
from studio.jobs.context import JobContext
from studio.media import dsp, ffmpeg
from studio.services import assets as assets_svc
from studio.services.engine_select import select_engine


async def _redact_script(ctx: JobContext) -> None:
    async with ctx.session_factory() as session:
        job = await session.get(type(ctx.job), ctx.job.id)
        if job is not None and "script" in (job.payload or {}):
            job.payload = {**job.payload, "script": "[redacted after dispatch]"}
            await session.commit()


async def handle_voice_lab(ctx: JobContext) -> None:
    render_id = uuid.UUID(ctx.job.payload["render_id"])
    async with ctx.session_factory() as session:
        render = await session.get(VoiceLabRender, render_id)
        if render is None:
            raise RuntimeError(f"Voice Lab render {render_id} not found")
        render.status = RenderStatus.RUNNING
        render.job_id = ctx.job.id
        await events.emit(session, "voice_lab", voice_lab_render_id=str(render_id), status="running")
        await session.commit()

    try:
        await _run(ctx, render_id)
    except Exception as exc:
        async with ctx.session_factory() as session:
            render = await session.get(VoiceLabRender, render_id)
            if render is not None:
                render.status = RenderStatus.FAILED
                render.error = str(exc)[:2000]
                await events.emit(
                    session,
                    "voice_lab",
                    voice_lab_render_id=str(render_id),
                    status="failed",
                    error=render.error,
                )
                await session.commit()
        raise
    finally:
        await _redact_script(ctx)


async def _run(ctx: JobContext, render_id: uuid.UUID) -> None:
    async with ctx.session_factory() as session:
        render = await session.get(VoiceLabRender, render_id)
        profile = await session.get(VoiceProfile, render.voice_profile_id)
        if profile is None or profile.status != VoiceProfileStatus.READY:
            raise RuntimeError("target voice profile is unavailable or not ready")
        params = dict(render.params or {})
        source = await session.get(Asset, render.source_asset_id) if render.source_asset_id else None

        requested_vc = profile.engine_id or "rvc-native"
        vc_engine, secrets = await select_engine(
            session, ctx.engines, EngineTask.VC, ctx.settings, requested_vc
        )
        reference_wav = None
        if profile.reference_asset_ids:
            ref_asset = await session.get(Asset, uuid.UUID(str(profile.reference_asset_ids[0])))
            if ref_asset is not None:
                reference_wav = ctx.storage.path_for(ref_asset.uri)
        profile_data = VoiceProfileData(
            id=str(profile.id),
            name=profile.name,
            reference_wav=reference_wav,
            artifacts=profile.artifacts or {},
        )

        tts_engine = None
        if render.mode == VoiceLabMode.SCRIPT:
            tts_engine, secrets = await select_engine(
                session, ctx.engines, EngineTask.TTS, ctx.settings, "openai-tts"
            )

    assert isinstance(vc_engine, VcEngine)

    if render.mode == VoiceLabMode.SCRIPT:
        assert isinstance(tts_engine, SpeechEngine)
        script = str(ctx.job.payload.get("script", "")).strip()
        if not script or script.startswith("[redacted"):
            raise RuntimeError("script text is unavailable")
        await ctx.progress(0.05, "generating carrier speech with OpenAI")
        generated = ctx.work_dir / "openai-carrier.wav"
        await asyncio.to_thread(tts_engine.generate, script, generated, params.get("tts", {}), secrets)
        async with ctx.session_factory() as session:
            render = await session.get(VoiceLabRender, render_id)
            source = await assets_svc.add_asset(
                session,
                ctx.storage,
                project_id=None,
                media_file_id=None,
                kind=AssetKind.VOICE_LAB_SOURCE,
                src=generated,
                ext="wav",
                job=ctx.job,
                engine=tts_engine,
                params=params.get("tts", {}),
                meta={"synthetic_speech": True, "script_length": len(script)},
            )
            render.source_asset_id = source.id
            await session.commit()
    elif source is None:
        raise RuntimeError("uploaded Voice Lab source is missing")

    assert source is not None
    source_path = ctx.storage.path_for(source.uri)
    await ctx.progress(0.18, "normalizing source audio")
    probe = await ffmpeg.probe(source_path)
    if ffmpeg.audio_stream(probe) is None:
        raise RuntimeError("Voice Lab source has no audio stream")
    normalized = ctx.work_dir / "source-normalized.wav"
    await ffmpeg.transcode_wav(source_path, normalized, 48_000, 1)

    vocal_path = normalized
    instrumental_path = None
    if bool(params.get("isolate_vocals")):
        async with ctx.session_factory() as session:
            separation_engine, separation_secrets = await select_engine(
                session, ctx.engines, EngineTask.SEPARATION, ctx.settings
            )
        assert isinstance(separation_engine, SeparationEngine)
        await ctx.progress(0.28, f"isolating vocals with {separation_engine.id}")
        stems_dir = ctx.work_dir / "stems"
        stems_dir.mkdir(parents=True, exist_ok=True)
        stems = await asyncio.to_thread(
            separation_engine.separate,
            normalized,
            stems_dir,
            {},
            separation_secrets,
        )
        vocal_path = stems["vocals"]
        instrumental_path = stems["instrumental"]

    await ctx.progress(0.48, f"converting full file with {vc_engine.id}")
    converted_raw = ctx.work_dir / "converted-raw.wav"
    await asyncio.to_thread(vc_engine.convert, vocal_path, converted_raw, profile_data, params, secrets)

    vocal, sample_rate = dsp.read_wav(vocal_path)
    converted, converted_rate = dsp.read_wav(converted_raw)
    if converted_rate != sample_rate:
        raise RuntimeError(
            f"voice converter returned {converted_rate} Hz for {sample_rate} Hz input"
        )
    converted = dsp.to_channels(converted, vocal.shape[1])
    converted = dsp.fit_length(converted, vocal.shape[0])
    converted = dsp.match_rms(converted, dsp.rms(vocal))

    if instrumental_path is not None:
        instrumental, instrumental_rate = dsp.read_wav(instrumental_path)
        if instrumental_rate != sample_rate:
            raise RuntimeError("separator returned mismatched stem sample rates")
        instrumental = dsp.to_channels(instrumental, converted.shape[1])
        instrumental = dsp.fit_length(instrumental, converted.shape[0])
        converted = np.clip(converted + instrumental, -1.0, 1.0)

    mix_path = ctx.work_dir / "voice-lab-mix.wav"
    dsp.write_wav(mix_path, converted, sample_rate)

    await ctx.progress(0.96, "saving Voice Lab result")
    async with ctx.session_factory() as session:
        render = await session.get(VoiceLabRender, render_id)
        profile = await session.get(VoiceProfile, render.voice_profile_id)
        source = await session.get(Asset, render.source_asset_id)
        output = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=None,
            media_file_id=None,
            kind=AssetKind.VOICE_LAB_OUTPUT,
            src=mix_path,
            ext="wav",
            job=ctx.job,
            engine=vc_engine,
            params=params,
            parents=[source] if source else None,
            meta={
                "synthetic_speech": True,
                "voice_profile": profile.name,
                "consent_type": profile.consent_type.value,
                "mode": render.mode.value,
                "tts_engine": tts_engine.id if tts_engine else None,
                "isolate_vocals": bool(params.get("isolate_vocals")),
            },
        )
        render.output_asset_id = output.id
        render.engine_id = vc_engine.id
        render.status = RenderStatus.SUCCEEDED
        render.error = None
        session.add(
            AuditEvent(
                action="voice_lab_render",
                entity_type="voice_lab_render",
                entity_id=str(render.id),
                details={
                    "mode": render.mode.value,
                    "voice_profile": profile.name,
                    "consent_type": profile.consent_type.value,
                    "vc_engine": vc_engine.id,
                },
            )
        )
        await events.emit(
            session,
            "voice_lab",
            voice_lab_render_id=str(render.id),
            status="succeeded",
        )
        await session.commit()
