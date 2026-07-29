"""Provider-routed, revision-bound transcript translation."""

import asyncio
import json
import uuid

from studio.db.models import Asset, AssetKind, MediaFile, SegmentRevision
from studio.engines.base import EngineTask, TranscriptTranslationEngine
from studio.jobs.context import JobContext
from studio.services import assets as assets_svc
from studio.services import segments as segments_svc
from studio.services import transcript_translation
from studio.services.engine_select import select_engine


def _segment_payload(segment) -> dict:
    speaker = segment.speaker
    return {
        "id": str(segment.id),
        "start_ms": segment.start_ms,
        "end_ms": segment.end_ms,
        "speaker": speaker.label if speaker else "SPEAKER_00",
        "speaker_id": str(segment.speaker_id) if segment.speaker_id else None,
        "text": segment.text or "",
        "channel_index": segment.channel_index,
        "channel_label": segment.channel_label,
        "words": list(segment.words or []),
    }


async def _source_asset(session, media: MediaFile) -> Asset | None:
    transcript = await assets_svc.latest_of_kind(
        session,
        media.id,
        AssetKind.TRANSCRIPT,
    )
    if (
        transcript is not None
        and str((transcript.meta or {}).get("revision_id"))
        == str(media.current_revision_id)
    ):
        return transcript
    return await assets_svc.latest_of_kind(
        session,
        media.id,
        AssetKind.MASTER_WAV,
    )


async def handle_translate_transcript(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    raw_params = dict(ctx.job.payload.get("params") or {})
    translation_params = {
        key: value
        for key, value in raw_params.items()
        if key in {"source_language", "target_language"}
    }
    try:
        normalized = transcript_translation.normalize_params(translation_params)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from None

    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None or media.current_revision_id is None:
            raise RuntimeError("media has no current transcript revision")
        revision = await session.get(SegmentRevision, media.current_revision_id)
        segments = await segments_svc.current_segments(session, media)
        source = await _source_asset(session, media)
        if revision is None or not revision.has_transcription or source is None:
            raise RuntimeError("transcribe the media before translating it")
        segment_payloads = [_segment_payload(segment) for segment in segments]
        try:
            units = transcript_translation.source_units(segment_payloads)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from None
        fingerprint = transcript_translation.transcript_fingerprint(segment_payloads)
        engine, secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.TRANSLATION,
            ctx.settings,
            raw_params.get("engine"),
            project_id=ctx.job.project_id,
            job_id=ctx.job.id,
        )
        stored_params = {
            **normalized,
            "revision_id": str(revision.id),
            "transcript_fingerprint": fingerprint,
            "source_asset_id": str(source.id),
            "source_sha256": source.sha256,
        }
        parameter_hash = assets_svc.params_hash(
            engine.id,
            engine.version,
            stored_params,
        )
        cached = await assets_svc.find_cached(
            session,
            media.id,
            AssetKind.TRANSLATED_TRANSCRIPT,
            parameter_hash,
        )
        if cached is not None and not raw_params.get("force"):
            await session.commit()
            await ctx.progress(0.98, "matching transcript translation already exists")
            return
        await session.commit()

    assert isinstance(engine, TranscriptTranslationEngine)
    await ctx.progress(
        0.12,
        f"translating {normalized['source_language']} to "
        f"{normalized['target_language']} with {engine.id}",
    )
    translations = await asyncio.to_thread(
        engine.translate,
        units,
        normalized,
        secrets,
    )
    try:
        translations = transcript_translation.normalize_translations(
            translations,
            units=units,
        )
    except ValueError as exc:
        raise RuntimeError(f"translation provider contract violation: {exc}") from None
    payload = transcript_translation.translation_payload(
        media_file_id=str(media_id),
        revision_id=str(revision.id),
        segments=segment_payloads,
        units=units,
        translations=translations,
        parameters=normalized,
        provider={"id": engine.id, "version": engine.version},
    )
    output = ctx.work_dir / (
        f"transcript-{normalized['source_language']}-{normalized['target_language']}.json"
    )
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    await ctx.progress(0.9, f"saving {len(translations)} aligned translations")
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        current_source = await session.get(Asset, source.id)
        if media is None or media.current_revision_id != revision.id:
            raise RuntimeError("transcript changed while translation was running")
        if current_source is None or current_source.sha256 != source.sha256:
            raise RuntimeError("translation source changed while processing")
        await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=media.project_id,
            media_file_id=media.id,
            kind=AssetKind.TRANSLATED_TRANSCRIPT,
            src=output,
            ext="json",
            job=ctx.job,
            engine=engine,
            params=stored_params,
            parents=[current_source],
            meta={
                "content_type": "application/json",
                "schema": payload["schema"],
                "revision_id": str(revision.id),
                "source_transcript_fingerprint": fingerprint,
                "source_language": normalized["source_language"],
                "target_language": normalized["target_language"],
                "translated_segment_count": len(translations),
                "source_alignment": "revision_segment_time",
                "translated_word_timing_claim": False,
                "source_asset_id": str(current_source.id),
                "source_sha256": current_source.sha256,
                "generative": True,
                "synthetic_identity": False,
            },
        )
        await session.commit()
