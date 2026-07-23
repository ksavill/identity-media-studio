"""Voice replacement render job (PLAN.md §7.2) — consent-gated and audited."""

import uuid

import sqlalchemy as sa
from sqlalchemy.orm import selectinload

from studio import events
from studio.db.models import (
    AssetKind,
    AuditEvent,
    CloneRender,
    MediaFile,
    RenderStatus,
    Segment,
    SegmentRevision,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.base import EngineTask, VcEngine, VoiceProfileData
from studio.jobs.context import JobContext
from studio.services import assets as assets_svc
from studio.services import replacement
from studio.services.engine_select import select_engine


async def handle_replace_voice(ctx: JobContext) -> None:
    render_id = uuid.UUID(ctx.job.payload["render_id"])

    async with ctx.session_factory() as session:
        render = await session.get(CloneRender, render_id)
        if render is None:
            raise RuntimeError(f"render {render_id} not found")
        render.status = RenderStatus.RUNNING
        render.job_id = ctx.job.id
        await session.commit()

    try:
        await _run(ctx, render_id)
    except Exception as exc:
        async with ctx.session_factory() as session:
            render = await session.get(CloneRender, render_id)
            if render is not None:
                render.status = RenderStatus.FAILED
                render.error = str(exc)[:2000]
                await events.emit(session, "render", render_id=str(render_id), status="failed")
                await session.commit()
        raise


async def _run(ctx: JobContext, render_id: uuid.UUID) -> None:
    async with ctx.session_factory() as session:
        render = await session.get(CloneRender, render_id)
        media = await session.get(MediaFile, render.media_file_id)
        profile = await session.get(VoiceProfile, render.voice_profile_id)
        revision = (
            await session.execute(
                sa.select(SegmentRevision)
                .where(SegmentRevision.id == render.revision_id)
                .options(selectinload(SegmentRevision.segments).selectinload(Segment.speaker))
            )
        ).scalar_one()

        if profile.status != VoiceProfileStatus.READY:
            raise RuntimeError(
                f"voice profile {profile.name!r} is not ready "
                f"(status {profile.status.value}; consent + reference audio required)"
            )

        target_spans = [
            (s.start_ms, s.end_ms)
            for s in revision.segments
            if s.speaker_id == render.target_speaker_id
        ]
        other_spans = [
            (s.start_ms, s.end_ms)
            for s in revision.segments
            if s.speaker_id != render.target_speaker_id
        ]
        if not target_spans:
            raise RuntimeError("target speaker has no segments in this revision")

        vocal = await assets_svc.latest_of_kind(session, media.id, AssetKind.VOCAL_STEM)
        instrumental = await assets_svc.latest_of_kind(
            session, media.id, AssetKind.INSTRUMENTAL_STEM
        )
        if vocal is None:
            # Speech-only bypass (§7.2): master acts as the vocal stem.
            vocal = await assets_svc.latest_of_kind(session, media.id, AssetKind.MASTER_WAV)
            instrumental = None
        if vocal is None:
            raise RuntimeError("media not ingested (no master asset)")

        params = dict(render.params or {})
        # Engine preference: explicit request > the profile's own trained engine
        # (e.g. rvc-native after training) > default selection.
        requested_engine = render.engine_id or params.get("engine") or profile.engine_id
        vc_engine, secrets = await select_engine(
            session, ctx.engines, EngineTask.VC, ctx.settings, requested_engine
        )
        reference_wav = None
        if profile.reference_asset_ids:
            ref_asset = await session.get(
                type(vocal), uuid.UUID(str(profile.reference_asset_ids[0]))
            )
            if ref_asset is not None:
                reference_wav = ctx.storage.path_for(ref_asset.uri)
        profile_data = VoiceProfileData(
            id=str(profile.id),
            name=profile.name,
            reference_wav=reference_wav,
            artifacts=profile.artifacts or {},
        )

    assert isinstance(vc_engine, VcEngine)

    out_path = ctx.work_dir / "render.wav"
    report = await replacement.render_replacement(
        vocal_stem=ctx.storage.path_for(vocal.uri),
        instrumental_stem=ctx.storage.path_for(instrumental.uri) if instrumental else None,
        target_segments_ms=target_spans,
        other_segments_ms=other_spans,
        vc_engine=vc_engine,
        profile=profile_data,
        params=params,
        secrets=secrets,
        work_dir=ctx.work_dir,
        out_path=out_path,
        progress=ctx.progress,
    )

    async with ctx.session_factory() as session:
        render = await session.get(CloneRender, render_id)
        media = await session.get(MediaFile, render.media_file_id)
        profile = await session.get(VoiceProfile, render.voice_profile_id)
        revision = await session.get(SegmentRevision, render.revision_id)

        manifest = replacement.build_manifest(
            render_id=render.id,
            media_display_name=media.display_name,
            revision_rev=revision.rev,
            engines={
                "vc": vc_engine.id,
            },
            params=params,
            report=report,
            profile_name=profile.name,
            consent_type=profile.consent_type.value,
        )
        parents = [vocal] + ([instrumental] if instrumental else [])
        asset = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=media.project_id,
            media_file_id=media.id,
            kind=AssetKind.CLONE_MIX,
            src=out_path,
            ext="wav",
            job=ctx.job,
            engine=vc_engine,
            params=params,
            parents=parents,
            meta=manifest,
        )
        render.status = RenderStatus.SUCCEEDED
        render.output_asset_id = asset.id
        render.engine_id = vc_engine.id
        session.add(
            AuditEvent(
                action="clone_render",
                entity_type="clone_render",
                entity_id=str(render.id),
                details={
                    "media_file_id": str(media.id),
                    "voice_profile": profile.name,
                    "consent_type": profile.consent_type.value,
                    "vc_engine": vc_engine.id,
                },
            )
        )
        await events.emit(session, "render", render_id=str(render.id), status="succeeded")
        await session.commit()
