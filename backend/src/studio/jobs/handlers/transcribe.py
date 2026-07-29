"""Transcription over the current segments → new revision with text."""

import asyncio
import uuid

from studio.db.models import AssetKind, MediaFile, SegmentRevision
from studio.engines.base import AlignmentEngine, AsrEngine, EngineTask, SegmentDraft
from studio.engines.openai_audio import WARN_SEGMENT_REQUESTS
from studio.jobs.context import JobContext
from studio.jobs.handlers.diarize import (
    AnalysisInput,
    _analysis_inputs,
    _write_transcript_asset,
)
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
                    transcription_confidence=s.transcription_confidence,
                    overlap_status=s.overlap_status,
                    overlap_confidence=s.overlap_confidence,
                    channel_index=s.channel_index,
                    channel_label=s.channel_label,
                )
                for s in current
            ]
            if has_diarization
            else []
        )
        engine, secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.ASR,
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
        if has_diarization and any(
            draft.channel_index is not None for draft in drafts
        ):
            analysis_inputs = await _analysis_inputs(
                session,
                ctx,
                media_id,
                {**params, "channel_mode": "per_channel"},
            )
            if any(draft.channel_index is None for draft in drafts):
                analysis_inputs.append(AnalysisInput(proxy))
        else:
            analysis_inputs = [AnalysisInput(proxy)]
        await session.commit()
    assert isinstance(engine, AsrEngine)
    assert alignment_engine is None or isinstance(alignment_engine, AlignmentEngine)

    # Speaker-aligned transcription on a remote provider costs one request per
    # segment. Long recordings are allowed, but the operator should see the scale
    # in the jobs bar rather than discover it on the invoice.
    if has_diarization and not engine.local and len(drafts) > WARN_SEGMENT_REQUESTS:
        await ctx.progress(
            0.05,
            f"heads up: {len(drafts)} speaker turns means {len(drafts)} "
            f"{engine.id} API calls — local transcription avoids per-call cost",
        )

    transcribed: list[SegmentDraft] = []
    for index, analysis_input in enumerate(analysis_inputs):
        channel_drafts = [
            draft
            for draft in drafts
            if draft.channel_index == analysis_input.channel_index
        ]
        if has_diarization and not channel_drafts:
            continue
        channel_suffix = (
            f" · {analysis_input.channel_label}"
            if analysis_input.channel_label
            else ""
        )
        await ctx.progress(
            0.1 + 0.5 * index / len(analysis_inputs),
            f"transcribing with {engine.id}{channel_suffix}",
        )
        channel_params = {
            **params,
            "channel_index": analysis_input.channel_index,
            "channel_label": analysis_input.channel_label,
        }
        wav = ctx.storage.path_for(analysis_input.asset.uri)
        channel_drafts = await asyncio.to_thread(
            engine.transcribe,
            wav,
            channel_drafts,
            channel_params,
            secrets,
        )
        if analysis_input.channel_index is not None:
            for draft in channel_drafts:
                draft.channel_index = analysis_input.channel_index
                draft.channel_label = analysis_input.channel_label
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
        transcribed.extend(channel_drafts)
    drafts = transcribed
    if not has_diarization:
        text = "\n\n".join(
            draft.text.strip() for draft in drafts if draft.text and draft.text.strip()
        )
        if not text:
            raise RuntimeError("transcription completed without producing any text")
        inferred_end = max((draft.end_ms for draft in drafts), default=0)
        confidence_weights = [
            (
                draft.transcription_confidence,
                max(1, len((draft.text or "").strip())),
            )
            for draft in drafts
            if draft.transcription_confidence is not None
        ]
        transcription_confidence = (
            sum(value * weight for value, weight in confidence_weights)
            / sum(weight for _value, weight in confidence_weights)
            if confidence_weights
            else None
        )
        drafts = [
            SegmentDraft(
                0,
                max(duration_ms or inferred_end, inferred_end, 1),
                "SPEAKER_00",
                text=text,
                transcription_confidence=transcription_confidence,
                words=[
                    word
                    for draft in drafts
                    for word in draft.words
                ],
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
