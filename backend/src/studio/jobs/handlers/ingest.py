"""Ingest: probe → 48 kHz master → 16 kHz mono proxy → peaks (PLAN.md §5.1)."""

import asyncio
import uuid

import sqlalchemy as sa

from studio import events
from studio.db.models import Asset, AssetKind, MediaFile, MediaStatus
from studio.jobs.context import JobContext
from studio.media import ffmpeg, peaks
from studio.services import assets as assets_svc

MASTER_RATE = 48_000
PROXY_RATE = 16_000


async def handle_ingest(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    keep_video = bool(ctx.job.payload.get("keep_video", False))

    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None:
            raise RuntimeError(f"media file {media_id} not found")
        media.status = MediaStatus.INGESTING
        source = await assets_svc.latest_of_kind(session, media.id, AssetKind.SOURCE)
        await events.emit(session, "media", media_file_id=str(media.id), status="ingesting")
        await session.commit()
    if source is None:
        raise RuntimeError("no source asset for media file")

    src_path = ctx.storage.path_for(source.uri)
    try:
        await ctx.progress(0.05, "probing")
        probe = await ffmpeg.probe(src_path)
        stream = ffmpeg.audio_stream(probe)
        if stream is None:
            raise RuntimeError("no audio stream in uploaded file")
        has_video = ffmpeg.video_stream(probe) is not None
        retain_source = not has_video or keep_video
        channels = min(2, int(stream.get("channels", 1) or 1))

        await ctx.progress(0.15, "rendering 48 kHz master")
        master_path = ctx.work_dir / "master.wav"
        await ffmpeg.transcode_wav(src_path, master_path, MASTER_RATE, channels)

        await ctx.progress(0.45, "rendering 16 kHz analysis proxy")
        proxy_path = ctx.work_dir / "proxy.wav"
        await ffmpeg.transcode_wav(src_path, proxy_path, PROXY_RATE, 1)

        await ctx.progress(0.7, "computing waveform peaks")
        peaks_path = ctx.work_dir / "peaks.json"
        peaks_data = await asyncio.to_thread(peaks.write_peaks, proxy_path, peaks_path)

        async with ctx.session_factory() as session:
            media = await session.get(MediaFile, media_id)
            probe["studio"] = {
                "has_video": has_video,
                "source_retained": retain_source,
            }
            media.probe = probe
            media.duration_ms = ffmpeg.duration_ms(probe) or peaks_data["duration_ms"]
            provenance = {
                "source_filename": media.display_name,
                "source_sha256": media.sha256,
                "source_retained": retain_source,
            }
            for kind, path, ext in (
                (AssetKind.MASTER_WAV, master_path, "wav"),
                (AssetKind.PROXY_WAV, proxy_path, "wav"),
                (AssetKind.PEAKS, peaks_path, "json"),
            ):
                await assets_svc.add_asset(
                    session,
                    ctx.storage,
                    project_id=media.project_id,
                    media_file_id=media.id,
                    kind=kind,
                    src=path,
                    ext=ext,
                    job=ctx.job,
                    parents=[source] if retain_source else None,
                    meta=provenance,
                )
            discarded_source_uri: str | None = None
            if not retain_source:
                attached_source = await session.get(Asset, source.id)
                if attached_source is not None:
                    discarded_source_uri = attached_source.uri
                    await session.delete(attached_source)
            media.status = MediaStatus.READY
            media.error = None
            await events.emit(session, "media", media_file_id=str(media.id), status="ready")
            await session.commit()
        if discarded_source_uri is not None:
            async with ctx.session_factory() as session:
                references = await session.scalar(
                    sa.select(sa.func.count())
                    .select_from(Asset)
                    .where(Asset.uri == discarded_source_uri)
                )
            if not references:
                ctx.storage.delete(discarded_source_uri)
    except Exception as exc:
        async with ctx.session_factory() as session:
            media = await session.get(MediaFile, media_id)
            if media is not None:
                media.status = MediaStatus.ERROR
                media.error = str(exc)[:2000]
                await events.emit(session, "media", media_file_id=str(media.id), status="error")
                await session.commit()
        raise
