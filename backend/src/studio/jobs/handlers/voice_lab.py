"""Voice Lab job: uploaded speech or OpenAI TTS -> whole-file RVC WAV."""

import asyncio
import hashlib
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
    VoiceModelEvaluationCandidate,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.base import (
    AsrEngine,
    EmbeddingEngine,
    EngineTask,
    SeparationEngine,
    SpeechEngine,
    VcEngine,
    VoiceProfileData,
)
from studio.jobs.context import JobContext
from studio.media import dsp, ffmpeg
from studio.services import assets as assets_svc
from studio.services import pronunciations, speech_controls, synthetic_audio
from studio.services import voice_model_evaluations as evaluation_svc
from studio.services.engine_select import select_engine


async def _redact_script(ctx: JobContext) -> None:
    async with ctx.session_factory() as session:
        job = await session.get(type(ctx.job), ctx.job.id)
        if job is None:
            return
        sensitive_fields = {
            "script",
            "tts_text",
            "evaluation_reference_text",
        } & set(job.payload or {})
        if sensitive_fields:
            job.payload = {
                **job.payload,
                **{field: "[redacted after dispatch]" for field in sensitive_fields},
            }
            await session.commit()


async def _quality_metrics(
    ctx: JobContext,
    *,
    evaluation: dict,
    output_wav,
    reference_wav,
    output_duration_ms: int,
) -> dict:
    quality_context = dict(evaluation.get("quality_context") or {})
    reference_text = str((ctx.job.payload or {}).get("evaluation_reference_text") or "").strip()
    metrics: dict = {
        "quality_context": quality_context,
        "wer": None,
        "voice_similarity": None,
    }

    if reference_text:
        async with ctx.session_factory() as session:
            asr_engine, asr_secrets = await select_engine(
                session,
                ctx.engines,
                EngineTask.ASR,
                ctx.settings,
                project_id=ctx.job.project_id,
                job_id=ctx.job.id,
            )
        assert isinstance(asr_engine, AsrEngine)
        segments = await asyncio.to_thread(
            asr_engine.transcribe,
            output_wav,
            [],
            {
                "model": "small",
                "language": quality_context.get("language"),
            },
            asr_secrets,
        )
        hypothesis = " ".join(
            str(segment.text or "").strip()
            for segment in segments
            if str(segment.text or "").strip()
        )
        metrics.update(evaluation_svc.word_error_metrics(reference_text, hypothesis))
        metrics["asr_engine"] = {
            "id": asr_engine.id,
            "version": asr_engine.version,
        }
        metrics["reference_text_sha256"] = quality_context.get("reference_text_sha256")
        metrics["hypothesis_sha256"] = hashlib.sha256(hypothesis.encode()).hexdigest()

    if reference_wav is not None:
        reference_audio, reference_rate = dsp.read_wav(reference_wav)
        reference_duration_ms = round(reference_audio.shape[0] / reference_rate * 1000)
        async with ctx.session_factory() as session:
            embedding_engine, embedding_secrets = await select_engine(
                session,
                ctx.engines,
                EngineTask.EMBEDDING,
                ctx.settings,
                project_id=ctx.job.project_id,
                job_id=ctx.job.id,
            )
        assert isinstance(embedding_engine, EmbeddingEngine)
        reference_embedding = await asyncio.to_thread(
            embedding_engine.embed_spans,
            reference_wav,
            [(0, reference_duration_ms)],
            {},
            embedding_secrets,
        )
        output_embedding = await asyncio.to_thread(
            embedding_engine.embed_spans,
            output_wav,
            [(0, output_duration_ms)],
            {},
            embedding_secrets,
        )
        if reference_embedding is None or output_embedding is None:
            raise evaluation_svc.VoiceModelEvaluationError(
                "speaker evaluator could not produce embeddings"
            )
        metrics["voice_similarity"] = evaluation_svc.voice_similarity(
            reference_embedding,
            output_embedding,
        )
        metrics["embedding_engine"] = {
            "id": embedding_engine.id,
            "version": embedding_engine.version,
        }
    else:
        metrics["voice_similarity_status"] = "target_reference_audio_unavailable"
    return metrics


