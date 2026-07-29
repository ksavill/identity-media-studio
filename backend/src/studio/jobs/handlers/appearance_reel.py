"""Deterministic identity appearance-reel rendering."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid

import sqlalchemy as sa

from studio import events
from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    Identity,
    IdentityObservation,
    MediaFile,
    MediaStream,
    MediaStreamType,
    ObservationModality,
    ObservationStatus,
)
from studio.jobs.context import JobContext
from studio.media import ffmpeg
from studio.services import assets as assets_svc
from studio.services import content_credentials
from studio.services import timeline as timeline_svc

FRAME_RATE_NUM = 30_000
FRAME_RATE_DEN = 1_001
AUDIO_SAMPLE_RATE = 48_000
OUTPUT_WIDTH = 1_280
OUTPUT_HEIGHT = 720


def _evenly_select(rows: list[tuple[IdentityObservation, MediaFile]], maximum: int):
    if len(rows) <= maximum:
        return rows
    if maximum == 1:
        return [rows[0]]
    indexes = [
        round(index * (len(rows) - 1) / (maximum - 1))
        for index in range(maximum)
    ]
    return [rows[index] for index in indexes]


def _bounded_range(
    observation: IdentityObservation,
    media: MediaFile,
    *,
    context_ms: int,
    maximum_clip_ms: int,
) -> tuple[int, int]:
    if observation.start_ms is None or observation.end_ms is None:
        raise RuntimeError("an appearance reel requires bounded video observations")
    duration = media.duration_ms
    if duration is None or duration <= 0:
        raise RuntimeError(f"media {media.id} has no usable duration")
    start = max(0, observation.start_ms - context_ms)
    end = min(duration, observation.end_ms + context_ms)
    if end - start > maximum_clip_ms:
        center = (observation.start_ms + observation.end_ms) // 2
        start = max(0, center - maximum_clip_ms // 2)
        end = min(duration, start + maximum_clip_ms)
        start = max(0, end - maximum_clip_ms)
    if end <= start:
        raise RuntimeError(f"appearance {observation.id} has no renderable duration")
    return start, end


async def handle_render_appearance_reel(ctx: JobContext) -> None:
    identity_id = uuid.UUID(ctx.job.payload["identity_id"])
    project_id = uuid.UUID(ctx.job.payload["project_id"])
    observation_ids = [
        uuid.UUID(value) for value in ctx.job.payload.get("observation_ids") or []
    ]
    if not observation_ids:
        raise RuntimeError("appearance reel has no requested observations")
    actor = str(
        ctx.job.payload.get("requested_by")
        or f"worker:{ctx.job.worker_id or 'unknown'}"
    )
    context_ms = int(ctx.job.payload["context_ms"])
    maximum_clips = int(ctx.job.payload["maximum_clips"])
    maximum_clip_ms = int(ctx.job.payload["maximum_clip_ms"])
    maximum_total_ms = int(ctx.job.payload["maximum_total_ms"])

    async with ctx.session_factory() as session:
        identity = await session.get(Identity, identity_id)
        if identity is None:
            raise RuntimeError("appearance-reel identity no longer exists")
        rows = (
            await session.execute(
                sa.select(IdentityObservation, MediaFile)
                .join(MediaFile, MediaFile.id == IdentityObservation.media_file_id)
                .where(
                    IdentityObservation.id.in_(observation_ids),
                    IdentityObservation.identity_id == identity_id,
                    IdentityObservation.project_id == project_id,
                    IdentityObservation.status == ObservationStatus.ACTIVE,
                    IdentityObservation.modality
                    == ObservationModality.VIDEO_FACE_TRACK,
                    IdentityObservation.start_ms.is_not(None),
                    IdentityObservation.end_ms.is_not(None),
                )
                .order_by(
                    MediaFile.created_at,
                    MediaFile.id,
                    IdentityObservation.start_ms,
                    IdentityObservation.id,
                )
            )
        ).all()
        if {row.id for row, _media in rows} != set(observation_ids):
            raise RuntimeError(
                "one or more requested appearances changed; review and submit a new reel"
            )
        selected = _evenly_select(rows, maximum_clips)
        planned: list[dict] = []
        total_ms = 0
        for observation, media in selected:
            start_ms, end_ms = _bounded_range(
                observation,
                media,
                context_ms=context_ms,
                maximum_clip_ms=maximum_clip_ms,
            )
            remaining = maximum_total_ms - total_ms
            if remaining < 500:
                break
            if end_ms - start_ms > remaining:
                end_ms = start_ms + remaining
            planned.append(
                {
                    "observation": observation,
                    "media": media,
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                }
            )
            total_ms += end_ms - start_ms
        if not planned:
            raise RuntimeError("appearance reel has no ranges within its duration budget")

        media_ids = {row["media"].id for row in planned}
        source_assets: dict[uuid.UUID, Asset] = {}
        for media_id in media_ids:
            source = await assets_svc.latest_of_kind(
                session,
                media_id,
                AssetKind.VIDEO_PROXY,
            )
            if source is None:
                source = await assets_svc.latest_of_kind(
                    session,
                    media_id,
                    AssetKind.SOURCE,
                )
            if source is None:
                raise RuntimeError(f"media {media_id} has no renderable video source")
            source_assets[media_id] = source
        audio_media_ids = set(
            (
                await session.execute(
                    sa.select(MediaStream.media_file_id).where(
                        MediaStream.media_file_id.in_(media_ids),
                        MediaStream.type == MediaStreamType.AUDIO,
                    )
                )
            ).scalars()
        )

    await ctx.progress(0.08, f"normalizing {len(planned)} appearance clips")
    parts = []
    source_manifest = []
    duration_frames = 0
    for index, item in enumerate(planned):
        observation = item["observation"]
        media = item["media"]
        source = source_assets[media.id]
        start_frame = timeline_svc.milliseconds_to_frames(
            item["start_ms"],
            FRAME_RATE_NUM,
            FRAME_RATE_DEN,
        )
        end_frame = max(
            start_frame + 1,
            timeline_svc.milliseconds_to_frames(
                item["end_ms"],
                FRAME_RATE_NUM,
                FRAME_RATE_DEN,
            ),
        )
        part = ctx.work_dir / f"appearance-{index:04d}.mp4"
        await ffmpeg.render_sequence_clip(
            ctx.storage.path_for(source.uri),
            part,
            source_start_frame=start_frame,
            source_end_frame=end_frame,
            width=OUTPUT_WIDTH,
            height=OUTPUT_HEIGHT,
            frame_rate_num=FRAME_RATE_NUM,
            frame_rate_den=FRAME_RATE_DEN,
            audio_sample_rate=AUDIO_SAMPLE_RATE,
            has_audio=media.id in audio_media_ids,
        )
        parts.append(part)
        clip_frames = end_frame - start_frame
        source_manifest.append(
            {
                "index": index,
                "observation_id": str(observation.id),
                "media_file_id": str(media.id),
                "media_name": media.display_name,
                "source_asset_id": str(source.id),
                "source_sha256": source.sha256,
                "source_start_ms": item["start_ms"],
                "source_end_ms": item["end_ms"],
                "source_start_frame": start_frame,
                "source_end_frame": end_frame,
                "reel_start_frame": duration_frames,
                "reel_end_frame": duration_frames + clip_frames,
                "quality_score": observation.quality_score,
                "region": observation.region,
            }
        )
        duration_frames += clip_frames
        await ctx.progress(
            0.08 + 0.7 * ((index + 1) / len(planned)),
            f"normalized appearance {index + 1} of {len(planned)}",
        )

    output = ctx.work_dir / "identity-appearance-reel.mp4"
    await ffmpeg.concat_sequence_parts(parts, output)
    manifest = {
        "schema": "identity-media-studio.identity-appearance-reel.v1",
        "identity": {
            "id": str(identity_id),
            "display_name": identity.display_name,
        },
        "project_id": str(project_id),
        "requested_by": actor,
        "reason": str(ctx.job.payload.get("reason") or ""),
        "selection": {
            "requested_observation_count": len(observation_ids),
            "rendered_clip_count": len(source_manifest),
            "maximum_clips": maximum_clips,
            "maximum_clip_ms": maximum_clip_ms,
            "maximum_total_ms": maximum_total_ms,
            "context_ms": context_ms,
            "truncated": len(source_manifest) < len(observation_ids),
            "strategy": "chronological-even-sampling",
        },
        "output": {
            "width": OUTPUT_WIDTH,
            "height": OUTPUT_HEIGHT,
            "frame_rate_num": FRAME_RATE_NUM,
            "frame_rate_den": FRAME_RATE_DEN,
            "audio_sample_rate": AUDIO_SAMPLE_RATE,
            "duration_frames": duration_frames,
            "duration_ms": timeline_svc.frames_to_milliseconds(
                duration_frames,
                FRAME_RATE_NUM,
                FRAME_RATE_DEN,
            ),
        },
        "sources": source_manifest,
    }
    credential = await content_credentials.embed_and_verify(
        output,
        internal_manifest=manifest,
        settings=ctx.settings,
        work_dir=ctx.work_dir / "c2pa",
    )
    output = credential.path
    if credential.metadata is not None:
        manifest["content_credentials"] = credential.metadata

    await ctx.progress(0.9, "saving appearance reel")
    async with ctx.session_factory() as session:
        canonical = json.dumps(
            manifest,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
        digest = hashlib.sha256(canonical).hexdigest()
        manifest["integrity"] = {
            "payload_sha256": digest,
            "signature_algorithm": "hmac-sha256",
            "signature": hmac.new(
                ctx.settings.secret_key.get_secret_value().encode(),
                digest.encode("ascii"),
                hashlib.sha256,
            ).hexdigest(),
        }
        parent_ids = {
            source.id for source in source_assets.values()
        } | {
            item["observation"].asset_id
            for item in planned
            if item["observation"].asset_id is not None
        }
        parents = list(
            (
                await session.execute(
                    sa.select(Asset).where(Asset.id.in_(parent_ids))
                )
            ).scalars()
        )
        asset = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=project_id,
            media_file_id=None,
            kind=AssetKind.APPEARANCE_REEL,
            src=output,
            ext="mp4",
            job=ctx.job,
            parents=parents,
            meta={
                "content_type": "video/mp4",
                "report_type": "identity_appearance_reel",
                "identity_id": str(identity_id),
                "project_id": str(project_id),
                "clip_count": len(source_manifest),
                "duration_ms": manifest["output"]["duration_ms"],
                "width": OUTPUT_WIDTH,
                "height": OUTPUT_HEIGHT,
                "manifest": manifest,
            },
        )
        session.add(
            AuditEvent(
                actor=actor,
                action="identity_appearance_reel_rendered",
                entity_type="asset",
                entity_id=str(asset.id),
                details={
                    "identity_id": str(identity_id),
                    "project_id": str(project_id),
                    "clip_count": len(source_manifest),
                    "duration_frames": duration_frames,
                    "payload_sha256": digest,
                },
            )
        )
        await events.emit(
            session,
            "identity",
            action="appearance_reel_rendered",
            identity_id=str(identity_id),
            project_id=str(project_id),
            asset_id=str(asset.id),
            clip_count=len(source_manifest),
        )
        await session.commit()
    await ctx.progress(0.99, f"saved {len(source_manifest)}-clip appearance reel")
