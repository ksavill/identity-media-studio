"""Provider-routed transcript safety analysis and redaction output."""

import asyncio
import json
import uuid
from pathlib import Path

from studio.db.models import Asset, AssetKind, MediaFile, SegmentRevision
from studio.engines.base import EngineTask, TranscriptSafetyEngine
from studio.jobs.context import JobContext
from studio.services import assets as assets_svc
from studio.services import segments as segments_svc
from studio.services import transcript_safety
from studio.services.engine_select import select_engine

_MAX_ANALYSIS_BYTES = 10 * 1024 * 1024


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


def _read_analysis(path: Path) -> dict:
    if path.stat().st_size > _MAX_ANALYSIS_BYTES:
        raise RuntimeError("transcript safety analysis exceeds the review size limit")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeError("transcript safety analysis is unreadable") from None
    if not isinstance(value, dict):
        raise RuntimeError("transcript safety analysis has an invalid root")
    return value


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


async def handle_analyze_transcript_safety(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    raw_params = dict(ctx.job.payload.get("params") or {})
    detector_params = {
        key: value
        for key, value in raw_params.items()
        if key
        in {
            "detect_pii",
            "detect_profanity",
            "detect_sensitive_topics",
            "minimum_severity",
        }
    }
    try:
        normalized = transcript_safety.normalize_params(detector_params)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from None

    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None or media.current_revision_id is None:
            raise RuntimeError("media has no current transcript revision")
        revision = await session.get(SegmentRevision, media.current_revision_id)
        segments = await segments_svc.current_segments(session, media)
        source = await _source_asset(session, media)
        if (
            revision is None
            or not revision.has_transcription
            or not any((segment.text or "").strip() for segment in segments)
            or source is None
        ):
            raise RuntimeError("transcribe the media before safety analysis")
        segment_payloads = [_segment_payload(segment) for segment in segments]
        fingerprint = transcript_safety.transcript_fingerprint(segment_payloads)
        engine, secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.TRANSCRIPT_SAFETY,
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
            AssetKind.TRANSCRIPT_SAFETY_ANALYSIS,
            parameter_hash,
        )
        if cached is not None and not raw_params.get("force"):
            await session.commit()
            await ctx.progress(0.98, "matching transcript safety analysis already exists")
            return
        await session.commit()

    assert isinstance(engine, TranscriptSafetyEngine)
    await ctx.progress(0.15, f"screening transcript with {engine.id}")
    findings = await asyncio.to_thread(
        engine.analyze,
        segment_payloads,
        normalized,
        secrets,
    )
    try:
        findings = transcript_safety.normalize_findings(
            findings,
            segments=segment_payloads,
        )
    except ValueError as exc:
        raise RuntimeError(
            f"transcript safety provider contract violation: {exc}"
        ) from None
    payload = transcript_safety.analysis_payload(
        media_file_id=str(media_id),
        revision_id=str(revision.id),
        segments=segment_payloads,
        findings=findings,
        provider={"id": engine.id, "version": engine.version},
        parameters=normalized,
    )
    output = ctx.work_dir / "transcript-safety.json"
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    await ctx.progress(0.9, f"saving {len(findings)} review findings")
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        current_source = await session.get(Asset, source.id)
        if media is None or media.current_revision_id != revision.id:
            raise RuntimeError("transcript changed while safety analysis was running")
        if current_source is None or current_source.sha256 != source.sha256:
            raise RuntimeError("transcript safety source changed while processing")
        await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=media.project_id,
            media_file_id=media.id,
            kind=AssetKind.TRANSCRIPT_SAFETY_ANALYSIS,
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
                "transcript_fingerprint": payload["transcript_fingerprint"],
                "finding_count": len(findings),
                "by_kind": payload["summary"]["by_kind"],
                "source_asset_id": str(current_source.id),
                "source_sha256": current_source.sha256,
                "contains_raw_matches": False,
            },
        )
        await session.commit()


