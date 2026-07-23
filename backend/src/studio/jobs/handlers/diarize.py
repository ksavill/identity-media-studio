"""Diarization (and the fused diarize+transcribe path) → new auto segment revision."""

import asyncio
import json
import uuid

from studio.db.models import AssetKind, JobType, Lane, MediaFile
from studio.engines.base import (
    DiarizationEngine,
    EngineTask,
    FusedDiarizeTranscribeEngine,
    SegmentDraft,
)
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.services import assets as assets_svc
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


async def _write_transcript_asset(
    session, ctx: JobContext, media: MediaFile, drafts: list[SegmentDraft], engine, params, parent
) -> None:
    transcript = {
        "segments": [
            {
                "start_ms": d.start_ms,
                "end_ms": d.end_ms,
                "speaker": d.speaker_label,
                "text": d.text,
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
        parents=[parent],
        meta={
            "revision_id": str(media.current_revision_id),
            "snapshot": True,
        },
    )


async def handle_diarize(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    params = ctx.job.payload.get("params", {})

    async with ctx.session_factory() as session:
        input_asset = await _analysis_input(session, ctx, media_id)
        engine, secrets = await select_engine(
            session, ctx.engines, EngineTask.DIARIZATION, ctx.settings, params.get("engine")
        )
    assert isinstance(engine, DiarizationEngine)

    await ctx.progress(0.1, f"diarizing with {engine.id}")
    wav = ctx.storage.path_for(input_asset.uri)
    drafts = await asyncio.to_thread(engine.diarize, wav, params, secrets)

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
            )
        await session.commit()


async def handle_diarize_transcribe(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    params = ctx.job.payload.get("params", {})

    async with ctx.session_factory() as session:
        input_asset = await _analysis_input(session, ctx, media_id)
        engine, secrets = await select_engine(
            session, ctx.engines, EngineTask.DIARIZE_TRANSCRIBE, ctx.settings, params.get("engine")
        )
    assert isinstance(engine, FusedDiarizeTranscribeEngine)

    await ctx.progress(0.1, f"diarizing + transcribing with {engine.id}")
    wav = ctx.storage.path_for(input_asset.uri)
    drafts = await asyncio.to_thread(engine.diarize_transcribe, wav, params, secrets)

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
        await _write_transcript_asset(session, ctx, media, drafts, engine, params, input_asset)
        await session.commit()
