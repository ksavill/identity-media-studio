"""Ingest: probe → 48 kHz master → 16 kHz mono proxy → peaks (PLAN.md §5.1)."""

import asyncio
import json
import math
import uuid
from pathlib import Path

import sqlalchemy as sa

from studio import events
from studio.db.models import (
    Asset,
    AssetKind,
    MediaFile,
    MediaKind,
    MediaRendition,
    MediaStatus,
    Project,
)
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.media import ffmpeg, peaks
from studio.services import assets as assets_svc
from studio.services import channel_audio, media_authenticity, media_catalog
from studio.services import pipeline as pipeline_svc

MASTER_RATE = 48_000
PROXY_RATE = 16_000


def _hls_profiles(source_width: int, source_height: int) -> list[dict]:
    if source_width < 2 or source_height < 2:
        return []
    widths = [width for width in (640, 1280, 1920) if width <= source_width]
    if not widths:
        widths = [source_width]
    capped_source = min(source_width, 1920)
    if capped_source not in widths:
        widths.append(capped_source)
    profiles = []
    for width in sorted(set(widths)):
        height = max(2, round(source_height * width / source_width / 2) * 2)
        bitrate = max(250, min(8000, round(width * height * 0.004)))
        profiles.append(
            {
                "name": f"w{width}",
                "width": width,
                "height": height,
                "video_bitrate_kbps": bitrate,
            }
        )
    return profiles


