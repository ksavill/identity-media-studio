"""Multilingual dubbing from aligned translations."""

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime

import numpy as np

from studio import events
from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    DubbingRender,
    MediaFile,
    MediaKind,
    RenderStatus,
    VoiceProfile,
)
from studio.engines.base import (
    EngineTask,
    SpeechEngine,
    VcEngine,
    VoiceProfileData,
)
from studio.jobs.context import JobContext
from studio.media import dsp, ffmpeg
from studio.services import assets as assets_svc
from studio.services import dubbing, pronunciations, speech_controls, synthetic_audio
from studio.services.engine_select import select_engine

SAMPLE_RATE = 48_000
CHANNELS = 2
FADE_MS = 10


async def _fail(ctx: JobContext, render_id: uuid.UUID, error: str) -> None:
    async with ctx.session_factory() as session:
        render = await session.get(DubbingRender, render_id)
        if render is not None:
            render.status = RenderStatus.FAILED
            render.error = error[:2000]
            await events.emit(
                session,
                "render",
                render_id=str(render.id),
                render_type="dubbing",
                status="failed",
                error=render.error,
            )
            await session.commit()


def _assignment_input(render: DubbingRender) -> list[dict]:
    return [
        {
            "speaker_id": item["speaker_id"],
            "voice_profile_id": item["voice_profile_id"],
            "carrier_voice": item["carrier_voice"],
        }
        for item in render.voice_assignments
    ]


def _render_params(render: DubbingRender) -> dict:
    return {
        key: render.params.get(key)
        for key in (
            "background_mode",
            "background_gain",
            "dialogue_gain",
            "instructions",
            "speech_controls",
            "tts_engine",
        )
    }


