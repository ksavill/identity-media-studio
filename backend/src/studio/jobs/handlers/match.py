"""Cross-file global speaker matching for a project."""

import uuid

import sqlalchemy as sa

from studio import events
from studio.db.models import EMBEDDING_DIM, AssetKind, MediaFile
from studio.engines.base import EmbeddingEngine, EngineTask
from studio.jobs.context import JobContext
from studio.services import assets as assets_svc
from studio.services import matching
from studio.services.engine_select import select_engine


async def handle_match_speakers(ctx: JobContext) -> None:
    project_id = uuid.UUID(ctx.job.payload["project_id"])
    params = ctx.job.payload.get("params", {})

    async with ctx.session_factory() as session:
        engine, secrets = await select_engine(
            session, ctx.engines, EngineTask.EMBEDDING, ctx.settings, params.get("engine")
        )
        assert isinstance(engine, EmbeddingEngine)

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

        await ctx.progress(0.05, f"matching speakers with {engine.id}")
        summary = await matching.run_matching(
            session,
            project_id,
            engine,
            secrets,
            proxy_path_for,
            params,
            progress=ctx.progress,
        )
        await events.emit(session, "speakers", project_id=str(project_id), **summary)
        await session.commit()

    await ctx.progress(
        0.98,
        f"embedded {summary['embedded']}, matched {summary['matched']}, "
        f"new global speakers {summary['new_global_speakers']} (dim {EMBEDDING_DIM})",
    )