async def handle_voice_lab(ctx: JobContext) -> None:
    render_id = uuid.UUID(ctx.job.payload["render_id"])
    async with ctx.session_factory() as session:
        render = await session.get(VoiceLabRender, render_id)
        if render is None:
            raise RuntimeError(f"Voice Lab render {render_id} not found")
        render.status = RenderStatus.RUNNING
        render.job_id = ctx.job.id
        await events.emit(
            session, "voice_lab", voice_lab_render_id=str(render_id), status="running"
        )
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
        evaluation = dict(params.get("voice_model_evaluation") or {})
        source = (
            await session.get(Asset, render.source_asset_id) if render.source_asset_id else None
        )

        requested_vc = profile.engine_id or "rvc-native"
        vc_engine, vc_secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.VC,
            ctx.settings,
            requested_vc,
            project_id=ctx.job.project_id,
            job_id=ctx.job.id,
        )
        if evaluation:
            await evaluation_svc.validate_model_snapshot(
                session,
                profile,
                dict(evaluation.get("model_snapshot") or {}),
                engine_version=vc_engine.version,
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
        tts_secrets = None
        if render.mode == VoiceLabMode.SCRIPT:
            tts_engine, tts_secrets = await select_engine(
                session,
                ctx.engines,
                EngineTask.TTS,
                ctx.settings,
                "openai-tts",
                project_id=ctx.job.project_id,
                job_id=ctx.job.id,
            )

    assert isinstance(vc_engine, VcEngine)

    if render.mode == VoiceLabMode.SCRIPT:
        assert isinstance(tts_engine, SpeechEngine)
        tts_text = str(ctx.job.payload.get("tts_text") or ctx.job.payload.get("script", "")).strip()
        if not tts_text or tts_text.startswith("[redacted"):
            raise RuntimeError("script text is unavailable")
        pronunciation = pronunciations.provider_resolution(
            dict(params.get("pronunciation") or {}),
            tts_engine.supported_pronunciation_alphabets,
        )
        tts_params = dict(params.get("tts") or {})
        control_resolution = speech_controls.resolve(
            dict(tts_params.pop("speech_controls", {}) or {}),
            custom_instructions=str(tts_params.pop("instructions", "") or ""),
            engine=tts_engine,
        )
        speech_controls.require_supported(control_resolution)
        tts_params.update(control_resolution["provider_parameters"])
        tts_params["speech_control_resolution"] = control_resolution
        hints = pronunciations.provider_hints(
            pronunciation,
            tts_engine.supported_pronunciation_alphabets,
        )
        if hints:
            tts_params["pronunciation_hints"] = hints
        params["tts"] = tts_params
        params["pronunciation"] = pronunciation
        params["speech_controls"] = control_resolution
        await ctx.progress(0.05, "generating carrier speech with OpenAI")
        generated = ctx.work_dir / "openai-carrier.wav"
        await asyncio.to_thread(
            tts_engine.generate,
            tts_text,
            generated,
            tts_params,
            tts_secrets or {},
        )
        carrier_watermark = synthetic_audio.embed(
            generated,
            secret=ctx.settings.secret_key.get_secret_value(),
            disclosure="This audio contains AI-generated carrier speech created by Identity Media Studio.",
            context={
                "operation": "voice_lab_carrier_speech",
                "render_id": str(render_id),
                "voice_profile_id": str(profile.id),
                "tts_engine_id": tts_engine.id,
                "tts_engine_version": tts_engine.version,
            },
        )
        async with ctx.session_factory() as session:
            render = await session.get(VoiceLabRender, render_id)
            render.params = params
            source = await assets_svc.add_asset(
                session,
                ctx.storage,
                project_id=render.project_id,
                media_file_id=None,
                kind=AssetKind.VOICE_LAB_SOURCE,
                src=generated,
                ext="wav",
                job=ctx.job,
                engine=tts_engine,
                params=tts_params,
                meta={
                    "schema": "identity-media-studio.voice-lab-source.v1",
                    "synthetic_media": True,
                    "synthetic_speech": True,
                    "disclosure": carrier_watermark["disclosure"],
                    "synthetic_audio": carrier_watermark,
                    "script_length": int(params.get("script_length") or 0),
                    "pronunciation": pronunciation,
                    "speech_controls": control_resolution,
                },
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
                session,
                ctx.engines,
                EngineTask.SEPARATION,
                ctx.settings,
                project_id=ctx.job.project_id,
                job_id=ctx.job.id,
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
    await asyncio.to_thread(
        vc_engine.convert,
        vocal_path,
        converted_raw,
        profile_data,
        params,
        vc_secrets,
    )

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
    comparison_metrics = evaluation_svc.output_metrics(converted, sample_rate)
    watermark = synthetic_audio.embed(
        mix_path,
        secret=ctx.settings.secret_key.get_secret_value(),
        context={
            "operation": "voice_lab_identity_conversion",
            "render_id": str(render_id),
            "voice_profile_id": str(profile.id),
            "mode": render.mode.value,
            "engine_id": vc_engine.id,
            "engine_version": vc_engine.version,
        },
    )
    if evaluation:
        comparison_metrics.update(
            await _quality_metrics(
                ctx,
                evaluation=evaluation,
                output_wav=mix_path,
                reference_wav=reference_wav,
                output_duration_ms=round(converted.shape[0] / sample_rate * 1000),
            )
        )

    await ctx.progress(0.96, "saving Voice Lab result")
    async with ctx.session_factory() as session:
        render = await session.get(VoiceLabRender, render_id)
        profile = await session.get(VoiceProfile, render.voice_profile_id)
        evaluation = dict((render.params or {}).get("voice_model_evaluation") or {})
        if evaluation:
            await evaluation_svc.validate_model_snapshot(
                session,
                profile,
                dict(evaluation.get("model_snapshot") or {}),
                engine_version=vc_engine.version,
            )
        source = await session.get(Asset, render.source_asset_id)
        output = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=render.project_id,
            media_file_id=None,
            kind=AssetKind.VOICE_LAB_OUTPUT,
            src=mix_path,
            ext="wav",
            job=ctx.job,
            engine=vc_engine,
            params=params,
            parents=[source] if source else None,
            meta={
                "schema": "identity-media-studio.voice-lab-output.v1",
                "synthetic_media": True,
                "synthetic_speech": True,
                "disclosure": watermark["disclosure"],
                "synthetic_audio": watermark,
                "voice_profile": profile.name,
                "mode": render.mode.value,
                "tts_engine": tts_engine.id if tts_engine else None,
                "pronunciation": params.get("pronunciation"),
                "speech_controls": params.get("speech_controls"),
                "isolate_vocals": bool(params.get("isolate_vocals")),
                "voice_model_evaluation": {
                    "evaluation_id": evaluation.get("evaluation_id"),
                    "candidate_id": evaluation.get("candidate_id"),
                    "label": evaluation.get("label"),
                    "input_hash": evaluation.get("input_hash"),
                    "model_fingerprint": (evaluation.get("model_snapshot") or {}).get(
                        "model_fingerprint"
                    ),
                    "automated_metrics": comparison_metrics,
                }
                if evaluation
                else None,
            },
        )
        render.output_asset_id = output.id
        render.engine_id = vc_engine.id
        render.status = RenderStatus.SUCCEEDED
        render.error = None
        render.provenance = {
            "synthetic_audio": watermark,
            "pronunciation": params.get("pronunciation"),
            "speech_controls": params.get("speech_controls"),
            "voice_model_evaluation": {
                "evaluation_id": evaluation.get("evaluation_id"),
                "candidate_id": evaluation.get("candidate_id"),
                "label": evaluation.get("label"),
                "input_hash": evaluation.get("input_hash"),
                "model_fingerprint": (evaluation.get("model_snapshot") or {}).get(
                    "model_fingerprint"
                ),
                "automated_metrics": comparison_metrics,
            }
            if evaluation
            else None,
        }
        if evaluation.get("candidate_id"):
            candidate = await session.get(
                VoiceModelEvaluationCandidate,
                uuid.UUID(str(evaluation["candidate_id"])),
            )
            if candidate is None or candidate.render_id != render.id:
                raise RuntimeError("voice model evaluation candidate changed")
            candidate.automated_metrics = comparison_metrics
        session.add(
            AuditEvent(
                actor=ctx.job.payload.get(
                    "requested_by", f"worker:{ctx.job.worker_id or 'unknown'}"
                ),
                action="voice_lab_render",
                entity_type="voice_lab_render",
                entity_id=str(render.id),
                details={
                    "mode": render.mode.value,
                    "voice_profile": profile.name,
                    "vc_engine": vc_engine.id,
                    "pronunciation": params.get("pronunciation"),
                    "speech_controls": params.get("speech_controls"),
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