async def _register_hls_assets(
    session,
    ctx: JobContext,
    media: MediaFile,
    source: Asset,
    variants: list[dict],
    *,
    retain_source: bool,
) -> None:
    if not variants:
        return
    variant_assets = []
    for variant in variants:
        segment_assets = {}
        for segment_path in sorted(variant["directory"].glob(f"{variant['name']}-*.ts")):
            segment = await assets_svc.add_asset(
                session,
                ctx.storage,
                project_id=media.project_id,
                media_file_id=None,
                kind=AssetKind.HLS_SEGMENT,
                src=segment_path,
                ext="ts",
                job=ctx.job,
                parents=[source] if retain_source else None,
                meta={
                    "content_type": "video/mp2t",
                    "media_file_id": str(media.id),
                    "variant": variant["name"],
                    "source_sha256": source.sha256,
                },
            )
            segment_assets[segment_path.name] = segment
        playlist_lines = []
        for line in variant["playlist"].read_text("utf-8").splitlines():
            if line and not line.startswith("#"):
                segment = segment_assets.get(Path(line).name)
                if segment is None:
                    raise RuntimeError("HLS playlist references an unknown segment")
                line = f"/api/v1/assets/{segment.id}/download?inline=true"
            playlist_lines.append(line)
        registered_playlist = (
            variant["directory"] / f"{variant['name']}-registered.m3u8"
        )
        registered_playlist.write_text(
            "\n".join(playlist_lines) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        variant_asset = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=media.project_id,
            media_file_id=None,
            kind=AssetKind.HLS_PLAYLIST,
            src=registered_playlist,
            ext="m3u8",
            job=ctx.job,
            parents=list(segment_assets.values()),
            meta={
                "content_type": "application/vnd.apple.mpegurl",
                "media_file_id": str(media.id),
                "playlist_type": "variant",
                "variant": variant["name"],
                "width": variant["width"],
                "height": variant["height"],
                "bandwidth": variant["bandwidth"],
                "segment_count": len(segment_assets),
                "source_sha256": source.sha256,
            },
        )
        variant_assets.append((variant, variant_asset))
    master_lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-INDEPENDENT-SEGMENTS"]
    for variant, asset in variant_assets:
        master_lines.extend(
            [
                (
                    f"#EXT-X-STREAM-INF:BANDWIDTH={variant['bandwidth']},"
                    f"RESOLUTION={variant['width']}x{variant['height']}"
                ),
                f"/api/v1/assets/{asset.id}/download?inline=true",
            ]
        )
    master_path = ctx.work_dir / "hls" / "master.m3u8"
    master_path.write_text(
        "\n".join(master_lines) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    await assets_svc.add_asset(
        session,
        ctx.storage,
        project_id=media.project_id,
        media_file_id=media.id,
        kind=AssetKind.HLS_PLAYLIST,
        src=master_path,
        ext="m3u8",
        job=ctx.job,
        parents=[asset for _, asset in variant_assets],
        meta={
            "content_type": "application/vnd.apple.mpegurl",
            "playlist_type": "master",
            "adaptive": len(variant_assets) > 1,
            "variant_count": len(variant_assets),
            "source_sha256": source.sha256,
        },
    )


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
        content_type = (source.meta or {}).get("content_type")
        media_kind = media_catalog.classify_media(
            probe,
            mime_type=str(content_type) if content_type else None,
            filename=media.display_name,
        )
        primary_video = ffmpeg.video_stream(probe)
        has_video = primary_video is not None and media_kind != MediaKind.IMAGE
        retain_source = media_kind == MediaKind.IMAGE or not has_video or keep_video
        video_derivatives: list[tuple[AssetKind, Path, str, dict]] = []
        hls_variants: list[dict] = []
        if has_video and primary_video is not None:
            duration_ms = ffmpeg.duration_ms(probe) or 0
            source_width = int(primary_video.get("width") or 0)
            source_height = int(primary_video.get("height") or 0)
            scale = min(1.0, 1280 / source_width) if source_width else 1.0
            proxy_width = max(2, round(source_width * scale / 2) * 2)
            proxy_height = max(2, round(source_height * scale / 2) * 2)
            await ctx.progress(0.08, "creating browser video proxy")
            video_proxy_path = ctx.work_dir / "video-proxy.mp4"
            poster_path = ctx.work_dir / "poster.jpg"
            filmstrip_path = ctx.work_dir / "filmstrip.jpg"
            thumbnail_directory = ctx.work_dir / "video-thumbnails"
            keyframe_index_path = ctx.work_dir / "keyframes.json"
            scene_index_path = ctx.work_dir / "scenes.json"
            await ffmpeg.transcode_video_proxy(src_path, video_proxy_path)
            hls_directory = ctx.work_dir / "hls"
            for profile in _hls_profiles(source_width, source_height):
                playlist = await ffmpeg.generate_hls_variant(
                    src_path,
                    hls_directory,
                    name=profile["name"],
                    maximum_width=profile["width"],
                    video_bitrate_kbps=profile["video_bitrate_kbps"],
                )
                hls_variants.append(
                    {
                        **profile,
                        "playlist": playlist,
                        "directory": hls_directory,
                        "bandwidth": (profile["video_bitrate_kbps"] + 96) * 1000,
                    }
                )
            await ffmpeg.extract_video_poster(
                src_path,
                poster_path,
                at_ms=duration_ms // 2,
            )
            await ffmpeg.extract_video_filmstrip(
                src_path,
                filmstrip_path,
                duration_ms=duration_ms,
            )
            thumbnail_count = min(
                48,
                max(6, math.ceil(max(duration_ms, 1) / 15_000) + 1),
            )
            video_thumbnails = await ffmpeg.extract_video_thumbnails(
                src_path,
                thumbnail_directory,
                duration_ms=duration_ms,
                count=thumbnail_count,
            )
            keyframes = await ffmpeg.probe_video_keyframes(src_path)
            scene_changes = await ffmpeg.detect_video_scene_changes(src_path)
            keyframe_index_path.write_text(
                json.dumps(
                    {
                        "schema": "identity-media-studio.video-keyframes.v1",
                        "source_sha256": source.sha256,
                        "source_time_base": primary_video.get("time_base"),
                        "source_frame_rate": primary_video.get("avg_frame_rate")
                        or primary_video.get("r_frame_rate"),
                        "entries": keyframes,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                encoding="utf-8",
            )
            scene_starts = [{"at_ms": 0, "score": None}]
            for change in scene_changes:
                at_ms = min(duration_ms, int(change["at_ms"]))
                if at_ms <= scene_starts[-1]["at_ms"]:
                    continue
                scene_starts.append({"at_ms": at_ms, "score": change["score"]})
            scenes = [
                {
                    "index": index,
                    "start_ms": row["at_ms"],
                    "end_ms": (
                        scene_starts[index + 1]["at_ms"]
                        if index + 1 < len(scene_starts)
                        else duration_ms
                    ),
                    "cut_score": row["score"],
                }
                for index, row in enumerate(scene_starts)
            ]
            scene_index_path.write_text(
                json.dumps(
                    {
                        "schema": "identity-media-studio.video-scenes.v1",
                        "source_sha256": source.sha256,
                        "threshold": 0.35,
                        "duration_ms": duration_ms,
                        "entries": scenes,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                encoding="utf-8",
            )
            video_derivatives = [
                (
                    AssetKind.VIDEO_PROXY,
                    video_proxy_path,
                    "mp4",
                    {
                        "content_type": "video/mp4",
                        "width": proxy_width,
                        "height": proxy_height,
                        "duration_ms": duration_ms,
                        "browser_safe": True,
                        "fast_start": True,
                        "source_time_base": primary_video.get("time_base"),
                        "source_frame_rate": primary_video.get("avg_frame_rate")
                        or primary_video.get("r_frame_rate"),
                    },
                ),
                (
                    AssetKind.POSTER_FRAME,
                    poster_path,
                    "jpg",
                    {
                        "content_type": "image/jpeg",
                        "width": proxy_width,
                        "height": proxy_height,
                        "at_ms": duration_ms // 2,
                        "metadata_stripped": True,
                    },
                ),
                (
                    AssetKind.FILMSTRIP,
                    filmstrip_path,
                    "jpg",
                    {
                        "content_type": "image/jpeg",
                        "columns": 6,
                        "rows": 2,
                        "frame_width": 160,
                        "duration_ms": duration_ms,
                        "metadata_stripped": True,
                    },
                ),
                (
                    AssetKind.KEYFRAME_INDEX,
                    keyframe_index_path,
                    "json",
                    {
                        "content_type": "application/json",
                        "entry_count": len(keyframes),
                        "source_time_base": primary_video.get("time_base"),
                        "source_frame_rate": primary_video.get("avg_frame_rate")
                        or primary_video.get("r_frame_rate"),
                    },
                ),
                (
                    AssetKind.SCENE_INDEX,
                    scene_index_path,
                    "json",
                    {
                        "content_type": "application/json",
                        "entry_count": len(scenes),
                        "threshold": 0.35,
                        "duration_ms": duration_ms,
                    },
                ),
            ]
            video_derivatives.extend(
                (
                    AssetKind.VIDEO_THUMBNAIL,
                    thumbnail["path"],
                    "jpg",
                    {
                        "content_type": "image/jpeg",
                        "set_id": str(ctx.job.id),
                        "index": thumbnail["index"],
                        "count": len(video_thumbnails),
                        "at_ms": thumbnail["at_ms"],
                        "maximum_width": 320,
                        "sampling": "even-source-time",
                        "metadata_stripped": True,
                    },
                )
                for thumbnail in video_thumbnails
            )
        if stream is None:
            if media_kind not in {MediaKind.IMAGE, MediaKind.VIDEO}:
                raise RuntimeError("no supported audio, image, or video stream in uploaded file")
            async with ctx.session_factory() as session:
                media = await session.get(MediaFile, media_id)
                source = await session.get(Asset, source.id)
                if media is None or source is None:
                    raise RuntimeError("media or source disappeared during ingest")
                media.kind = media_kind
                media.mime_type = str(content_type) if content_type else None
                media.original_filename = str(
                    (source.meta or {}).get("original_filename") or media.display_name
                )
                image_details = (
                    await asyncio.to_thread(
                        media_catalog.image_metadata,
                        src_path,
                        media.privacy_mode,
                    )
                    if media_kind == MediaKind.IMAGE
                    else {}
                )
                media.captured_at = (
                    media.captured_at
                    or media_catalog.image_captured_at(image_details)
                    or media_catalog.captured_at(probe)
                )
                media.orientation = (
                    media_catalog.image_orientation(image_details)
                    if image_details
                    else media_catalog.orientation(probe)
                )
                media.gps = (
                    media_catalog.image_gps(image_details, media.privacy_mode)
                    if image_details
                    else media_catalog.gps_metadata(probe, media.privacy_mode)
                )
                source_metadata = {
                    **media_catalog.extracted_metadata(probe, media.privacy_mode),
                    **image_details,
                    **(media.source_metadata or {}),
                }
                if media_kind == MediaKind.IMAGE:
                    source_metadata["advisory_authenticity"] = (
                        media_authenticity.metadata_manipulation_indicators(
                            image_details,
                            original_filename=media.original_filename,
                        )
                    )
                media.source_metadata = source_metadata
                media.probe = media_catalog.sanitize_probe(probe, media.privacy_mode)
                media.duration_ms = ffmpeg.duration_ms(probe)
                await media_catalog.sync_streams(session, media, source, probe)
                rendition = (
                    await session.execute(
                        sa.select(MediaRendition).where(MediaRendition.asset_id == source.id)
                    )
                ).scalar_one_or_none()
                video = ffmpeg.video_stream(probe)
                if rendition is not None and video is not None:
                    rendition.width = video.get("width")
                    rendition.height = video.get("height")
                    rendition.duration_ms = media.duration_ms
                if media_kind == MediaKind.IMAGE:
                    rendered = await asyncio.to_thread(
                        media_catalog.generate_photo_renditions,
                        src_path,
                        ctx.work_dir / "photo-renditions",
                    )
                    for kind, key in (
                        (AssetKind.PHOTO_PREVIEW, "preview"),
                        (AssetKind.THUMBNAIL, "thumbnail"),
                    ):
                        output = rendered[key]
                        await assets_svc.add_asset(
                            session,
                            ctx.storage,
                            project_id=media.project_id,
                            media_file_id=media.id,
                            kind=kind,
                            src=output["path"],
                            ext="jpg",
                            job=ctx.job,
                            parents=[source],
                            meta={
                                "content_type": "image/jpeg",
                                "width": output["width"],
                                "height": output["height"],
                                "orientation_applied": True,
                                "metadata_stripped": True,
                            },
                        )
                for kind, path, ext, meta in video_derivatives:
                    await assets_svc.add_asset(
                        session,
                        ctx.storage,
                        project_id=media.project_id,
                        media_file_id=media.id,
                        kind=kind,
                        src=path,
                        ext=ext,
                        job=ctx.job,
                        parents=[source],
                        meta={
                            **meta,
                            "source_sha256": source.sha256,
                        },
                    )
                await _register_hls_assets(
                    session,
                    ctx,
                    media,
                    source,
                    hls_variants,
                    retain_source=retain_source,
                )
                media.status = MediaStatus.READY
                media.error = None
                await events.emit(
                    session,
                    "media",
                    media_file_id=str(media.id),
                    status="ready",
                )
                await session.commit()
            return
        channel_labels = channel_audio.source_channel_labels(stream)
        channels = len(channel_labels)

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
            media.kind = media_kind
            media.mime_type = str(content_type) if content_type else None
            media.original_filename = str(
                (source.meta or {}).get("original_filename") or media.display_name
            )
            media.captured_at = media.captured_at or media_catalog.captured_at(probe)
            media.orientation = media_catalog.orientation(probe)
            media.gps = media_catalog.gps_metadata(probe, media.privacy_mode)
            media.source_metadata = {
                **media_catalog.extracted_metadata(probe, media.privacy_mode),
                **(media.source_metadata or {}),
            }
            media.probe = media_catalog.sanitize_probe(probe, media.privacy_mode)
            media.duration_ms = ffmpeg.duration_ms(probe) or peaks_data["duration_ms"]
            attached_source = await session.get(Asset, source.id)
            if attached_source is None:
                raise RuntimeError("source disappeared during ingest")
            await media_catalog.sync_streams(session, media, attached_source, probe)
            original_rendition = (
                await session.execute(
                    sa.select(MediaRendition).where(MediaRendition.asset_id == source.id)
                )
            ).scalar_one_or_none()
            if original_rendition is not None:
                original_rendition.duration_ms = media.duration_ms
                if primary_video is not None:
                    original_rendition.width = primary_video.get("width")
                    original_rendition.height = primary_video.get("height")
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
                if kind == AssetKind.MASTER_WAV:
                    derivative_meta = {
                        "content_type": "audio/wav",
                        "sample_rate": MASTER_RATE,
                        "channels": channels,
                        "channel_labels": channel_labels,
                        "channel_layout": stream.get("channel_layout"),
                    }
                elif kind == AssetKind.PROXY_WAV:
                    derivative_meta = {
                        "content_type": "audio/wav",
                        "sample_rate": PROXY_RATE,
                        "channels": 1,
                    }
                else:
                    derivative_meta = {"content_type": "application/json"}
                await assets_svc.add_asset(
                    session,
                    ctx.storage,
                    project_id=media.project_id,
                    media_file_id=media.id,
                    kind=kind,
                    src=path,
                    ext=ext,
                    job=ctx.job,
                    parents=[attached_source] if retain_source else None,
                    meta={
                        **provenance,
                        **derivative_meta,
                    },
                )
            for kind, path, ext, meta in video_derivatives:
                await assets_svc.add_asset(
                    session,
                    ctx.storage,
                    project_id=media.project_id,
                    media_file_id=media.id,
                    kind=kind,
                    src=path,
                    ext=ext,
                    job=ctx.job,
                    parents=[attached_source] if retain_source else None,
                    meta={**provenance, **meta},
                )
            await _register_hls_assets(
                session,
                ctx,
                media,
                attached_source,
                hls_variants,
                retain_source=retain_source,
            )
            discarded_source_uri: str | None = None
            if not retain_source and attached_source is not None:
                discarded_source_uri = attached_source.uri
                await session.delete(attached_source)
            media.status = MediaStatus.READY
            media.error = None
            if ctx.job.payload.get("process_after_ingest") is True:
                project = await session.get(Project, media.project_id)
                if project is None:
                    raise RuntimeError("project disappeared during ingest")
                job_type, lane, extra, params = await pipeline_svc.resolve_pipeline_job(
                    session,
                    project,
                )
                await queue.enqueue(
                    session,
                    type=job_type,
                    lane=lane,
                    payload={
                        "media_file_id": str(media.id),
                        "params": params,
                        **extra,
                    },
                    project_id=media.project_id,
                    media_file_id=media.id,
                    internal_chain=True,
                )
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