async def handle_redact_transcript(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    try:
        analysis_id = uuid.UUID(str(ctx.job.payload["analysis_asset_id"]))
    except (KeyError, ValueError):
        raise RuntimeError("redaction requires a transcript safety analysis UUID") from None
    selected_ids = [str(value) for value in ctx.job.payload.get("finding_ids") or []]
    replacement_style = str(ctx.job.payload.get("replacement_style") or "category")
    allow_remaining = bool(ctx.job.payload.get("allow_remaining_findings", False))
    redact_metadata = bool(ctx.job.payload.get("redact_metadata", False))
    reviewed_by = str(ctx.job.payload.get("reviewed_by") or "").strip()
    reason = str(ctx.job.payload.get("reason") or "").strip()
    if not reviewed_by or not reason:
        raise RuntimeError("redaction requires an attributed human review and reason")

    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        analysis_asset = await session.get(Asset, analysis_id)
        if (
            media is None
            or analysis_asset is None
            or analysis_asset.media_file_id != media.id
            or analysis_asset.kind != AssetKind.TRANSCRIPT_SAFETY_ANALYSIS
            or media.current_revision_id is None
        ):
            raise RuntimeError("transcript safety analysis is unavailable for this media")
        revision = await session.get(SegmentRevision, media.current_revision_id)
        segments = await segments_svc.current_segments(session, media)
        source = await _source_asset(session, media)
        if revision is None or source is None:
            raise RuntimeError("the current transcript or its source is unavailable")
        segment_payloads = [_segment_payload(segment) for segment in segments]
        analysis = _read_analysis(ctx.storage.path_for(analysis_asset.uri))
        if (
            analysis.get("revision_id") != str(revision.id)
            or (analysis_asset.meta or {}).get("transcript_fingerprint")
            != transcript_safety.transcript_fingerprint(segment_payloads)
        ):
            raise RuntimeError(
                "transcript changed after safety analysis; analyze it again"
            )
        try:
            redacted_segments, manifest = transcript_safety.redact_transcript(
                segments=segment_payloads,
                analysis=analysis,
                selected_finding_ids=selected_ids,
                replacement_style=replacement_style,
                allow_remaining_findings=allow_remaining,
                redact_metadata=redact_metadata,
            )
        except ValueError as exc:
            raise RuntimeError(str(exc)) from None
        stored_params = {
            "analysis_asset_id": str(analysis_asset.id),
            "analysis_sha256": analysis_asset.sha256,
            "revision_id": str(revision.id),
            "transcript_fingerprint": analysis["transcript_fingerprint"],
            "finding_ids": manifest["selected_finding_ids"],
            "replacement_style": replacement_style,
            "allow_remaining_findings": allow_remaining,
            "redact_metadata": redact_metadata,
            "reviewed_by": reviewed_by,
            "reason": reason,
        }
        parameter_hash = assets_svc.params_hash(None, None, stored_params)
        cached = await assets_svc.find_cached(
            session,
            media.id,
            AssetKind.REDACTED_TRANSCRIPT,
            parameter_hash,
        )
        if cached is not None:
            await session.commit()
            await ctx.progress(0.98, "matching redaction already exists")
            return
        await session.commit()

    await ctx.progress(0.7, "rendering reviewed transcript redaction")
    payload = {
        "schema": transcript_safety.REDACTION_SCHEMA,
        "media_file_id": str(media_id),
        "source_revision_id": str(revision.id),
        "source_transcript_fingerprint": analysis["transcript_fingerprint"],
        "analysis_asset_id": str(analysis_asset.id),
        "analysis_sha256": analysis_asset.sha256,
        "review": {
            "reviewed_by": reviewed_by,
            "reason": reason,
            "human_reviewed": True,
        },
        "redaction": manifest,
        "segments": redacted_segments,
    }
    output = ctx.work_dir / "redacted-transcript.json"
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        current_analysis = await session.get(Asset, analysis_asset.id)
        current_source = await session.get(Asset, source.id)
        if media is None or media.current_revision_id != revision.id:
            raise RuntimeError("transcript changed while redaction was running")
        if (
            current_analysis is None
            or current_analysis.sha256 != analysis_asset.sha256
            or current_source is None
            or current_source.sha256 != source.sha256
        ):
            raise RuntimeError("redaction evidence changed while processing")
        await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=media.project_id,
            media_file_id=media.id,
            kind=AssetKind.REDACTED_TRANSCRIPT,
            src=output,
            ext="json",
            job=ctx.job,
            params=stored_params,
            parents=[current_analysis, current_source],
            meta={
                "content_type": "application/json",
                "schema": payload["schema"],
                "revision_id": str(revision.id),
                "analysis_asset_id": str(current_analysis.id),
                "analysis_sha256": current_analysis.sha256,
                "selected_finding_count": manifest["selected_finding_count"],
                "remaining_finding_count": manifest["remaining_finding_count"],
                "replacement_style": replacement_style,
                "reviewed_by": reviewed_by,
                "reason": reason,
                "generative": False,
            },
        )
        await session.commit()
