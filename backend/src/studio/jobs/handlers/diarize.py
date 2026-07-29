"""Diarization (and the fused diarize+transcribe path) → new auto segment revision."""

import asyncio
import json
import uuid
from dataclasses import dataclass

from studio.db.models import Asset, AssetKind, JobType, Lane, MediaFile
from studio.engines.base import (
    AlignmentEngine,
    DiarizationEngine,
    EngineTask,
    FusedDiarizeTranscribeEngine,
    SegmentDraft,
)
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.media import ffmpeg
from studio.services import assets as assets_svc
from studio.services import channel_audio, overlap_diarization
from studio.services import segments as segments_svc
from studio.services.engine_select import select_engine


async def _analysis_input(session, ctx: JobContext, media_id: uuid.UUID):
    """Vocal stem when present (isolate-then-diarize flow), else the proxy."""
    stem = await assets_svc.latest_of_kind(session, media_id, AssetKind.VOCAL_STEM)
    if stem is not None:
        return stem
    proxy = await assets_svc.latest_of_kind(session, media_id, AssetKind.PROXY_WAV)
    if proxy is None:
        raise RuntimeError("media not ingested (no proxy asset)")
    return proxy


@dataclass(frozen=True)
class AnalysisInput:
    asset: Asset
    channel_index: int | None = None
    channel_label: str | None = None


async def _analysis_inputs(
    session,
    ctx: JobContext,
    media_id: uuid.UUID,
    params: dict,
) -> list[AnalysisInput]:
    mode = channel_audio.normalize_channel_mode(params.get("channel_mode"))
    master = await assets_svc.latest_of_kind(session, media_id, AssetKind.MASTER_WAV)
    if master is None:
        return [AnalysisInput(await _analysis_input(session, ctx, media_id))]
    labels = (master.meta or {}).get("channel_labels")
    if not (
        isinstance(labels, list)
        and labels
        and all(isinstance(label, str) for label in labels)
    ):
        probe = await ffmpeg.probe(ctx.storage.path_for(master.uri))
        stream = ffmpeg.audio_stream(probe)
        labels = channel_audio.source_channel_labels(stream or {})
    labels = [str(label) for label in labels]
    if not 1 <= len(labels) <= channel_audio.MAX_AUDIO_CHANNELS:
        raise RuntimeError(
            f"audio master describes {len(labels)} channels; supported range is "
            f"1-{channel_audio.MAX_AUDIO_CHANNELS}"
        )
    labels = [
        channel_audio.validate_channel_evidence(index, label)[1] or label
        for index, label in enumerate(labels)
    ]
    per_channel = mode == "per_channel" or (mode == "auto" and len(labels) > 2)
    if not per_channel or len(labels) == 1:
        return [AnalysisInput(await _analysis_input(session, ctx, media_id))]

    existing = {
        int(asset.meta["channel_index"]): asset
        for asset in await channel_audio.channel_assets(session, media_id)
        if (
            isinstance((asset.meta or {}).get("channel_index"), int)
            and not isinstance((asset.meta or {}).get("channel_index"), bool)
            and (asset.meta or {}).get("source_master_sha256") == master.sha256
        )
    }
    for index, label in enumerate(labels):
        if index in existing:
            continue
        await ctx.progress(
            0.03 + 0.04 * (index + 1) / len(labels),
            f"extracting {label}",
        )
        path = ctx.work_dir / f"channel-{index + 1:02d}.wav"
        await ffmpeg.transcode_wav_channel(
            ctx.storage.path_for(master.uri),
            path,
            sample_rate=16_000,
            channel_index=index,
        )
        existing[index] = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=master.project_id,
            media_file_id=media_id,
            kind=AssetKind.AUDIO_CHANNEL,
            src=path,
            ext="wav",
            job=ctx.job,
            parents=[master],
            meta={
                "content_type": "audio/wav",
                "sample_rate": 16_000,
                "channels": 1,
                "channel_index": index,
                "channel_number": index + 1,
                "channel_label": label,
                "source_channels": len(labels),
                "source_master_sha256": master.sha256,
            },
        )
    return [
        AnalysisInput(
            existing[index],
            channel_index=index,
            channel_label=label,
        )
        for index, label in enumerate(labels)
    ]


