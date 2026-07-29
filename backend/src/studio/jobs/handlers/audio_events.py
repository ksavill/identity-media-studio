"""Provider-routed time-bounded audio event analysis."""

import asyncio
import json
import uuid
from collections import Counter

import soundfile as sf

from studio.db.models import AssetKind, MediaFile
from studio.engines.base import AudioEventEngine, EngineTask
from studio.jobs.context import JobContext
from studio.services import assets as assets_svc
from studio.services import audio_events
from studio.services.engine_select import select_engine


async def handle_analyze_audio_events(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    params = dict(ctx.job.payload.get("params") or {})
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        source = await assets_svc.latest_of_kind(
            session,
            media_id,
            AssetKind.PROXY_WAV,
        )
        if media is None or source is None:
            raise RuntimeError("media not ingested (no analysis proxy)")
        engine, secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.AUDIO_EVENTS,
            ctx.settings,
            params.get("engine"),
            project_id=ctx.job.project_id,
            job_id=ctx.job.id,
        )
        stored_params = {**params, "source_sha256": source.sha256}
        parameter_hash = assets_svc.params_hash(
            engine.id,
            engine.version,
            stored_params,
        )
        cached = await assets_svc.find_cached(
            session,
            media_id,
            AssetKind.AUDIO_EVENT_ANALYSIS,
            parameter_hash,
        )
        if cached is not None and not params.get("force"):
            await session.commit()
            await ctx.progress(0.98, "matching audio event analysis already exists")
            return
        await session.commit()

    assert isinstance(engine, AudioEventEngine)
    await ctx.progress(0.08, f"detecting audio events with {engine.id}")
    source_path = ctx.storage.path_for(source.uri)
    events = await asyncio.to_thread(
        engine.detect_events,
        source_path,
        params,
        secrets,
    )
    info = await asyncio.to_thread(sf.info, str(source_path))
    duration_ms = round(info.frames / info.samplerate * 1000)
    try:
        events = audio_events.normalize_events(events, duration_ms=duration_ms)
    except ValueError as exc:
        raise RuntimeError(f"audio event provider contract violation: {exc}") from None
    await ctx.progress(0.9, f"saving {len(events)} audio events")
    counts = Counter(event.category for event in events)
    payload = {
        "schema": "identity-media-studio.audio-events.v1",
        "media_file_id": str(media_id),
        "source_asset_id": str(source.id),
        "source_sha256": source.sha256,
        "duration_ms": duration_ms,
        "provider": {"id": engine.id, "version": engine.version},
        "parameters": params,
        "summary": {
            "event_count": len(events),
            "categories": dict(sorted(counts.items())),
        },
        "events": [
            {
                "start_ms": event.start_ms,
                "end_ms": event.end_ms,
                "category": event.category,
                "label": event.label,
                "confidence": event.confidence,
                "attributes": event.attributes,
            }
            for event in events
        ],
    }
    output = ctx.work_dir / "audio-events.json"
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None:
            raise RuntimeError("media was deleted while audio events were analyzed")
        await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=media.project_id,
            media_file_id=media.id,
            kind=AssetKind.AUDIO_EVENT_ANALYSIS,
            src=output,
            ext="json",
            job=ctx.job,
            engine=engine,
            params=stored_params,
            parents=[source],
            meta={
                "content_type": "application/json",
                "schema": payload["schema"],
                "source_asset_id": str(source.id),
                "source_sha256": source.sha256,
                "event_count": len(events),
                "categories": dict(sorted(counts.items())),
                "duration_ms": duration_ms,
            },
        )
        await session.commit()
