"""Transcription over the current (human-approved) segments → new revision with text."""

import asyncio
import uuid

from studio.db.models import AssetKind, MediaFile, SegmentRevision
from studio.engines.base import AsrEngine, EngineTask, SegmentDraft
from studio.jobs.context import JobContext
from studio.jobs.handlers.diarize import _write_transcript_asset
from studio.services import assets as assets_svc
from studio.services import segments as segments_svc
from studio.services.engine_select import select_engine


async def handle_transcribe(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    params = ctx.job.payload.get("params", {})

    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        proxy = await assets_svc.latest_of_kind(session, media_id, AssetKind.PROXY_WAV)
        if media is None or proxy is None:
            raise RuntimeError("media not ingested (no proxy asset)")
        current = await segments_svc.current_segments(session, media)
        revision = (
            await session.get(SegmentRevision, media.current_revision_id)
            if media.current_revision_id is not None
            else None
        )
        has_diarization = bool(revision and revision.has_diarization)
        duration_ms = media.duration_ms
        drafts = (
            [
                SegmentDraft(
                    s.start_ms,
                    s.end_ms,
                    s.speaker.label if s.speaker else "SPEAKER_00",
                    confidence=s.confidence,
                    text=s.text,
                )
                for s in current
            ]
            if has_diarization
            else []
        )
        engine, secrets = await select_engine(
            session, ctx.engines, EngineTask.ASR, ctx.settings, params.get("engine")
        )
    assert isinstance(engine, AsrEngine)

    await ctx.progress(0.1, f"transcribing with {engine.id}")
    wav = ctx.storage.path_for(proxy.uri)
    drafts = await asyncio.to_thread(engine.transcribe, wav, drafts, params, secrets)
    if not has_diarization:
        text = "\n\n".join(
            draft.text.strip() for draft in drafts if draft.text and draft.text.strip()
        )
        if not text:
            raise RuntimeError("transcription completed without producing any text")
        inferred_end = max((draft.end_ms for draft in drafts), default=0)
        drafts = [
            SegmentDraft(
                0,
                max(duration_ms or inferred_end, inferred_end, 1),
                "SPEAKER_00",
                text=text,
            )
        ]
    elif not any(draft.text and draft.text.strip() for draft in drafts):
        raise RuntimeError("transcription completed without producing any text")

    await ctx.progress(0.85, "saving transcript")
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None:
            raise RuntimeError("media was deleted while transcription was running")
        await segments_svc.create_revision(
            session,
            media,
            drafts,
            author=engine.id,
            note=f"transcription ({engine.id})",
            has_diarization=has_diarization,
            has_transcription=True,
            transcription_mode="speaker_aligned" if has_diarization else "single_blob",
        )
        await _write_transcript_asset(session, ctx, media, drafts, engine, params, proxy)
        await session.commit()
