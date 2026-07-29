"""Project semantic-index construction."""

import uuid

from studio.jobs.context import JobContext
from studio.services import semantic_search


async def handle_index_semantic_search(ctx: JobContext) -> None:
    project_id = ctx.job.project_id or uuid.UUID(
        str(ctx.job.payload["project_id"])
    )
    params = dict(ctx.job.payload.get("params") or {})
    await ctx.progress(0.03, "collecting current searchable project evidence")
    result = await semantic_search.index_project(
        session_factory=ctx.session_factory,
        registry=ctx.engines,
        settings=ctx.settings,
        job_id=ctx.job.id,
        project_id=project_id,
        requested_engine=params.get("engine"),
        max_documents=int(params.get("max_documents") or 20_000),
        actor=str(
            ctx.job.payload.get(
                "requested_by",
                "system:semantic-index",
            )
        ),
        progress=ctx.progress,
    )
    suffix = " (document limit reached)" if result["truncated"] else ""
    await ctx.progress(
        0.98,
        (
            f"indexed {result['documents']} documents with "
            f"{result['engine_id']}{suffix}"
        ),
    )
