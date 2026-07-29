"""Voice replacement render job."""

import uuid

import sqlalchemy as sa
from sqlalchemy.orm import selectinload

from studio import events
from studio.db.models import (
    AssetKind,
    AuditEvent,
    CloneRender,
    Job,
    JobStatus,
    MediaFile,
    RenderStatus,
    Segment,
    SegmentRevision,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.base import EngineTask, VcEngine, VoiceProfileData
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.services import assets as assets_svc
from studio.services import render_batches, replacement, synthetic_audio
from studio.services.engine_select import select_engine


async def handle_replace_voice(ctx: JobContext) -> None:
    render_id = uuid.UUID(ctx.job.payload["render_id"])

    async with ctx.session_factory() as session:
        render = await session.get(CloneRender, render_id)
        if render is None:
            raise RuntimeError(f"render {render_id} not found")
        current_job = await session.get(Job, ctx.job.id)
        if current_job is None or current_job.status == JobStatus.CANCELED:
            render.status = RenderStatus.CANCELED
            await session.commit()
            raise queue.JobCanceled(str(ctx.job.id))
        render.status = RenderStatus.RUNNING
        render.job_id = ctx.job.id
        await session.commit()

    try:
        await _run(ctx, render_id)
    except queue.JobCanceled:
        async with ctx.session_factory() as session:
            render = await session.get(CloneRender, render_id)
            if render is not None:
                render.status = RenderStatus.CANCELED
                render.error = None
                await events.emit(
                    session,
                    "render",
                    render_id=str(render_id),
                    status="canceled",
                )
                await session.commit()
        raise
    except Exception as exc:
        async with ctx.session_factory() as session:
            render = await session.get(CloneRender, render_id)
            if render is not None:
                if render.status != RenderStatus.CANCELED:
                    render.status = RenderStatus.FAILED
                    render.error = str(exc)[:2000]
                await events.emit(
                    session,
                    "render",
                    render_id=str(render_id),
                    status=render.status.value,
                )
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
                f"(status {profile.status.value}; reference audio required)"
            )

        target_segments = [
            segment
            for segment in revision.segments
            if segment.speaker_id == render.target_speaker_id
        ]
        channel_indexes = {segment.channel_index for segment in target_segments}
        if len(channel_indexes) > 1:
            raise RuntimeError(
                "target speaker spans mix channel-aware and mixdown evidence or span "
                "multiple channels; correct the speaker/channel assignment first"
            )
        target_channel_index = next(iter(channel_indexes), None)
        if target_channel_index is None:
            target_spans = [
                (segment.start_ms, segment.end_ms)
                for segment in target_segments
                if segment.overlap_status == "none"
            ]
            other_spans = [
                (segment.start_ms, segment.end_ms)
                for segment in revision.segments
                if (
                    segment.speaker_id != render.target_speaker_id
                    or segment.overlap_status != "none"
                )
            ]
        else:
            other_channel_segments = [
                segment
                for segment in revision.segments
                if (
                    segment.speaker_id != render.target_speaker_id
                    and segment.channel_index in {None, target_channel_index}
                )
            ]

            def has_same_channel_overlap(target: Segment) -> bool:
                return any(
                    peer.start_ms < target.end_ms and target.start_ms < peer.end_ms
                    for peer in other_channel_segments
                )

            target_spans = [
                (segment.start_ms, segment.end_ms)
                for segment in target_segments
                if not has_same_channel_overlap(segment)
            ]
            other_spans = [
                (segment.start_ms, segment.end_ms)
                for segment in other_channel_segments
            ]
        if not target_spans:
            raise RuntimeError(
                "target speaker has no non-overlapping segments in this revision"
            )

        if target_channel_index is not None:
            vocal = await assets_svc.latest_of_kind(
                session, media.id, AssetKind.MASTER_WAV
            )
            instrumental = None
        else:
            vocal = await assets_svc.latest_of_kind(
                session, media.id, AssetKind.VOCAL_STEM
            )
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
        batch_evidence = dict(params.get("batch") or {})
        if batch_evidence:
            base_params = {
                key: value for key, value in params.items() if key != "batch"
            }
            try:
                await render_batches.validate_frozen_item(
                    session,
                    ctx.engines,
                    dict(batch_evidence.get("snapshot") or {}),
                    params=base_params,
                    expected_input_hash=str(
                        batch_evidence.get("item_input_hash") or ""
                    ),
                )
            except render_batches.RenderBatchError as exc:
                raise RuntimeError(str(exc)) from None
        # Engine preference: explicit request > the profile's own trained engine
        # (e.g. rvc-native after training) > default selection.
        requested_engine = render.engine_id or params.get("engine") or profile.engine_id
        vc_engine, secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.VC,
            ctx.settings,
            requested_engine,
            project_id=ctx.job.project_id,
            job_id=ctx.job.id,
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
        target_channel_index=target_channel_index,
        progress=ctx.progress,
    )
    watermark = synthetic_audio.embed(
        out_path,
        secret=ctx.settings.secret_key.get_secret_value(),
        context={
            "operation": "voice_conversion",
            "render_id": str(render_id),
            "media_file_id": str(render.media_file_id),
            "revision_id": str(render.revision_id),
            "voice_profile_id": str(render.voice_profile_id),
            "engine_id": vc_engine.id,
            "engine_version": vc_engine.version,
        },
    )

    async with ctx.session_factory() as session:
        render = await session.get(CloneRender, render_id)
        current_job = (
            await session.execute(
                sa.select(Job)
                .where(Job.id == ctx.job.id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if current_job is None or current_job.status == JobStatus.CANCELED:
            raise queue.JobCanceled(str(ctx.job.id))
        media = await session.get(MediaFile, render.media_file_id)
        profile = await session.get(VoiceProfile, render.voice_profile_id)
        revision = await session.get(SegmentRevision, render.revision_id)
        batch_evidence = dict((render.params or {}).get("batch") or {})
        if batch_evidence:
            base_params = {
                key: value
                for key, value in (render.params or {}).items()
                if key != "batch"
            }
            try:
                await render_batches.validate_frozen_item(
                    session,
                    ctx.engines,
                    dict(batch_evidence.get("snapshot") or {}),
                    params=base_params,
                    expected_input_hash=str(
                        batch_evidence.get("item_input_hash") or ""
                    ),
                )
            except render_batches.RenderBatchError as exc:
                raise RuntimeError(str(exc)) from None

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
        )
        manifest["synthetic_media"] = True
        manifest["synthetic_speech"] = True
        manifest["disclosure"] = watermark["disclosure"]
        manifest["synthetic_audio"] = watermark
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
        render.provenance = {
            "synthetic_audio": watermark,
            "render_batch": (
                {
                    "batch_id": batch_evidence.get("batch_id"),
                    "batch_input_hash": batch_evidence.get("batch_input_hash"),
                    "batch_item_id": batch_evidence.get("batch_item_id"),
                    "item_input_hash": batch_evidence.get("item_input_hash"),
                }
                if batch_evidence
                else None
            ),
        }
        session.add(
            AuditEvent(
                actor=ctx.job.payload.get(
                    "requested_by", f"worker:{ctx.job.worker_id or 'unknown'}"
                ),
                action="clone_render",
                entity_type="clone_render",
                entity_id=str(render.id),
                details={
                    "media_file_id": str(media.id),
                    "voice_profile": profile.name,
                    "vc_engine": vc_engine.id,
                    "render_batch_id": batch_evidence.get("batch_id"),
                    "render_batch_item_id": batch_evidence.get("batch_item_id"),
                },
            )
        )
        await events.emit(session, "render", render_id=str(render.id), status="succeeded")
        await session.commit()
