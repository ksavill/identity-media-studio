"""Separation: master → vocal + instrumental stems (cache-aware)."""

import asyncio
import uuid

from studio.db.models import AssetKind, JobType, Lane, MediaFile
from studio.engines.base import EngineTask, SeparationEngine
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.services import assets as assets_svc
from studio.services.engine_select import select_engine


async def _enqueue_followup(session, media: MediaFile, ctx: JobContext, params: dict) -> None:
    next_type = ctx.job.payload.get("then")
    if next_type not in (JobType.DIARIZE.value, JobType.DIARIZE_TRANSCRIBE.value):
        return
    payload = {"media_file_id": str(media.id), "params": params}
    after_analysis = ctx.job.payload.get("then_after_analysis")
    if after_analysis == JobType.TRANSCRIBE.value:
        payload["then"] = after_analysis
    await queue.enqueue(
        session,
        type=JobType(next_type),
        lane=Lane.GPU,
        payload=payload,
        project_id=media.project_id,
        media_file_id=media.id,
        internal_chain=True,
    )


async def handle_separate(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    params = ctx.job.payload.get("params", {})

    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        master = await assets_svc.latest_of_kind(session, media_id, AssetKind.MASTER_WAV)
        if media is None or master is None:
            raise RuntimeError("media not ingested (no master asset)")
        engine, secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.SEPARATION,
            ctx.settings,
            params.get("engine"),
            project_id=ctx.job.project_id,
            job_id=ctx.job.id,
        )
        phash = assets_svc.params_hash(engine.id, engine.version, params)
        cached = await assets_svc.find_cached(session, media_id, AssetKind.VOCAL_STEM, phash)
        cached_hit = cached is not None and not params.get("force")

    if cached_hit:
        # Check cancellation before scheduling the next stage. Previously a cached
        # separation could enqueue diarization and only then notice the abort.
        await ctx.progress(0.95, "stems cached — continuing")
        async with ctx.session_factory() as session:
            media = await session.get(MediaFile, media_id)
            if media is None:
                raise RuntimeError(f"media file {media_id} not found")
            await _enqueue_followup(session, media, ctx, params)
            await session.commit()
        return

    assert isinstance(engine, SeparationEngine)
    await ctx.progress(0.1, f"separating with {engine.id}")
    master_path = ctx.storage.path_for(master.uri)
    stems = await asyncio.to_thread(engine.separate, master_path, ctx.work_dir, params, secrets)

    # Separation engines run in a worker thread and cannot be interrupted safely.
    # This checkpoint prevents an externally canceled job from saving stems or
    # enqueuing its follow-up once the engine call returns.
    await ctx.progress(0.9, "saving stems")
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        for kind, key in (
            (AssetKind.VOCAL_STEM, "vocals"),
            (AssetKind.INSTRUMENTAL_STEM, "instrumental"),
        ):
            await assets_svc.add_asset(
                session,
                ctx.storage,
                project_id=media.project_id,
                media_file_id=media.id,
                kind=kind,
                src=stems[key],
                ext="wav",
                job=ctx.job,
                engine=engine,
                params=params,
                parents=[master],
            )
        # Preset chaining (isolate → diarize) without a DAG scheduler.
        await _enqueue_followup(session, media, ctx, params)
        await session.commit()