def _fade(signal: np.ndarray, frames: int) -> np.ndarray:
    count = min(round(FADE_MS * SAMPLE_RATE / 1000), frames // 2)
    if count <= 0:
        return signal
    envelope = np.ones(frames, dtype=np.float32)
    envelope[:count] = np.linspace(0, 1, count, dtype=np.float32)
    envelope[-count:] = np.linspace(1, 0, count, dtype=np.float32)
    return signal * envelope[:, None]


async def handle_dubbing(ctx: JobContext) -> None:
    render_id = uuid.UUID(ctx.job.payload["dubbing_render_id"])
    async with ctx.session_factory() as session:
        render = await session.get(DubbingRender, render_id)
        if render is None:
            raise RuntimeError(f"dubbing render {render_id} not found")
        render.status = RenderStatus.RUNNING
        render.job_id = ctx.job.id
        render.error = None
        await events.emit(
            session,
            "render",
            render_id=str(render.id),
            render_type="dubbing",
            status="running",
        )
        await session.commit()
    try:
        await _run(ctx, render_id)
    except Exception as exc:
        await _fail(ctx, render_id, str(exc))
        raise


async def _run(ctx: JobContext, render_id: uuid.UUID) -> None:
    async with ctx.session_factory() as session:
        render = await session.get(DubbingRender, render_id)
        media = await session.get(MediaFile, render.media_file_id)
        translation = await session.get(Asset, render.translation_asset_id)
        if media is None or translation is None:
            raise RuntimeError("dubbing source records are unavailable")
        try:
            plan = await dubbing.build_plan(
                session,
                ctx.storage,
                media=media,
                translation_asset=translation,
                assignments=_assignment_input(render),
                params=_render_params(render),
                pronunciation_snapshot=dict(render.params.get("pronunciation_snapshot") or {}),
            )
        except dubbing.DubbingPlanError as exc:
            raise RuntimeError(str(exc)) from None
        if plan.plan["input_hash"] != render.input_hash:
            raise RuntimeError("dubbing inputs changed; create a new render")
        tts_engine, tts_secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.TTS,
            ctx.settings,
            plan.plan["params"].get("tts_engine"),
            project_id=render.project_id,
            job_id=ctx.job.id,
            routing_context={
                "operation": "multilingual_dubbing",
                "target_language": render.target_language,
                "segment_count": plan.plan["translated_segment_count"],
                "identity_count": len(plan.plan["assignments"]),
            },
        )
        source_asset = await session.get(
            Asset,
            uuid.UUID(plan.plan["source_asset_id"]),
        )
        background_asset = (
            await session.get(
                Asset,
                uuid.UUID(plan.plan["background_asset_id"]),
            )
            if plan.plan["background_asset_id"]
            else None
        )
        if (
            source_asset is None
            or source_asset.sha256 != plan.plan["source_asset_sha256"]
            or (
                background_asset is not None
                and background_asset.sha256 != plan.plan["background_asset_sha256"]
            )
        ):
            raise RuntimeError("dubbing source asset checksums changed")
        await session.commit()
    if not isinstance(tts_engine, SpeechEngine):
        raise RuntimeError("selected dubbing TTS provider violates its engine contract")
    control_resolution = speech_controls.resolve(
        plan.plan["params"].get("speech_controls"),
        custom_instructions=plan.plan["params"].get("instructions", ""),
        engine=tts_engine,
    )
    speech_controls.require_supported(control_resolution)

    vc_engines: dict[str, tuple[VcEngine, dict]] = {}
    profile_data: dict[str, VoiceProfileData] = {}
    async with ctx.session_factory() as session:
        for assignment in plan.plan["assignments"]:
            profile = await session.get(
                VoiceProfile,
                uuid.UUID(assignment["voice_profile_id"]),
            )
            if (
                profile is None
                or str(profile.identity_id) != assignment["identity_id"]
                or profile.engine_id != assignment["voice_profile_engine"]
                or profile.updated_at.isoformat() != assignment["voice_profile_updated_at"]
            ):
                raise RuntimeError(
                    f"voice profile for {assignment['identity_name']} changed"
                )
            if profile.engine_id not in vc_engines:
                engine, secrets = await select_engine(
                    session,
                    ctx.engines,
                    EngineTask.VC,
                    ctx.settings,
                    profile.engine_id,
                    project_id=render.project_id,
                    job_id=ctx.job.id,
                    routing_context={
                        "operation": "multilingual_dubbing",
                        "identity_id": assignment["identity_id"],
                        "voice_profile_id": assignment["voice_profile_id"],
                        "target_language": render.target_language,
                    },
                )
                if not isinstance(engine, VcEngine):
                    raise RuntimeError(
                        f"{profile.engine_id} violates the voice-conversion contract"
                    )
                vc_engines[profile.engine_id] = (engine, secrets)
            reference_wav = None
            if profile.reference_asset_ids:
                reference = await session.get(
                    Asset,
                    uuid.UUID(str(profile.reference_asset_ids[0])),
                )
                if reference is not None:
                    reference_wav = ctx.storage.path_for(reference.uri)
            profile_data[str(profile.id)] = VoiceProfileData(
                id=str(profile.id),
                name=profile.name,
                reference_wav=reference_wav,
                artifacts=dict(profile.artifacts or {}),
            )
        await session.commit()

    duration_ms = int(plan.plan["media_duration_ms"])
    total_frames = round(duration_ms * SAMPLE_RATE / 1000)
    background_mode = plan.plan["params"]["background_mode"]
    if background_mode == "instrumental":
        if background_asset is None:
            raise RuntimeError("instrumental background is unavailable")
        bed_path = ctx.work_dir / "instrumental-48k-stereo.wav"
        await ffmpeg.transcode_wav(
            ctx.storage.path_for(background_asset.uri),
            bed_path,
            SAMPLE_RATE,
            CHANNELS,
        )
        mix, rate = dsp.read_wav(bed_path)
        if rate != SAMPLE_RATE:
            raise RuntimeError("instrumental stem conversion returned the wrong rate")
        mix = dsp.fit_length(mix, total_frames)
        mix *= float(plan.plan["params"]["background_gain"])
    else:
        mix = np.zeros((total_frames, CHANNELS), dtype=np.float32)

    assignment_by_speaker = {item["speaker_id"]: item for item in plan.plan["assignments"]}
    segment_evidence: list[dict] = []
    all_matched: set[str] = set()
    all_unapplied: set[str] = set()
    await ctx.progress(0.04, "preparing dubbing segments")
    segment_total = len(plan.translated_segments)
    for index, segment in enumerate(plan.translated_segments):
        assignment = assignment_by_speaker[segment["speaker_id"]]
        resolved_text, pronunciation = pronunciations.resolve(
            segment["translated_text"],
            language=render.target_language,
            snapshot=plan.plan["pronunciation_snapshot"],
        )
        pronunciation = pronunciations.provider_resolution(
            pronunciation,
            tts_engine.supported_pronunciation_alphabets,
        )
        all_matched.update(pronunciation["matched_entry_ids"])
        all_unapplied.update(pronunciation["unapplied_phoneme_entry_ids"])
        tts_params = {
            "voice": assignment["carrier_voice"],
            "language": render.target_language,
            **control_resolution["provider_parameters"],
            "speech_control_resolution": control_resolution,
        }
        hints = pronunciations.provider_hints(
            pronunciation,
            tts_engine.supported_pronunciation_alphabets,
        )
        if hints:
            tts_params["pronunciation_hints"] = hints
        prefix = ctx.work_dir / f"dub-{index:05d}"
        carrier = prefix.with_suffix(".carrier.wav")
        normalized = prefix.with_suffix(".normalized.wav")
        converted = prefix.with_suffix(".converted.wav")
        fitted = prefix.with_suffix(".fitted.wav")
        await asyncio.to_thread(
            tts_engine.generate,
            resolved_text,
            carrier,
            tts_params,
            tts_secrets,
        )
        await ffmpeg.transcode_wav(carrier, normalized, SAMPLE_RATE, 1)
        vc_engine, vc_secrets = vc_engines[assignment["voice_profile_engine"]]
        await asyncio.to_thread(
            vc_engine.convert,
            normalized,
            converted,
            profile_data[assignment["voice_profile_id"]],
            {
                "f0_method": "rmvpe",
                "pitch_shift_semitones": 0,
                "dubbing": True,
                "target_language": render.target_language,
            },
            vc_secrets,
        )
        target_duration_ms = segment["end_ms"] - segment["start_ms"]
        fit = await ffmpeg.fit_audio_duration(
            converted,
            fitted,
            duration_ms=target_duration_ms,
            sample_rate=SAMPLE_RATE,
            channels=1,
        )
        voice, rate = dsp.read_wav(fitted)
        if rate != SAMPLE_RATE:
            raise RuntimeError("duration-fitted dubbing audio has the wrong sample rate")
        start_frame = round(segment["start_ms"] * SAMPLE_RATE / 1000)
        end_frame = round(segment["end_ms"] * SAMPLE_RATE / 1000)
        frames = end_frame - start_frame
        voice = dsp.fit_length(voice, frames)
        voice = dsp.to_channels(voice, CHANNELS)
        voice = _fade(voice, frames)
        safe_end = min(end_frame, total_frames)
        if safe_end <= start_frame:
            raise RuntimeError("translated segment falls outside the media duration")
        mix[start_frame:safe_end] += voice[: safe_end - start_frame] * float(
            plan.plan["params"]["dialogue_gain"]
        )
        segment_evidence.append(
            {
                "source_segment_id": segment["source_segment_id"],
                "translation_id": segment["translation_id"],
                "speaker_id": segment["speaker_id"],
                "identity_id": assignment["identity_id"],
                "voice_profile_id": assignment["voice_profile_id"],
                "start_ms": segment["start_ms"],
                "end_ms": segment["end_ms"],
                "translated_text_sha256": hashlib.sha256(
                    segment["translated_text"].encode()
                ).hexdigest(),
                "resolved_text_sha256": hashlib.sha256(resolved_text.encode()).hexdigest(),
                "pronunciation_entry_ids": pronunciation["matched_entry_ids"],
                "speech_controls_sha256": control_resolution[
                    "compiled_instructions_sha256"
                ],
                "tempo_fit": fit,
            }
        )
        await ctx.progress(
            0.08 + 0.78 * ((index + 1) / segment_total),
            f"dubbed segment {index + 1} of {segment_total}",
        )

    peak_before = float(np.max(np.abs(mix))) if mix.size else 0
    gain_applied = 1.0
    if peak_before > 0.98:
        gain_applied = 0.98 / peak_before
        mix *= gain_applied
    mix = np.clip(mix, -1, 1)
    audio_output = ctx.work_dir / "dub.wav"
    dsp.write_wav(audio_output, mix, SAMPLE_RATE)
    watermark = synthetic_audio.embed(
        audio_output,
        secret=ctx.settings.secret_key.get_secret_value(),
        disclosure=(
            f"This media contains synthetic speech dubbed into "
            f"{render.target_language} with Identity Media Studio."
        ),
        context={
            "operation": "multilingual_dubbing",
            "render_id": str(render_id),
            "media_file_id": str(render.media_file_id),
            "source_revision_id": str(render.source_revision_id),
            "input_hash": render.input_hash,
            "target_language": render.target_language,
            "voice_assignments": render.voice_assignments,
        },
    )
    if media.kind == MediaKind.VIDEO:
        final_output = ctx.work_dir / "dub.mp4"
        await ffmpeg.mux_video_with_audio(
            ctx.storage.path_for(source_asset.uri),
            audio_output,
            final_output,
            duration_ms=duration_ms,
        )
        output_kind = AssetKind.DUBBED_MEDIA
        extension = "mp4"
    else:
        final_output = audio_output
        output_kind = AssetKind.DUBBED_AUDIO
        extension = "wav"
    output_probe = await ffmpeg.probe(final_output)
    output_duration = ffmpeg.duration_ms(output_probe)
    if output_duration is None or abs(output_duration - duration_ms) > 50:
        raise RuntimeError("dubbing output duration does not match the source media")

    pronunciation_summary = {
        "dictionary_revision": plan.plan["pronunciation_snapshot"]["revision"],
        "dictionary_fingerprint": plan.plan["pronunciation_snapshot"]["fingerprint"],
        "matched_entry_ids": sorted(all_matched),
        "unapplied_phoneme_entry_ids": sorted(all_unapplied),
        "provider_supported_phoneme_alphabets": sorted(
            tts_engine.supported_pronunciation_alphabets
        ),
    }
    await ctx.progress(0.94, "saving dubbing output")
    async with ctx.session_factory() as session:
        render = await session.get(DubbingRender, render_id)
        media = await session.get(MediaFile, render.media_file_id)
        translation = await session.get(Asset, render.translation_asset_id)
        source = await session.get(Asset, source_asset.id)
        background = (
            await session.get(Asset, background_asset.id) if background_asset is not None else None
        )
        if (
            media is None
            or translation is None
            or source is None
            or media.current_revision_id != render.source_revision_id
            or translation.sha256 != plan.plan["translation_sha256"]
            or source.sha256 != plan.plan["source_asset_sha256"]
            or (
                background is not None and background.sha256 != plan.plan["background_asset_sha256"]
            )
        ):
            raise RuntimeError("dubbing inputs changed before output commit")
        parents = [source, translation]
        if background is not None:
            parents.append(background)
        output = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=render.project_id,
            media_file_id=render.media_file_id,
            kind=output_kind,
            src=final_output,
            ext=extension,
            job=ctx.job,
            engine=tts_engine,
            params={
                "input_hash": render.input_hash,
                **plan.plan["params"],
                "pronunciation_fingerprint": pronunciation_summary["dictionary_fingerprint"],
            },
            parents=parents,
            meta={
                "schema": "identity-media-studio.dubbing-output.v1",
                "synthetic_media": True,
                "synthetic_speech": True,
                "synthetic_identity": True,
                "disclosure": watermark["disclosure"],
                "synthetic_audio": watermark,
                "source_media_id": str(media.id),
                "source_revision_id": str(render.source_revision_id),
                "translation_asset_id": str(translation.id),
                "translation_sha256": translation.sha256,
                "target_language": render.target_language,
                "input_hash": render.input_hash,
                "voice_assignments": render.voice_assignments,
                "tts_engine": {
                    "id": tts_engine.id,
                    "version": tts_engine.version,
                },
                "vc_engines": sorted(vc_engines),
                "background_mode": background_mode,
                "duration_ms": duration_ms,
                "segment_count": len(segment_evidence),
                "segment_evidence": segment_evidence,
                "pronunciation": pronunciation_summary,
                "speech_controls": control_resolution,
                "peak_management": {
                    "peak_before": peak_before,
                    "gain_applied": gain_applied,
                },
            },
        )
        render.output_asset_id = output.id
        render.status = RenderStatus.SUCCEEDED
        render.error = None
        render.provenance = {
            **dict(render.provenance or {}),
            "synthetic_audio": watermark,
            "output_asset_id": str(output.id),
            "output_sha256": output.sha256,
            "tts_engine": {"id": tts_engine.id, "version": tts_engine.version},
            "vc_engines": sorted(vc_engines),
            "pronunciation": pronunciation_summary,
            "speech_controls": control_resolution,
            "segment_count": len(segment_evidence),
            "completed_at": datetime.now(UTC).isoformat(),
        }
        session.add(
            AuditEvent(
                actor=ctx.job.payload.get(
                    "requested_by",
                    f"worker:{ctx.job.worker_id or 'unknown'}",
                ),
                action="dubbing_completed",
                entity_type="dubbing_render",
                entity_id=str(render.id),
                details={
                    "input_hash": render.input_hash,
                    "output_asset_id": str(output.id),
                    "output_sha256": output.sha256,
                    "identity_ids": [item["identity_id"] for item in render.voice_assignments],
                    "voice_profile_ids": [
                        item["voice_profile_id"] for item in render.voice_assignments
                    ],
                    "target_language": render.target_language,
                    "segment_count": len(segment_evidence),
                },
            )
        )
        await events.emit(
            session,
            "render",
            render_id=str(render.id),
            render_type="dubbing",
            status="succeeded",
            output_asset_id=str(output.id),
        )
        await session.commit()
