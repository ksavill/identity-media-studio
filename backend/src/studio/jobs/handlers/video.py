"""Evaluated video face tracking and identity matching."""

import asyncio
import hashlib
import hmac
import json
import uuid

import sqlalchemy as sa

from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    FaceNameSuggestion,
    FaceNameSuggestionStatus,
    IdentityObservation,
    MediaFile,
    MediaKind,
    ObservationModality,
    ObservationStatus,
    RouteDecision,
)
from studio.engines.base import EngineTask, TrackingEngine
from studio.jobs.context import JobContext
from studio.media import ffmpeg
from studio.services import assets as assets_svc
from studio.services import content_credentials, face_naming, media_catalog
from studio.services import identities as identities_svc
from studio.services.engine_select import select_engine


async def handle_analyze_video(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    params = dict(ctx.job.payload.get("params") or {})
    force = bool(params.get("force"))
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None or media.kind not in {MediaKind.VIDEO, MediaKind.COMPOUND}:
            raise RuntimeError("video analysis requires ready video media")
        existing = list(
            (
                await session.execute(
                    sa.select(IdentityObservation).where(
                        IdentityObservation.media_file_id == media.id,
                        IdentityObservation.modality == ObservationModality.VIDEO_FACE_TRACK,
                        IdentityObservation.status == ObservationStatus.ACTIVE,
                    )
                )
            ).scalars()
        )
        if existing and not force:
            await ctx.progress(0.98, f"{len(existing)} face tracks already analyzed")
            return
        if force:
            for observation in existing:
                observation.status = ObservationStatus.INVALIDATED
            await session.execute(
                sa.update(FaceNameSuggestion)
                .where(
                    FaceNameSuggestion.observation_id.in_(
                        [observation.id for observation in existing]
                    )
                )
                .values(status=FaceNameSuggestionStatus.SUPERSEDED)
            )
            await session.commit()
        source = await assets_svc.latest_of_kind(
            session,
            media.id,
            AssetKind.VIDEO_PROXY,
        ) or await assets_svc.latest_of_kind(session, media.id, AssetKind.SOURCE)
        if source is None:
            raise RuntimeError("video source or proxy is unavailable")
        engine, secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.TRACKING,
            ctx.settings,
            params.get("engine"),
            project_id=media.project_id,
            job_id=ctx.job.id,
        )
    assert isinstance(engine, TrackingEngine)

    await ctx.progress(0.1, f"tracking faces with {engine.id}")
    input_path = ctx.storage.path_for(source.uri)
    tracks = await asyncio.to_thread(engine.track, input_path, params, secrets)

    await ctx.progress(0.55, f"saving {len(tracks)} face tracks")
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None:
            raise RuntimeError("video disappeared during analysis")
        policy = await face_naming.project_policy(session, media.project_id)
        naming_enabled = bool(policy is not None and policy.enabled)
        source = await session.get(Asset, source.id)
        current_job = await session.get(type(ctx.job), ctx.job.id)
        route_decision = None
        if current_job and current_job.route_decision_ids:
            route_decision = await session.get(
                RouteDecision,
                uuid.UUID(str(current_job.route_decision_ids[-1])),
            )
        actor = ctx.job.payload.get(
            "requested_by",
            f"worker:{ctx.job.worker_id or 'unknown'}",
        )
        observations: list[IdentityObservation] = []
        suggestions: list[FaceNameSuggestion] = []
        for index, track in enumerate(tracks):
            attributes = dict(track.attributes or {})
            vector = attributes.pop("embedding", None)
            model_id = str(attributes.pop("embedding_model", engine.id))
            model_version = attributes.pop("embedding_version", engine.version)
            representative_time_ms = int(attributes.get("representative_time_ms", track.start_ms))
            representative_region = attributes.get("representative_region")
            if not isinstance(representative_region, dict):
                representative_region = track.observations[0].region
            frame_path = ctx.work_dir / "track-frames" / f"track-{index:04d}.jpg"
            crop_path = ctx.work_dir / "track-crops" / f"track-{index:04d}.jpg"
            frame_path.parent.mkdir(parents=True, exist_ok=True)
            await ffmpeg.extract_video_poster(
                input_path,
                frame_path,
                at_ms=representative_time_ms,
            )
            crop_details = await asyncio.to_thread(
                media_catalog.crop_photo_region,
                frame_path,
                representative_region,
                crop_path,
            )
            crop = await assets_svc.add_asset(
                session,
                ctx.storage,
                project_id=media.project_id,
                media_file_id=media.id,
                kind=AssetKind.IDENTITY_CROP,
                src=crop_path,
                ext="jpg",
                job=ctx.job,
                engine=engine,
                params=params,
                parents=[source],
                meta={
                    "content_type": "image/jpeg",
                    "width": crop_details["width"],
                    "height": crop_details["height"],
                    "source_region": representative_region,
                    "source_bounds": crop_details["source_bounds"],
                    "representative_time_ms": representative_time_ms,
                    "track_start_ms": track.start_ms,
                    "track_end_ms": track.end_ms,
                    "metadata_stripped": True,
                    "identity_assignment": "unassigned",
                },
            )
            observation_id = uuid.uuid4()
            observation = IdentityObservation(
                id=observation_id,
                project_id=media.project_id,
                media_file_id=media.id,
                asset_id=crop.id,
                modality=ObservationModality.VIDEO_FACE_TRACK,
                source_entity_type="video_face_track",
                source_entity_id=observation_id,
                start_ms=track.start_ms,
                end_ms=track.end_ms,
                region=representative_region,
                quality_score=attributes.get("quality_score"),
                engine_id=engine.id,
                engine_version=engine.version,
                meta={
                    "track_confidence": track.confidence,
                    "attributes": attributes,
                    "sampled_observations": [
                        {
                            "start_ms": row.start_ms,
                            "end_ms": row.end_ms,
                            "region": row.region,
                            "confidence": row.confidence,
                            "mouth_width_ratio": row.attributes.get("mouth_width_ratio"),
                            "active_speaker_score": row.attributes.get(
                                "active_speaker_score"
                            ),
                        }
                        for row in track.observations
                    ],
                    "route_decision_id": (str(route_decision.id) if route_decision else None),
                    "name_visibility": "unassigned",
                },
            )
            session.add(observation)
            await session.flush()
            observations.append(observation)
            if not isinstance(vector, list) or not vector:
                continue
            await identities_svc.add_observation_embedding(
                session,
                observation,
                model_id=model_id,
                model_version=(str(model_version) if model_version is not None else None),
                vector=vector,
                normalized=True,
                evaluated_job_id=ctx.job.id,
                route_decision_id=(
                    route_decision.id if route_decision is not None else None
                ),
            )
            if not naming_enabled or policy is None:
                continue
            candidates = await identities_svc.candidate_identities(
                session,
                [observation.id],
                limit=1,
                max_distance=max(0.0, 1.0 - policy.minimum_confidence),
            )
            if not candidates or candidates[0]["confidence"] < policy.minimum_confidence:
                continue
            candidate = candidates[0]
            suggestions.append(
                await face_naming.create_suggestion(
                    session,
                    observation=observation,
                    candidate=candidate,
                    policy=policy,
                    media=media,
                    route_decision=route_decision,
                    requester=actor,
                )
            )
        report_path = ctx.work_dir / "video-analysis.json"
        report_path.write_text(
            json.dumps(
                {
                    "schema": "identity-media-studio.video-face-analysis.v1",
                    "media_file_id": str(media.id),
                    "engine": {"id": engine.id, "version": engine.version},
                    "route_decision_id": (str(route_decision.id) if route_decision else None),
                    "observation_ids": [str(row.id) for row in observations],
                    "suggestion_ids": [str(row.id) for row in suggestions],
                    "automatic_naming_enabled": naming_enabled,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=media.project_id,
            media_file_id=media.id,
            kind=AssetKind.VIDEO_ANALYSIS,
            src=report_path,
            ext="json",
            job=ctx.job,
            engine=engine,
            params=params,
            parents=[source],
            meta={
                "track_count": len(observations),
                "suggestion_count": len(suggestions),
                "automatic_naming_enabled": naming_enabled,
            },
        )
        await session.commit()
    await ctx.progress(
        0.98,
        f"{len(tracks)} face tracks; {len(suggestions)} names applied",
    )


async def handle_redact_video(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    observation_ids = [uuid.UUID(str(value)) for value in ctx.job.payload["observation_ids"]]
    mode = str(ctx.job.payload.get("mode", "blur"))
    actor = ctx.job.payload.get(
        "requested_by",
        f"worker:{ctx.job.worker_id or 'unknown'}",
    )
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None or media.kind not in {MediaKind.VIDEO, MediaKind.COMPOUND}:
            raise RuntimeError("video redaction requires video media")
        source = await assets_svc.latest_of_kind(
            session,
            media.id,
            AssetKind.VIDEO_PROXY,
        ) or await assets_svc.latest_of_kind(session, media.id, AssetKind.SOURCE)
        if source is None:
            raise RuntimeError("video source or proxy is unavailable")
        observations = list(
            (
                await session.execute(
                    sa.select(IdentityObservation).where(
                        IdentityObservation.id.in_(observation_ids),
                        IdentityObservation.media_file_id == media.id,
                        IdentityObservation.modality == ObservationModality.VIDEO_FACE_TRACK,
                        IdentityObservation.status == ObservationStatus.ACTIVE,
                    )
                )
            ).scalars()
        )
        if {row.id for row in observations} != set(observation_ids):
            raise RuntimeError("one or more face tracks are unavailable")
        source_id = source.id
        source_uri = source.uri
        source_sha256 = source.sha256
        project_id = media.project_id
        crop_asset_ids = [row.asset_id for row in observations if row.asset_id is not None]
        identity_ids = sorted(
            {str(row.identity_id) for row in observations if row.identity_id is not None}
        )
        regions = []
        for observation in observations:
            samples = (observation.meta or {}).get("sampled_observations")
            if not isinstance(samples, list) or not samples:
                samples = [
                    {
                        "start_ms": observation.start_ms,
                        "end_ms": observation.end_ms,
                        "region": observation.region,
                    }
                ]
            for sample in samples:
                region = sample.get("region") if isinstance(sample, dict) else None
                if not isinstance(region, dict):
                    continue
                regions.append(
                    {
                        "observation_id": str(observation.id),
                        "start_ms": int(sample.get("start_ms") or observation.start_ms or 0),
                        "end_ms": int(sample.get("end_ms") or observation.end_ms or 1),
                        "x": max(0, round(float(region.get("x", 0)))),
                        "y": max(0, round(float(region.get("y", 0)))),
                        "width": max(2, round(float(region.get("width", 2)))),
                        "height": max(2, round(float(region.get("height", 2)))),
                    }
                )

    await ctx.progress(0.15, f"rendering {mode} over {len(regions)} tracked regions")
    output = ctx.work_dir / "video-redacted.mp4"
    await ffmpeg.render_video_redaction(
        ctx.storage.path_for(source_uri),
        output,
        regions=regions,
        mode=mode,
    )
    manifest = {
        "schema": "identity-media-studio.video-redaction.v1",
        "media_file_id": str(media_id),
        "source_asset_id": str(source_id),
        "source_sha256": source_sha256,
        "observation_ids": [str(value) for value in observation_ids],
        "identity_ids": identity_ids,
        "transform": {
            "mode": mode,
            "tracked_regions": regions,
            "metadata_stripped": True,
        },
        "reason": str(ctx.job.payload.get("reason") or ""),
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
    await ctx.progress(0.92, "saving video output")
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        source = await session.get(Asset, source_id)
        if media is None or media.project_id != project_id or source is None:
            raise RuntimeError("video source changed before redaction could be saved")
        crop_assets = [await session.get(Asset, asset_id) for asset_id in crop_asset_ids]
        asset = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=media.project_id,
            media_file_id=media.id,
            kind=AssetKind.VIDEO_REDACTION,
            src=output,
            ext="mp4",
            job=ctx.job,
            parents=[source, *[row for row in crop_assets if row is not None]],
            meta={
                "content_type": "video/mp4",
                "manifest": manifest,
            },
        )
        session.add(
            AuditEvent(
                actor=actor,
                action="video_redaction_rendered",
                entity_type="asset",
                entity_id=str(asset.id),
                details={
                    "media_file_id": str(media.id),
                    "observation_ids": [str(value) for value in observation_ids],
                    "mode": mode,
                    "payload_sha256": digest,
                },
            )
        )
        await session.commit()
