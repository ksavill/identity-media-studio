"""Cross-file global speaker matching for a project."""

import uuid

import sqlalchemy as sa

from studio import events
from studio.db.models import EMBEDDING_DIM, AssetKind, Job, MediaFile, RouteDecision
from studio.engines.base import EmbeddingEngine, EngineTask
from studio.jobs.context import JobContext
from studio.services import assets as assets_svc
from studio.services import channel_audio, matching
from studio.services.engine_select import select_engine


async def handle_match_speakers(ctx: JobContext) -> None:
    project_id = uuid.UUID(ctx.job.payload["project_id"])
    params = ctx.job.payload.get("params", {})

    async with ctx.session_factory() as session:
        engine, secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.EMBEDDING,
            ctx.settings,
            params.get("engine"),
            project_id=ctx.job.project_id,
            job_id=ctx.job.id,
        )
        assert isinstance(engine, EmbeddingEngine)
        current_job = await session.get(Job, ctx.job.id)
        if current_job is None or not current_job.route_decision_ids:
            raise RuntimeError("speaker embedding route provenance is missing")
        route_decision = await session.get(
            RouteDecision,
            uuid.UUID(str(current_job.route_decision_ids[-1])),
        )
        if (
            route_decision is None
            or route_decision.project_id != project_id
            or route_decision.selected_provider_id is None
            or route_decision.evaluation_run_id is None
        ):
            raise RuntimeError("speaker embedding route provenance is incomplete")

        media_files = (
            (await session.execute(sa.select(MediaFile).where(MediaFile.project_id == project_id)))
            .scalars()
            .all()
        )
        proxy_path_for = {}
        for media in media_files:
            proxy = await assets_svc.latest_of_kind(session, media.id, AssetKind.PROXY_WAV)
            if proxy is not None:
                proxy_path_for[media.id] = ctx.storage.path_for(proxy.uri)
            for channel_asset in await channel_audio.channel_assets(session, media.id):
                channel_index = (channel_asset.meta or {}).get("channel_index")
                if isinstance(channel_index, int) and not isinstance(channel_index, bool):
                    proxy_path_for[(media.id, channel_index)] = ctx.storage.path_for(
                        channel_asset.uri
                    )

        await ctx.progress(0.05, f"matching speakers with {engine.id}")
        summary = await matching.run_matching(
            session,
            project_id,
            engine,
            secrets,
            proxy_path_for,
            params,
            producer_job_id=current_job.id,
            route_decision_id=route_decision.id,
            evaluation_run_id=route_decision.evaluation_run_id,
            progress=ctx.progress,
        )
        await events.emit(session, "speakers", project_id=str(project_id), **summary)
        await session.commit()

    await ctx.progress(
        0.98,
        f"embedded {summary['embedded']}, matched {summary['matched']}, "
        f"new global speakers {summary['new_global_speakers']} (dim {EMBEDDING_DIM})",
    )