async def _write_transcript_asset(
    session,
    ctx: JobContext,
    media: MediaFile,
    drafts: list[SegmentDraft],
    engine,
    params,
    parents: Asset | list[Asset],
) -> None:
    overlap_report = overlap_diarization.overlap_qa_report(drafts)
    transcript = {
        "diarization_overlap_qa": overlap_report,
        "segments": [
            {
                "start_ms": d.start_ms,
                "end_ms": d.end_ms,
                "speaker": d.speaker_label,
                "text": d.text,
                "diarization_confidence": d.confidence,
                "transcription_confidence": d.transcription_confidence,
                "overlap_status": d.overlap_status,
                "overlap_confidence": d.overlap_confidence,
                "channel_index": d.channel_index,
                "channel_label": d.channel_label,
                "words": [
                    {
                        "text": word.text,
                        "start_ms": word.start_ms,
                        "end_ms": word.end_ms,
                        "confidence": word.confidence,
                        "alignment": word.alignment,
                        "engine_id": word.engine_id,
                    }
                    for word in d.words
                ],
            }
            for d in drafts
        ]
    }
    path = ctx.work_dir / "transcript.json"
    path.write_text(json.dumps(transcript, ensure_ascii=False, indent=1), encoding="utf-8")
    await assets_svc.add_asset(
        session,
        ctx.storage,
        project_id=media.project_id,
        media_file_id=media.id,
        kind=AssetKind.TRANSCRIPT,
        src=path,
        ext="json",
        job=ctx.job,
        engine=engine,
        params=params,
        parents=parents if isinstance(parents, list) else [parents],
        meta={
            "revision_id": str(media.current_revision_id),
            "snapshot": True,
            "word_timing_count": sum(len(draft.words) for draft in drafts),
            "alignment_engines": sorted(
                {
                    word.engine_id
                    for draft in drafts
                    for word in draft.words
                    if word.engine_id
                }
            ),
            "overlap_pair_count": overlap_report["overlap_pair_count"],
            "confirmed_overlap_pair_count": overlap_report["confirmed_pair_count"],
            "overlap_review_issue_count": overlap_report["issue_count"],
            "analyzed_channels": sorted(
                {
                    draft.channel_index
                    for draft in drafts
                    if draft.channel_index is not None
                }
            ),
        },
    )


async def handle_diarize(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    params = ctx.job.payload.get("params", {})

    async with ctx.session_factory() as session:
        engine, secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.DIARIZATION,
            ctx.settings,
            params.get("engine"),
            project_id=ctx.job.project_id,
            job_id=ctx.job.id,
        )
        analysis_inputs = await _analysis_inputs(session, ctx, media_id, params)
        await session.commit()
    assert isinstance(engine, DiarizationEngine)

    drafts: list[SegmentDraft] = []
    for index, analysis_input in enumerate(analysis_inputs):
        channel_suffix = (
            f" · {analysis_input.channel_label}"
            if analysis_input.channel_label
            else ""
        )
        await ctx.progress(
            0.1 + 0.7 * index / len(analysis_inputs),
            f"diarizing with {engine.id}{channel_suffix}",
        )
        channel_params = {
            **params,
            "channel_index": analysis_input.channel_index,
            "channel_label": analysis_input.channel_label,
        }
        channel_drafts = await asyncio.to_thread(
            engine.diarize,
            ctx.storage.path_for(analysis_input.asset.uri),
            channel_params,
            secrets,
        )
        if analysis_input.channel_index is not None:
            channel_drafts = channel_audio.attribute_channel(
                channel_drafts,
                channel_index=analysis_input.channel_index,
                channel_label=analysis_input.channel_label or "Channel",
            )
        drafts.extend(channel_drafts)
    if params.get("detect_overlaps", True):
        drafts = overlap_diarization.detect_overlapping_speech(
            drafts,
            split_regions=True,
        )

    await ctx.progress(0.9, f"saving {len(drafts)} segments")
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None:
            raise RuntimeError("media was deleted while diarization was running")
        await segments_svc.create_revision(
            session,
            media,
            drafts,
            author=engine.id,
            note=f"auto diarization ({engine.id})",
            has_diarization=True,
            has_transcription=False,
        )
        if ctx.job.payload.get("then") == JobType.TRANSCRIBE.value:
            await queue.enqueue(
                session,
                type=JobType.TRANSCRIBE,
                lane=Lane.GPU,
                payload={"media_file_id": str(media_id), "params": params},
                project_id=media.project_id,
                media_file_id=media.id,
                internal_chain=True,
            )
        await session.commit()


