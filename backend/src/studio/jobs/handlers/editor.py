"""Deterministic server-side rendering for immutable edit-sequence revisions."""

import hashlib
import hmac
import json
import uuid

import sqlalchemy as sa

from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    EditProject,
    EditSequence,
    MediaStream,
    MediaStreamType,
    TimelineRevision,
)
from studio.jobs.context import JobContext
from studio.media import ffmpeg
from studio.services import assets as assets_svc
from studio.services import (
    caption_qa,
    content_credentials,
    render_presets,
    render_validation,
)
from studio.services import timeline as timeline_svc


def _snapshot_hash(snapshot: dict) -> str:
    return hashlib.sha256(
        json.dumps(
            snapshot,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


async def handle_render_sequence(ctx: JobContext) -> None:
    sequence_id = uuid.UUID(ctx.job.payload["sequence_id"])
    revision_id = uuid.UUID(ctx.job.payload["revision_id"])
    snapshot = dict(ctx.job.payload["snapshot"])
    resolved_assets = dict(ctx.job.payload["resolved_assets"])
    actor = ctx.job.payload.get(
        "requested_by",
        f"worker:{ctx.job.worker_id or 'unknown'}",
    )
    async with ctx.session_factory() as session:
        sequence = await session.get(EditSequence, sequence_id)
        revision = await session.get(TimelineRevision, revision_id)
        if (
            sequence is None
            or revision is None
            or revision.sequence_id != sequence.id
            or revision.input_hash != _snapshot_hash(snapshot)
        ):
            raise RuntimeError("timeline revision changed or failed integrity validation")
        edit_project = await session.get(EditProject, sequence.edit_project_id)
        source_assets = {
            clip_id: await session.get(Asset, uuid.UUID(asset_id))
            for clip_id, asset_id in resolved_assets.items()
        }
        if any(asset is None for asset in source_assets.values()):
            raise RuntimeError("one or more timeline source assets are unavailable")
        media_ids = {
            asset.media_file_id
            for asset in source_assets.values()
            if asset is not None and asset.media_file_id is not None
        }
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
        project_id = edit_project.project_id
        sequence_settings = {
            "width": sequence.width,
            "height": sequence.height,
            "frame_rate_num": sequence.frame_rate_num,
            "frame_rate_den": sequence.frame_rate_den,
            "audio_sample_rate": sequence.audio_sample_rate,
        }

    render_snapshot = timeline_svc.normalize_snapshot(
        snapshot,
        frame_rate_num=sequence_settings["frame_rate_num"],
        frame_rate_den=sequence_settings["frame_rate_den"],
    )
    requested_scope = dict(
        ctx.job.payload.get("render_scope")
        or {"type": "full", "id": None, "label": None}
    )
    render_snapshot, render_scope = timeline_svc.scope_snapshot(
        render_snapshot,
        scope_type=str(requested_scope.get("type") or "full"),
        scope_id=(
            str(requested_scope["id"])
            if requested_scope.get("id") is not None
            else None
        ),
    )
    if render_scope != requested_scope:
        raise RuntimeError("render scope changed or failed integrity validation")
    preset = str(ctx.job.payload.get("preset") or "web_1080p")
    try:
        profile = render_presets.get_preset(preset)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from None
    caption_mode = str(ctx.job.payload.get("caption_mode") or "sidecar")
    width = profile.width or sequence_settings["width"]
    height = profile.height or sequence_settings["height"]
    video_tracks = [
        track
        for track in render_snapshot.get("tracks", [])
        if track.get("kind") == "video" and not track.get("muted")
    ]
    if not video_tracks:
        raise RuntimeError("timeline has no renderable video track")
    clips = sorted(
        [clip for clip in video_tracks[0].get("clips", []) if clip.get("enabled", True)],
        key=lambda clip: (int(clip["timeline_start_frame"]), str(clip["id"])),
    )
    if not clips:
        raise RuntimeError("timeline has no renderable video clips")
    has_titles = any(
        effect.get("type") == "title" and effect.get("enabled", True)
        for clip in clips
        for effect in list(clip.get("effects") or [])
    )
    title_font_path = None
    title_font_provenance = None
    if has_titles:
        title_font_path, title_font_provenance = ffmpeg.sequence_title_font(ctx.settings)

    await ctx.progress(0.08, f"normalizing {len(clips)} timeline clips")
    parts = []
    sources_manifest = []
    cursor_frames = 0
    for index, clip in enumerate(clips):
        timeline_start_frame = int(clip["timeline_start_frame"])
        if timeline_start_frame < cursor_frames:
            raise RuntimeError("primary video clips overlap; flatten or move them before render")
        if timeline_start_frame > cursor_frames:
            gap = (
                ctx.work_dir
                / f"part-{len(parts):04d}-gap.{profile.intermediate_extension}"
            )
            await ffmpeg.render_sequence_gap(
                gap,
                duration_frames=timeline_start_frame - cursor_frames,
                width=width,
                height=height,
                frame_rate_num=sequence_settings["frame_rate_num"],
                frame_rate_den=sequence_settings["frame_rate_den"],
                audio_sample_rate=sequence_settings["audio_sample_rate"],
                video_codec=profile.video_codec,
                video_crf=profile.video_crf,
                audio_codec=profile.audio_codec,
                audio_bitrate=profile.audio_bitrate,
            )
            parts.append(gap)
            cursor_frames = timeline_start_frame
        source_start_frame = int(clip["source_start_frame"])
        source_end_frame = int(clip["source_end_frame"])
        effects = timeline_svc.renderable_clip_effects(list(clip.get("effects") or []))
        asset = source_assets[str(clip["id"])]
        part = (
            ctx.work_dir
            / f"part-{len(parts):04d}-clip.{profile.intermediate_extension}"
        )
        await ffmpeg.render_sequence_clip(
            ctx.storage.path_for(asset.uri),
            part,
            source_start_frame=source_start_frame,
            source_end_frame=source_end_frame,
            width=width,
            height=height,
            frame_rate_num=sequence_settings["frame_rate_num"],
            frame_rate_den=sequence_settings["frame_rate_den"],
            audio_sample_rate=sequence_settings["audio_sample_rate"],
            has_audio=asset.media_file_id in audio_media_ids,
            effects=effects,
            title_font_path=title_font_path,
            video_codec=profile.video_codec,
            video_crf=profile.video_crf,
            audio_codec=profile.audio_codec,
            audio_bitrate=profile.audio_bitrate,
        )
        parts.append(part)
        duration_frames = source_end_frame - source_start_frame
        cursor_frames += duration_frames
        sources_manifest.append(
            {
                "clip_id": str(clip["id"]),
                "asset_id": str(asset.id),
                "asset_sha256": asset.sha256,
                "media_file_id": str(asset.media_file_id),
                "source_start_frame": source_start_frame,
                "source_end_frame": source_end_frame,
                "timeline_start_frame": timeline_start_frame,
                "timeline_end_frame": cursor_frames,
                "effects": effects,
                "source_start_ms": timeline_svc.frames_to_milliseconds(
                    source_start_frame,
                    sequence_settings["frame_rate_num"],
                    sequence_settings["frame_rate_den"],
                ),
                "source_end_ms": timeline_svc.frames_to_milliseconds(
                    source_end_frame,
                    sequence_settings["frame_rate_num"],
                    sequence_settings["frame_rate_den"],
                ),
            }
        )
        await ctx.progress(
            0.08 + 0.72 * ((index + 1) / len(clips)),
            f"normalized clip {index + 1} of {len(clips)}",
        )

    requested_duration_frames = render_scope.get("duration_frames")
    if requested_duration_frames is not None:
        requested_duration_frames = int(requested_duration_frames)
        if cursor_frames > requested_duration_frames:
            raise RuntimeError("scoped render exceeded its exact duration")
        if cursor_frames < requested_duration_frames:
            gap = (
                ctx.work_dir
                / f"part-{len(parts):04d}-trailing-gap.{profile.intermediate_extension}"
            )
            await ffmpeg.render_sequence_gap(
                gap,
                duration_frames=requested_duration_frames - cursor_frames,
                width=width,
                height=height,
                frame_rate_num=sequence_settings["frame_rate_num"],
                frame_rate_den=sequence_settings["frame_rate_den"],
                audio_sample_rate=sequence_settings["audio_sample_rate"],
                video_codec=profile.video_codec,
                video_crf=profile.video_crf,
                audio_codec=profile.audio_codec,
                audio_bitrate=profile.audio_bitrate,
            )
            parts.append(gap)
            cursor_frames = requested_duration_frames

    intermediate_output = (
        ctx.work_dir / f"sequence-render-intermediate.{profile.intermediate_extension}"
    )
    await ffmpeg.concat_sequence_parts(parts, intermediate_output)
    caption_path = None
    caption_metadata = None
    captions = list(render_snapshot.get("captions") or [])
    if caption_mode in {"sidecar", "burn_in"} and captions:
        caption_path = ctx.work_dir / "sequence-captions.vtt"
        caption_path.write_text(
            timeline_svc.captions_to_webvtt(
                captions,
                frame_rate_num=sequence_settings["frame_rate_num"],
                frame_rate_den=sequence_settings["frame_rate_den"],
            ),
            encoding="utf-8",
            newline="\n",
        )
        caption_report = caption_qa.evaluate_timeline_captions(
            captions,
            frame_rate_num=sequence_settings["frame_rate_num"],
            frame_rate_den=sequence_settings["frame_rate_den"],
        )
        if caption_mode == "burn_in" and not caption_report["passed"]:
            raise RuntimeError(
                "burned-in caption delivery failed QA: "
                + json.dumps(
                    caption_report["issues"],
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
        caption_metadata = {
            "mode": caption_mode,
            "format": "webvtt",
            "cue_count": len(captions),
            "sha256": hashlib.sha256(caption_path.read_bytes()).hexdigest(),
            "qa": caption_report,
        }
    elif caption_mode == "burn_in":
        raise RuntimeError("burned-in caption delivery requires at least one cue")
    if profile.output_kind == "audio":
        if caption_mode == "burn_in":
            raise RuntimeError("burned-in captions require a video delivery preset")
        output = ctx.work_dir / f"sequence-render.{profile.extension}"
        await ffmpeg.extract_sequence_audio(
            intermediate_output,
            output,
            audio_sample_rate=sequence_settings["audio_sample_rate"],
            audio_bitrate=profile.audio_bitrate or "256k",
        )
    elif caption_mode == "burn_in" and caption_path is not None:
        output = ctx.work_dir / f"sequence-render-burned-in.{profile.extension}"
        await ffmpeg.burn_sequence_captions(
            intermediate_output,
            output,
            captions=caption_path,
            video_codec=profile.video_codec,
            video_crf=profile.video_crf,
            audio_codec=profile.audio_codec,
            audio_bitrate=profile.audio_bitrate,
            audio_sample_rate=sequence_settings["audio_sample_rate"],
            frame_rate_num=sequence_settings["frame_rate_num"],
            frame_rate_den=sequence_settings["frame_rate_den"],
        )
    else:
        output = intermediate_output
    expected_duration_ms = timeline_svc.frames_to_milliseconds(
        cursor_frames,
        sequence_settings["frame_rate_num"],
        sequence_settings["frame_rate_den"],
    )
    duration_tolerance_ms = max(
        100,
        (
            2000 * sequence_settings["frame_rate_den"]
            + sequence_settings["frame_rate_num"]
            - 1
        )
        // sequence_settings["frame_rate_num"],
    )
    pre_credential_validation = render_validation.validate_render_probe(
        await ffmpeg.probe(output),
        profile,
        expected_width=width,
        expected_height=height,
        expected_duration_ms=expected_duration_ms,
        expected_audio_sample_rate=sequence_settings["audio_sample_rate"],
        duration_tolerance_ms=duration_tolerance_ms,
    )
    if not pre_credential_validation["passed"]:
        raise RuntimeError(
            "render failed technical validation: "
            + json.dumps(
                pre_credential_validation["issues"],
                sort_keys=True,
                separators=(",", ":"),
            )
        )
    technical_validation = {
        "passed": True,
        "pre_credentials": pre_credential_validation,
        "post_credentials": None,
    }
    manifest = {
        "schema": "identity-media-studio.sequence-render.v2",
        "sequence_id": str(sequence_id),
        "revision_id": str(revision_id),
        "revision_input_hash": _snapshot_hash(snapshot),
        "preset": preset,
        "render_scope": render_scope,
        "output": {
            "kind": profile.output_kind,
            "container": profile.extension,
            "content_type": profile.content_type,
            "width": width,
            "height": height,
            "video_codec": profile.video_codec if profile.output_kind == "video" else None,
            "audio_codec": profile.audio_codec,
            "frame_rate_num": sequence_settings["frame_rate_num"],
            "frame_rate_den": sequence_settings["frame_rate_den"],
            "audio_sample_rate": sequence_settings["audio_sample_rate"],
            "duration_frames": cursor_frames,
            "duration_ms": expected_duration_ms,
        },
        "sources": sources_manifest,
        "render_dependencies": {
            "title_font": title_font_provenance,
        },
        "captions": caption_metadata,
        "chapters": {
            "count": len(render_snapshot.get("chapters", [])),
            "items": [
                {
                    "id": str(chapter["id"]),
                    "title": str(chapter["title"]),
                    "start_frame": int(chapter["start_frame"]),
                    "end_frame": int(chapter["end_frame"]),
                }
                for chapter in render_snapshot.get("chapters", [])
            ],
        },
        "reason": str(ctx.job.payload.get("reason") or ""),
        "technical_validation": technical_validation,
    }
    credential = await content_credentials.embed_and_verify(
        output,
        internal_manifest=manifest,
        settings=ctx.settings,
        work_dir=ctx.work_dir / "c2pa",
    )
    output = credential.path
    post_credential_validation = render_validation.validate_render_probe(
        await ffmpeg.probe(output),
        profile,
        expected_width=width,
        expected_height=height,
        expected_duration_ms=expected_duration_ms,
        expected_audio_sample_rate=sequence_settings["audio_sample_rate"],
        duration_tolerance_ms=duration_tolerance_ms,
    )
    technical_validation["post_credentials"] = post_credential_validation
    technical_validation["passed"] = bool(post_credential_validation["passed"])
    if not post_credential_validation["passed"]:
        raise RuntimeError(
            "credentialed render failed technical validation: "
            + json.dumps(
                post_credential_validation["issues"],
                sort_keys=True,
                separators=(",", ":"),
            )
        )
    if credential.metadata is not None:
        manifest["content_credentials"] = credential.metadata
    canonical = json.dumps(
        manifest,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    manifest["integrity"] = {
        "payload_sha256": digest,
        "signature_algorithm": "hmac-sha256",
        "signature": hmac.new(
            ctx.settings.secret_key.get_secret_value().encode("utf-8"),
            digest.encode("ascii"),
            hashlib.sha256,
        ).hexdigest(),
    }

    await ctx.progress(0.92, "saving sequence render")
    async with ctx.session_factory() as session:
        parents = [
            await session.get(Asset, uuid.UUID(asset_id)) for asset_id in resolved_assets.values()
        ]
        asset = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=project_id,
            media_file_id=None,
            kind=AssetKind.SEQUENCE_RENDER,
            src=output,
            ext=profile.extension,
            job=ctx.job,
            parents=[parent for parent in parents if parent is not None],
            meta={
                "content_type": profile.content_type,
                "output_kind": profile.output_kind,
                "preset": preset,
                "caption_mode": caption_mode,
                "render_scope": render_scope,
                "sequence_id": str(sequence_id),
                "revision_id": str(revision_id),
                "revision_input_hash": revision.input_hash,
                "width": width,
                "height": height,
                "video_codec": (
                    profile.video_codec if profile.output_kind == "video" else None
                ),
                "audio_codec": profile.audio_codec,
                "duration_frames": cursor_frames,
                "duration_ms": expected_duration_ms,
                "technical_validation": technical_validation,
                "manifest": manifest,
            },
        )
        caption_asset = None
        if caption_mode == "sidecar" and caption_path is not None:
            caption_asset = await assets_svc.add_asset(
                session,
                ctx.storage,
                project_id=project_id,
                media_file_id=None,
                kind=AssetKind.CAPTION_SOURCE,
                src=caption_path,
                ext="vtt",
                job=ctx.job,
                parents=[asset],
                meta={
                    "content_type": "text/vtt; charset=utf-8",
                    "sequence_id": str(sequence_id),
                    "revision_id": str(revision_id),
                    "render_scope": render_scope,
                    "frame_rate_num": sequence_settings["frame_rate_num"],
                    "frame_rate_den": sequence_settings["frame_rate_den"],
                    "cue_count": len(captions),
                    "manifest": manifest,
                },
            )
            asset.meta = {
                **asset.meta,
                "caption_asset_id": str(caption_asset.id),
            }
        session.add(
            AuditEvent(
                actor=actor,
                action="sequence_rendered",
                entity_type="asset",
                entity_id=str(asset.id),
                details={
                    "sequence_id": str(sequence_id),
                    "revision_id": str(revision_id),
                    "revision_input_hash": revision.input_hash,
                    "render_scope": render_scope,
                    "payload_sha256": digest,
                    "preset": preset,
                    "output_kind": profile.output_kind,
                    "caption_mode": caption_mode,
                    "caption_asset_id": (
                        str(caption_asset.id) if caption_asset is not None else None
                    ),
                },
            )
        )
        await session.commit()
