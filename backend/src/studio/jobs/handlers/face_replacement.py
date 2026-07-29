"""Execute a face replacement with routed provider provenance."""

import asyncio
import hashlib
import hmac
import json
import uuid
from copy import deepcopy
from pathlib import Path

from studio import events
from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    EditSequence,
    FaceReplacementRequest,
    IdentityObservation,
    IdentityReference,
    ObservationModality,
    ReviewActivity,
    ReviewState,
    ReviewThread,
    TimelineRevision,
)
from studio.engines.base import EngineTask, ReplacementEngine
from studio.jobs.context import JobContext
from studio.media import ffmpeg
from studio.services import assets as assets_svc
from studio.services import content_credentials, synthetic_media
from studio.services.engine_select import select_engine


def _timeline_snapshot_hash(snapshot: dict) -> str:
    return hashlib.sha256(
        json.dumps(
            snapshot,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


async def _integrate_editor_output(
    session,
    request: FaceReplacementRequest,
    output_asset: Asset,
    *,
    actor: str,
) -> TimelineRevision | None:
    if request.edit_sequence_id is None:
        return None
    sequence = await session.get(EditSequence, request.edit_sequence_id, with_for_update=True)
    source_revision = await session.get(TimelineRevision, request.timeline_revision_id)
    if (
        sequence is None
        or source_revision is None
        or source_revision.sequence_id != sequence.id
        or sequence.current_revision_id != source_revision.id
    ):
        request.editor_integration_status = "rebase_required"
        return None
    snapshot = deepcopy(source_revision.snapshot)
    clip = next(
        (
            clip
            for track in snapshot.get("tracks", [])
            for clip in track.get("clips", [])
            if str(clip.get("id")) == str(request.timeline_clip_id)
        ),
        None,
    )
    if clip is None or str(clip.get("media_file_id")) != str(request.media_file_id):
        request.editor_integration_status = "rebase_required"
        return None
    clip["asset_id"] = str(output_asset.id)
    clip["metadata"] = {
        **dict(clip.get("metadata") or {}),
        "face_replacement_request_id": str(request.id),
        "face_replacement_output_asset_id": str(output_asset.id),
        "synthetic_media": True,
    }
    revision = TimelineRevision(
        sequence_id=sequence.id,
        parent_id=source_revision.id,
        revision=source_revision.revision + 1,
        author=actor,
        note=f"Apply face replacement {str(request.id)[:8]}",
        input_hash=_timeline_snapshot_hash(snapshot),
        snapshot=snapshot,
    )
    session.add(revision)
    await session.flush()
    sequence.current_revision_id = revision.id
    request.integrated_timeline_revision_id = revision.id
    request.editor_integration_status = "applied"
    session.add(
        AuditEvent(
            actor=actor,
            action="face_replacement_applied_to_timeline",
            entity_type="edit_sequence",
            entity_id=str(sequence.id),
            details={
                "request_id": str(request.id),
                "output_asset_id": str(output_asset.id),
                "source_revision_id": str(source_revision.id),
                "integrated_revision_id": str(revision.id),
                "clip_id": str(request.timeline_clip_id),
            },
        )
    )
    await events.emit(
        session,
        "timeline",
        action="face_replacement_applied",
        sequence_id=str(sequence.id),
        revision_id=str(revision.id),
        revision=revision.revision,
        request_id=str(request.id),
    )
    return revision


async def handle_face_replacement(ctx: JobContext) -> None:
    request_id = uuid.UUID(ctx.job.payload["face_replacement_request_id"])
    actor = ctx.job.payload.get(
        "requested_by",
        f"worker:{ctx.job.worker_id or 'unknown'}",
    )
    try:
        async with ctx.session_factory() as session:
            request = await session.get(FaceReplacementRequest, request_id)
            if request is None:
                raise RuntimeError("face replacement request no longer exists")
            source = await session.get(Asset, request.source_asset_id)
            reference = await session.get(
                IdentityReference,
                request.target_reference_id,
            )
            target_observation = (
                await session.get(IdentityObservation, reference.observation_id)
                if reference
                else None
            )
            target = (
                await session.get(Asset, target_observation.asset_id)
                if target_observation and target_observation.asset_id
                else None
            )
            source_observation = await session.get(
                IdentityObservation,
                request.source_observation_id,
            )
            if source is None or target is None or source_observation is None:
                raise RuntimeError("face replacement source evidence is unavailable")
            if (
                source_observation.status.value != "active"
                or source_observation.modality.value != request.source_modality
            ):
                raise RuntimeError("face replacement evidence changed")
            track_regions = []
            if request.source_modality == ObservationModality.VIDEO_FACE_TRACK.value:
                samples = (source_observation.meta or {}).get("sampled_observations") or []
                for sample in samples:
                    if not isinstance(sample, dict) or not isinstance(sample.get("region"), dict):
                        continue
                    region = sample["region"]
                    start_ms = max(
                        request.source_start_ms or 0,
                        int(sample.get("start_ms") or request.source_start_ms or 0),
                    )
                    end_ms = min(
                        request.source_end_ms or int(sample.get("end_ms") or 0),
                        int(sample.get("end_ms") or request.source_end_ms or 0),
                    )
                    if end_ms > start_ms:
                        track_regions.append(
                            {
                                "start_ms": start_ms,
                                "end_ms": end_ms,
                                "x": max(0, round(float(region.get("x", 0)))),
                                "y": max(0, round(float(region.get("y", 0)))),
                                "width": max(2, round(float(region.get("width", 2)))),
                                "height": max(2, round(float(region.get("height", 2)))),
                            }
                        )
                if not track_regions:
                    raise RuntimeError("video replacement has no track regions")
            request.status = "running"
            await session.commit()
            engine, secrets = await select_engine(
                session,
                ctx.engines,
                EngineTask.REPLACEMENT,
                ctx.settings,
                ctx.job.payload.get("engine"),
                project_id=request.project_id,
                job_id=ctx.job.id,
            )
            request_parameters = {
                **request.parameters,
                "source_region": source_observation.region,
                "source_observation_id": str(source_observation.id),
                "target_identity_id": str(request.target_identity_id),
                "target_reference_id": str(request.target_reference_id),
                "disclosure": request.disclosure,
                "source_modality": request.source_modality,
                "source_start_ms": request.source_start_ms,
                "source_end_ms": request.source_end_ms,
                "track_regions": track_regions,
            }
            requested_media_kind = (
                "video"
                if request.source_modality == ObservationModality.VIDEO_FACE_TRACK.value
                else "image"
            )
            if (
                not isinstance(engine, ReplacementEngine)
                or requested_media_kind not in engine.supported_media_kinds
            ):
                raise RuntimeError(f"replacement provider does not support {requested_media_kind}")
            project_id = request.project_id
            media_file_id = request.media_file_id
            disclosure = request.disclosure
            source_id = source.id
            source_evidence_id = source_observation.asset_id
            target_id = target.id
            source_sha256 = source.sha256
            target_sha256 = target.sha256
            source_uri = source.uri
            target_uri = target.uri
            parent_request_id = request.parent_request_id
            revision_number = request.revision_number
            revision_reason = request.revision_reason
            editor_binding = (
                {
                    "sequence_id": str(request.edit_sequence_id),
                    "revision_id": str(request.timeline_revision_id),
                    "clip_id": str(request.timeline_clip_id),
                }
                if request.edit_sequence_id
                else None
            )
            parent_request = (
                await session.get(FaceReplacementRequest, parent_request_id)
                if parent_request_id
                else None
            )
            parent_output = (
                await session.get(Asset, parent_request.output_asset_id)
                if parent_request and parent_request.output_asset_id
                else None
            )
            if parent_request_id and parent_output is None:
                raise RuntimeError("corrective revision parent output is unavailable")
            parent_output_id = parent_output.id if parent_output else None
            parent_output_sha256 = parent_output.sha256 if parent_output else None
        assert isinstance(engine, ReplacementEngine)

        await ctx.progress(0.12, f"running replacement with {engine.id}")
        source_path = ctx.storage.path_for(source_uri)
        target_path = ctx.storage.path_for(target_uri)
        audio_evidence = None
        if requested_media_kind == "video":
            provider_candidate = ctx.work_dir / "provider-video-candidate.mp4"
            provider_result = await asyncio.to_thread(
                engine.replace_video,
                source_path,
                target_path,
                provider_candidate,
                request_parameters,
                secrets,
            )
            if not provider_candidate.is_file() or provider_candidate.stat().st_size == 0:
                raise RuntimeError("replacement provider did not create a video candidate")
            source_probe, candidate_probe = await asyncio.gather(
                ffmpeg.probe(source_path),
                ffmpeg.probe(provider_candidate),
            )
            source_video = ffmpeg.video_stream(source_probe)
            candidate_video = ffmpeg.video_stream(candidate_probe)
            if (
                source_video is None
                or candidate_video is None
                or int(source_video.get("width") or 0) != int(candidate_video.get("width") or 0)
                or int(source_video.get("height") or 0) != int(candidate_video.get("height") or 0)
                or abs(
                    (ffmpeg.duration_ms(source_probe) or 0)
                    - (ffmpeg.duration_ms(candidate_probe) or 0)
                )
                > 100
            ):
                raise RuntimeError("replacement provider changed video dimensions or duration")
            output = ctx.work_dir / "face-replacement.mp4"
            source_audio_sha256 = await ffmpeg.media_audio_packet_sha256(source_path)
            await ffmpeg.composite_video_replacement(
                source_path,
                provider_candidate,
                output,
                regions=track_regions,
            )
            output_audio_sha256 = await ffmpeg.media_audio_packet_sha256(output)
            if output_audio_sha256 != source_audio_sha256:
                raise RuntimeError("Studio could not preserve the selected source audio")
            audio_evidence = {
                "preserved_by_stream_copy": True,
                "present": source_audio_sha256 is not None,
                "source_packet_sha256": source_audio_sha256,
                "output_packet_sha256": output_audio_sha256,
            }
        else:
            output = ctx.work_dir / "face-replacement.jpg"
            provider_result = await asyncio.to_thread(
                engine.replace,
                source_path,
                target_path,
                output,
                request_parameters,
                secrets,
            )
        if not isinstance(provider_result, dict) or not provider_result.get("disclosure_embedded"):
            raise RuntimeError("replacement provider did not attest synthetic disclosure embedding")
        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError("replacement provider did not create an output")
        manifest = {
            "schema": (
                "identity-media-studio.video-face-replacement.v1"
                if requested_media_kind == "video"
                else "identity-media-studio.face-replacement.v1"
            ),
            "request_id": str(request_id),
            "revision": {
                "number": revision_number,
                "parent_request_id": (str(parent_request_id) if parent_request_id else None),
                "parent_output_asset_id": (str(parent_output_id) if parent_output_id else None),
                "parent_output_sha256": parent_output_sha256,
                "reason": revision_reason,
            },
            "source": {
                "asset_id": str(source_id),
                "sha256": source_sha256,
                "observation_id": str(request_parameters["source_observation_id"]),
                "region": request_parameters["source_region"],
                "modality": request_parameters["source_modality"],
                "start_ms": request_parameters["source_start_ms"],
                "end_ms": request_parameters["source_end_ms"],
                "track_regions": track_regions,
            },
            "target": {
                "identity_id": str(request_parameters["target_identity_id"]),
                "reference_id": str(request_parameters["target_reference_id"]),
                "asset_id": str(target_id),
                "sha256": target_sha256,
            },
            "provider": {
                "id": engine.id,
                "version": engine.version,
                "result": provider_result,
            },
            "parameters": request_parameters,
            "disclosure": disclosure,
            "synthetic_media": True,
            "editor_binding": editor_binding,
            "audio": audio_evidence,
        }
        credential = await content_credentials.embed_and_verify(
            output,
            internal_manifest=manifest,
            settings=ctx.settings,
            work_dir=ctx.work_dir / "c2pa",
        )
        output = credential.path
        if requested_media_kind == "video":
            signed_audio_sha256 = await ffmpeg.media_audio_packet_sha256(output)
            if signed_audio_sha256 != audio_evidence["source_packet_sha256"]:
                raise RuntimeError("content-credential embedding changed source audio packets")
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
        if requested_media_kind == "video":
            output_ext = "mp4"
            output_content_type = "video/mp4"
            preview_ext = "mp4"
            preview_content_type = "video/mp4"
            output_probe = await ffmpeg.probe(output)
            output_video = ffmpeg.video_stream(output_probe)
            if output_video is None:
                raise RuntimeError("accepted replacement output has no video stream")
            source_width = int(output_video.get("width") or 0)
            source_height = int(output_video.get("height") or 0)
            if source_width <= 0 or source_height <= 0:
                raise RuntimeError("accepted replacement output has invalid dimensions")
            scale = min(1.0, 640 / max(source_width, source_height))
            preview_width = max(2, int(source_width * scale) // 2 * 2)
            preview_height = max(2, int(source_height * scale) // 2 * 2)
            overlay = ctx.work_dir / "video-disclosure-overlay.png"
            preview_details = await asyncio.to_thread(
                synthetic_media.generate_video_disclosure_overlay,
                overlay,
                width=preview_width,
                height=preview_height,
                disclosure=disclosure,
            )
            preview_details["maximum_dimension"] = 640
            preview = ctx.work_dir / "face-replacement-preview.mp4"
            await ffmpeg.render_synthetic_video_preview(
                output,
                overlay,
                preview,
                width=preview_width,
                height=preview_height,
            )
        else:
            output_ext = "jpg"
            output_content_type = "image/jpeg"
            preview_ext = "jpg"
            preview_content_type = "image/jpeg"
            preview = ctx.work_dir / "face-replacement-preview.jpg"
            preview_details = await asyncio.to_thread(
                synthetic_media.generate_restricted_preview,
                output,
                preview,
                disclosure=disclosure,
                secret=ctx.settings.secret_key.get_secret_value(),
                context={
                    "request_id": str(request_id),
                    "revision_number": revision_number,
                },
            )
        preview_manifest = {
            "schema": (
                "identity-media-studio.video-face-replacement-preview.v1"
                if requested_media_kind == "video"
                else "identity-media-studio.face-replacement-preview.v1"
            ),
            "request_id": str(request_id),
            "revision_number": revision_number,
            "parent_request_id": (str(parent_request_id) if parent_request_id else None),
            "parent_output_sha256": await asyncio.to_thread(_sha256_file, output),
            "synthetic_media": True,
            "restricted_review_preview": True,
            "disclosure": disclosure,
            "transform": preview_details,
            "source_modality": request_parameters["source_modality"],
            "source_start_ms": request_parameters["source_start_ms"],
            "source_end_ms": request_parameters["source_end_ms"],
        }
        preview_credential = await content_credentials.embed_and_verify(
            preview,
            internal_manifest=preview_manifest,
            settings=ctx.settings,
            work_dir=ctx.work_dir / "c2pa-preview",
        )
        preview = preview_credential.path
        if preview_credential.metadata is not None:
            preview_manifest["content_credentials"] = preview_credential.metadata
        preview_canonical = json.dumps(
            preview_manifest,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        preview_digest = hashlib.sha256(preview_canonical).hexdigest()
        preview_manifest["integrity"] = {
            "payload_sha256": preview_digest,
            "signature_algorithm": "hmac-sha256",
            "signature": hmac.new(
                ctx.settings.secret_key.get_secret_value().encode("utf-8"),
                preview_digest.encode("ascii"),
                hashlib.sha256,
            ).hexdigest(),
        }
        await ctx.progress(0.9, "saving synthetic output")
        async with ctx.session_factory() as session:
            request = await session.get(FaceReplacementRequest, request_id)
            if request is None:
                raise RuntimeError("face replacement request no longer exists")
            source = await session.get(Asset, source_id)
            target = await session.get(Asset, target_id)
            source_observation = await session.get(
                IdentityObservation,
                request.source_observation_id,
            )
            if (
                source is None
                or target is None
                or source.sha256 != source_sha256
                or target.sha256 != target_sha256
                or source_observation is None
                or source_observation.status.value != "active"
            ):
                raise RuntimeError("replacement evidence changed during generation")
            prior_output = await session.get(Asset, parent_output_id) if parent_output_id else None
            asset = await assets_svc.add_asset(
                session,
                ctx.storage,
                project_id=project_id,
                media_file_id=media_file_id,
                kind=AssetKind.FACE_REPLACEMENT_OUTPUT,
                src=output,
                ext=output_ext,
                job=ctx.job,
                engine=engine,
                params=request_parameters,
                parents=[parent for parent in (source, target, prior_output) if parent is not None],
                meta={
                    "content_type": output_content_type,
                    "synthetic_media": True,
                    "source_modality": request.source_modality,
                    "source_start_ms": request.source_start_ms,
                    "source_end_ms": request.source_end_ms,
                    "editor_binding": editor_binding,
                    "audio": audio_evidence,
                    "disclosure": disclosure,
                    "manifest": manifest,
                },
            )
            preview_asset = await assets_svc.add_asset(
                session,
                ctx.storage,
                project_id=project_id,
                media_file_id=media_file_id,
                kind=AssetKind.FACE_REPLACEMENT_PREVIEW,
                src=preview,
                ext=preview_ext,
                job=ctx.job,
                engine=engine,
                params={**request_parameters, "restricted_preview": True},
                parents=[asset],
                meta={
                    "content_type": preview_content_type,
                    "synthetic_media": True,
                    "restricted_review_preview": True,
                    "visible_disclosure": True,
                    "disclosure": disclosure,
                    "manifest": preview_manifest,
                    **preview_details,
                },
            )
            integrated_revision = await _integrate_editor_output(
                session,
                request,
                asset,
                actor=actor,
            )
            review = ReviewThread(
                project_id=project_id,
                media_file_id=media_file_id,
                identity_id=request.target_identity_id,
                subject_type="face_replacement_output",
                subject_id=str(request.id),
                title=f"Post-generation synthetic likeness QA · revision {revision_number}",
                description=(
                    "Compare source evidence, target reference, visibly disclosed "
                    "preview, and full output. Record artifact, identity-similarity, "
                    "disclosure, and scope findings before publication."
                ),
                state=ReviewState.NEEDS_REVIEW,
                assigned_to=None,
                created_by=actor,
                meta={
                    "request_id": str(request.id),
                    "parent_request_id": (
                        str(request.parent_request_id) if request.parent_request_id else None
                    ),
                    "revision_number": request.revision_number,
                    "revision_reason": request.revision_reason,
                    "source_evidence_asset_id": (
                        str(source_evidence_id) if source_evidence_id else None
                    ),
                    "target_reference_asset_id": str(target_id),
                    "preview_asset_id": str(preview_asset.id),
                    "output_asset_id": str(asset.id),
                    "source_modality": request.source_modality,
                    "source_start_ms": request.source_start_ms,
                    "source_end_ms": request.source_end_ms,
                    "editor_integration_status": request.editor_integration_status,
                    "integrated_timeline_revision_id": (
                        str(integrated_revision.id) if integrated_revision else None
                    ),
                    "disclosure": disclosure,
                    "qa_checklist": [
                        "identity_similarity",
                        "artifacts_and_edges",
                        "lighting_and_color",
                        "source_region_scope",
                        *(
                            [
                                "track_and_time_scope",
                                "temporal_consistency",
                                "occlusions_profile_and_lighting",
                                "original_audio_preserved",
                            ]
                            if requested_media_kind == "video"
                            else []
                        ),
                        "visible_disclosure",
                    ],
                },
            )
            session.add(review)
            await session.flush()
            session.add(
                ReviewActivity(
                    thread_id=review.id,
                    actor=actor,
                    action="created_from_face_replacement",
                    to_state=ReviewState.NEEDS_REVIEW,
                    details={
                        "request_id": str(request.id),
                        "preview_asset_id": str(preview_asset.id),
                        "output_asset_id": str(asset.id),
                    },
                )
            )
            request.output_asset_id = asset.id
            request.preview_asset_id = preview_asset.id
            request.review_thread_id = review.id
            request.status = "succeeded"
            request.error = ""
            session.add(
                AuditEvent(
                    actor=actor,
                    action="face_replacement_completed",
                    entity_type="face_replacement_request",
                    entity_id=str(request.id),
                    details={
                        "output_asset_id": str(asset.id),
                        "preview_asset_id": str(preview_asset.id),
                        "review_thread_id": str(review.id),
                        "provider_id": engine.id,
                        "provider_version": engine.version,
                        "payload_sha256": digest,
                        "source_modality": request.source_modality,
                        "editor_integration_status": request.editor_integration_status,
                        "integrated_timeline_revision_id": (
                            str(integrated_revision.id) if integrated_revision else None
                        ),
                    },
                )
            )
            await events.emit(
                session,
                "review",
                thread_id=str(review.id),
                action="created",
                state=review.state.value,
                assigned_to=review.assigned_to,
            )
            await events.emit(
                session,
                "face_replacement",
                request_id=str(request.id),
                status=request.status,
                output_asset_id=str(asset.id),
                source_modality=request.source_modality,
            )
            await session.commit()
    except Exception as exc:
        async with ctx.session_factory() as session:
            request = await session.get(FaceReplacementRequest, request_id)
            if request is not None:
                request.status = "failed"
                request.error = str(exc)[:2000]
                await session.commit()
        raise