async def handle_diarize_transcribe(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    params = ctx.job.payload.get("params", {})

    async with ctx.session_factory() as session:
        engine, secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.DIARIZE_TRANSCRIBE,
            ctx.settings,
            params.get("engine"),
            project_id=ctx.job.project_id,
            job_id=ctx.job.id,
        )
        alignment_engine = None
        alignment_secrets = {}
        if params.get("force_alignment") is True:
            alignment_engine, alignment_secrets = await select_engine(
                session,
                ctx.engines,
                EngineTask.ALIGNMENT,
                ctx.settings,
                params.get("alignment_engine"),
                project_id=ctx.job.project_id,
                job_id=ctx.job.id,
            )
        analysis_inputs = await _analysis_inputs(session, ctx, media_id, params)
        await session.commit()
    assert isinstance(engine, FusedDiarizeTranscribeEngine)
    assert alignment_engine is None or isinstance(alignment_engine, AlignmentEngine)

    drafts = []
    for index, analysis_input in enumerate(analysis_inputs):
        channel_suffix = (
            f" · {analysis_input.channel_label}"
            if analysis_input.channel_label
            else ""
        )
        await ctx.progress(
            0.1 + 0.55 * index / len(analysis_inputs),
            f"diarizing + transcribing with {engine.id}{channel_suffix}",
        )
        channel_params = {
            **params,
            "channel_index": analysis_input.channel_index,
            "channel_label": analysis_input.channel_label,
        }
        wav = ctx.storage.path_for(analysis_input.asset.uri)
        channel_drafts = await asyncio.to_thread(
            engine.diarize_transcribe,
            wav,
            channel_params,
            secrets,
        )
        if analysis_input.channel_index is not None:
            channel_drafts = channel_audio.attribute_channel(
                channel_drafts,
                channel_index=analysis_input.channel_index,
                channel_label=analysis_input.channel_label or "Channel",
            )
        if alignment_engine is not None:
            await ctx.progress(
                0.65 + 0.15 * index / len(analysis_inputs),
                f"forcing word alignment with {alignment_engine.id}{channel_suffix}",
            )
            channel_drafts = await asyncio.to_thread(
                alignment_engine.align,
                wav,
                channel_drafts,
                channel_params,
                alignment_secrets,
            )
        drafts.extend(channel_drafts)
    if params.get("detect_overlaps", True):
        drafts = overlap_diarization.detect_overlapping_speech(
            drafts,
            split_regions=False,
        )

    await ctx.progress(0.85, f"saving {len(drafts)} segments + transcript")
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None:
            raise RuntimeError("media was deleted while analysis was running")
        await segments_svc.create_revision(
            session,
            media,
            drafts,
            author=engine.id,
            note=f"diarize+transcribe ({engine.id})",
            has_diarization=True,
            has_transcription=True,
            transcription_mode="speaker_aligned",
        )
        await _write_transcript_asset(
            session,
            ctx,
            media,
            drafts,
            engine,
            params,
            [item.asset for item in analysis_inputs],
        )
        await session.commit()
