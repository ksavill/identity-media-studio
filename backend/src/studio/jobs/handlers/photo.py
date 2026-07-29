"""Evaluated photo face detection, observations, crops, and identity matching."""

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
from studio.engines.base import DetectionEngine, EngineTask
from studio.jobs.context import JobContext
from studio.services import assets as assets_svc
from studio.services import content_credentials, face_naming, media_catalog, photo_clusters
from studio.services import identities as identities_svc
from studio.services.engine_select import select_engine


async def handle_analyze_photo(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    params = dict(ctx.job.payload.get("params") or {})
    force = bool(params.get("force"))
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None or media.kind != MediaKind.IMAGE:
            raise RuntimeError("photo analysis requires a ready image")
        existing = list(
            (
                await session.execute(
                    sa.select(IdentityObservation).where(
                        IdentityObservation.media_file_id == media.id,
                        IdentityObservation.modality == ObservationModality.PHOTO_FACE,
                        IdentityObservation.status == ObservationStatus.ACTIVE,
                    )
                )
            ).scalars()
        )
        if existing and not force:
            await ctx.progress(0.98, f"{len(existing)} face observations already analyzed")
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
        source = await assets_svc.latest_of_kind(session, media.id, AssetKind.SOURCE)
        preview = await assets_svc.latest_of_kind(
            session,
            media.id,
            AssetKind.PHOTO_PREVIEW,
        )
        analysis_input = preview or source
        if source is None or analysis_input is None:
            raise RuntimeError("photo source is unavailable")
        engine, secrets = await select_engine(
            session,
            ctx.engines,
            EngineTask.DETECTION,
            ctx.settings,
            params.get("engine"),
            project_id=media.project_id,
            job_id=ctx.job.id,
        )
    assert isinstance(engine, DetectionEngine)

    await ctx.progress(0.1, f"detecting faces with {engine.id}")
    input_path = ctx.storage.path_for(analysis_input.uri)
    detections = await asyncio.to_thread(engine.detect, input_path, params, secrets)
    face_detections = [row for row in detections if row.label == "face"]

    await ctx.progress(0.55, f"saving {len(face_detections)} face observations")
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None:
            raise RuntimeError("photo disappeared during analysis")
        policy = await face_naming.project_policy(session, media.project_id)
        naming_enabled = bool(policy is not None and policy.enabled)
        source = await session.get(type(source), source.id)
        analysis_input = await session.get(type(analysis_input), analysis_input.id)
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
        embedding_releases: set[tuple[str, str | None]] = set()
        for index, detection in enumerate(face_detections):
            attributes = dict(detection.attributes or {})
            vector = attributes.pop("embedding", None)
            model_id = str(attributes.pop("embedding_model", engine.id))
            model_version = attributes.pop("embedding_version", engine.version)
            crop_path = ctx.work_dir / "face-crops" / f"face-{index:04d}.jpg"
            crop_details = await asyncio.to_thread(
                media_catalog.crop_photo_region,
                input_path,
                detection.region,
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
                parents=[analysis_input],
                meta={
                    "content_type": "image/jpeg",
                    "width": crop_details["width"],
                    "height": crop_details["height"],
                    "source_region": detection.region,
                    "source_bounds": crop_details["source_bounds"],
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
                modality=ObservationModality.PHOTO_FACE,
                source_entity_type="photo_face",
                source_entity_id=observation_id,
                region=detection.region,
                quality_score=attributes.get("quality_score"),
                engine_id=engine.id,
                engine_version=engine.version,
                meta={
                    "detection_confidence": detection.confidence,
                    "attributes": attributes,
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
                model_version=str(model_version) if model_version is not None else None,
                vector=vector,
                normalized=True,
                evaluated_job_id=ctx.job.id,
                route_decision_id=(
                    route_decision.id if route_decision is not None else None
                ),
            )
            embedding_releases.add(
                (model_id, str(model_version) if model_version is not None else None)
            )
            if not naming_enabled or policy is None:
                continue
            candidates = await identities_svc.candidate_identities(
                session,
                [observation.id],
                limit=1,
                max_distance=max(0.0, 1.0 - policy.minimum_confidence),
            )
            if not candidates:
                continue
            candidate = candidates[0]
            if candidate["confidence"] < policy.minimum_confidence:
                continue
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
        cluster_summaries: list[dict] = []
        if naming_enabled and policy is not None:
            for model_id, model_version in sorted(
                embedding_releases,
                key=lambda value: (value[0], value[1] or ""),
            ):
                cluster_summaries.extend(
                    await photo_clusters.rebuild_unknown_face_clusters(
                        session,
                        project_id=media.project_id,
                        model_id=model_id,
                        model_version=model_version,
                        threshold=policy.clustering_distance,
                        actor=actor,
                    )
                )
        report_path = ctx.work_dir / "photo-analysis.json"
        report_path.write_text(
            json.dumps(
                {
                    "schema": "identity-media-studio.photo-analysis.v1",
                    "media_file_id": str(media.id),
                    "engine": {"id": engine.id, "version": engine.version},
                    "route_decision_id": (str(route_decision.id) if route_decision else None),
                    "observation_ids": [str(row.id) for row in observations],
                    "suggestion_ids": [str(row.id) for row in suggestions],
                    "unknown_face_clusters": cluster_summaries,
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
            kind=AssetKind.PHOTO_ANALYSIS,
            src=report_path,
            ext="json",
            job=ctx.job,
            engine=engine,
            params=params,
            parents=[source],
            meta={
                "face_count": len(observations),
                "suggestion_count": len(suggestions),
                "cluster_count": len(cluster_summaries),
                "automatic_naming_enabled": naming_enabled,
            },
        )
        await session.commit()
    await ctx.progress(
        0.98,
        f"{len(face_detections)} faces; {len(suggestions)} names applied",
    )


async def handle_redact_photo(ctx: JobContext) -> None:
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    observation_ids = [uuid.UUID(str(value)) for value in ctx.job.payload["observation_ids"]]
    mode = str(ctx.job.payload.get("mode", "blur"))
    actor = ctx.job.payload.get(
        "requested_by",
        f"worker:{ctx.job.worker_id or 'unknown'}",
    )
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None or media.kind != MediaKind.IMAGE:
            raise RuntimeError("photo redaction requires an image")
        source = await assets_svc.latest_of_kind(session, media.id, AssetKind.SOURCE)
        if source is None:
            raise RuntimeError("photo source is unavailable")
        observations = list(
            (
                await session.execute(
                    sa.select(IdentityObservation).where(
                        IdentityObservation.id.in_(observation_ids),
                        IdentityObservation.media_file_id == media.id,
                        IdentityObservation.modality == ObservationModality.PHOTO_FACE,
                        IdentityObservation.status == ObservationStatus.ACTIVE,
                    )
                )
            ).scalars()
        )
        if {row.id for row in observations} != set(observation_ids):
            raise RuntimeError("one or more redaction observations are unavailable")
        source_id = source.id
        source_uri = source.uri
        source_sha256 = source.sha256
        project_id = media.project_id
        regions = [dict(row.region or {}) for row in observations]
        identity_ids = sorted(
            {str(row.identity_id) for row in observations if row.identity_id is not None}
        )
        crop_asset_ids = [row.asset_id for row in observations if row.asset_id is not None]

    await ctx.progress(0.2, f"rendering {mode} redactions")
    output = ctx.work_dir / "photo-redacted.jpg"
    render = await asyncio.to_thread(
        media_catalog.render_photo_redaction,
        ctx.storage.path_for(source_uri),
        regions,
        output,
        mode=mode,
    )
    manifest = {
        "schema": "identity-media-studio.photo-redaction.v1",
        "media_file_id": str(media_id),
        "source_asset_id": str(source_id),
        "source_sha256": source_sha256,
        "observation_ids": [str(value) for value in observation_ids],
        "identity_ids": identity_ids,
        "transform": render,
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
    await ctx.progress(0.9, "saving photo output")
    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None or media.project_id != project_id:
            raise RuntimeError("photo was removed before redaction could be saved")
        source = await session.get(Asset, source_id)
        if source is None:
            raise RuntimeError("photo source was removed before redaction could be saved")
        crop_assets = [await session.get(Asset, asset_id) for asset_id in crop_asset_ids]
        asset = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=media.project_id,
            media_file_id=media.id,
            kind=AssetKind.PHOTO_REDACTION,
            src=output,
            ext="jpg",
            job=ctx.job,
            parents=[source, *[row for row in crop_assets if row is not None]],
            meta={
                "content_type": "image/jpeg",
                "width": render["width"],
                "height": render["height"],
                "manifest": manifest,
            },
        )
        session.add(
            AuditEvent(
                actor=actor,
                action="photo_redaction_rendered",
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
