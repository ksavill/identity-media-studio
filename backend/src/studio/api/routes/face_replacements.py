"""Requests for generative face replacement."""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    get_app_settings,
    get_registry,
    get_session,
    require_admin,
    require_user,
)
from studio.core.config import Settings
from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    EditProject,
    EditSequence,
    FaceReplacementRequest,
    Identity,
    IdentityObservation,
    IdentityReference,
    IdentityReferenceStatus,
    IdentityStatus,
    Job,
    JobStatus,
    JobType,
    Lane,
    MediaFile,
    MediaKind,
    ModelProvider,
    ObservationModality,
    ObservationStatus,
    ProviderLifecycle,
    TimelineRevision,
    UserRole,
)
from studio.engines.base import EngineTask, ReplacementEngine
from studio.engines.registry import EngineRegistry
from studio.jobs import queue
from studio.services import assets as assets_svc
from studio.services import timeline as timeline_svc
from studio.services.engine_select import select_engine

router = APIRouter(tags=["face-replacement"], dependencies=[Depends(require_user)])


@dataclass
class _ReplacementPreparation:
    observation: IdentityObservation
    media: MediaFile
    source_asset: Asset
    target_identity: Identity
    target_reference: IdentityReference
    target_asset: Asset
    source_start_ms: int | None
    source_end_ms: int | None
    source_track_regions: list[dict]
    editor_binding: dict | None
    generation_parameters: dict
    material: dict
    parent: FaceReplacementRequest | None
    revision_number: int


def _video_track_regions(
    observation: IdentityObservation,
    *,
    start_ms: int,
    end_ms: int,
) -> list[dict]:
    samples = (observation.meta or {}).get("sampled_observations")
    if not isinstance(samples, list) or not samples:
        samples = [
            {
                "start_ms": observation.start_ms,
                "end_ms": observation.end_ms,
                "region": observation.region,
            }
        ]
    regions = []
    for sample in samples:
        if not isinstance(sample, dict) or not isinstance(sample.get("region"), dict):
            continue
        sample_start = max(start_ms, int(sample.get("start_ms") or start_ms))
        sample_end = min(end_ms, int(sample.get("end_ms") or end_ms))
        if sample_end <= sample_start:
            continue
        region = sample["region"]
        regions.append(
            {
                "start_ms": sample_start,
                "end_ms": sample_end,
                "x": max(0, round(float(region.get("x", 0)))),
                "y": max(0, round(float(region.get("y", 0)))),
                "width": max(2, round(float(region.get("width", 2)))),
                "height": max(2, round(float(region.get("height", 2)))),
            }
        )
    if not regions:
        raise HTTPException(422, "selected video range has no tracked face regions")
    return regions


async def _editor_binding(
    session: AsyncSession,
    body: schemas.FaceReplacementCreate,
    media: MediaFile,
    *,
    source_start_ms: int | None,
    source_end_ms: int | None,
) -> dict | None:
    if body.edit_sequence_id is None:
        return None
    if source_start_ms is None or source_end_ms is None:
        raise HTTPException(422, "editor replacement binding is available only for video")
    sequence = await session.get(EditSequence, body.edit_sequence_id)
    revision = await session.get(TimelineRevision, body.timeline_revision_id)
    if sequence is None or revision is None or revision.sequence_id != sequence.id:
        raise HTTPException(422, "editor sequence revision is unavailable")
    if sequence.current_revision_id != revision.id:
        raise HTTPException(409, "editor binding must use the current immutable revision")
    edit_project = await session.get(EditProject, sequence.edit_project_id)
    if edit_project is None or edit_project.project_id != media.project_id:
        raise HTTPException(422, "editor sequence does not belong to the source project")
    try:
        snapshot = timeline_svc.normalize_snapshot(
            dict(revision.snapshot),
            frame_rate_num=sequence.frame_rate_num,
            frame_rate_den=sequence.frame_rate_den,
        )
    except timeline_svc.TimelineValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    clip = next(
        (
            clip
            for track in snapshot.get("tracks", [])
            for clip in track.get("clips", [])
            if str(clip.get("id")) == str(body.timeline_clip_id)
        ),
        None,
    )
    if (
        clip is None
        or not clip.get("enabled", True)
        or str(clip.get("media_file_id")) != str(media.id)
    ):
        raise HTTPException(422, "editor clip is unavailable or uses different media")
    clip_start_ms = timeline_svc.frames_to_milliseconds(
        int(clip["source_start_frame"]),
        sequence.frame_rate_num,
        sequence.frame_rate_den,
    )
    clip_end_ms = timeline_svc.frames_to_milliseconds(
        int(clip["source_end_frame"]),
        sequence.frame_rate_num,
        sequence.frame_rate_den,
    )
    if source_start_ms < clip_start_ms or source_end_ms > clip_end_ms:
        raise HTTPException(422, "selected track range must stay inside the bound editor clip")
    return {
        "sequence_id": str(sequence.id),
        "revision_id": str(revision.id),
        "revision_number": revision.revision,
        "revision_input_hash": revision.input_hash,
        "clip_id": str(body.timeline_clip_id),
        "clip_source_start_frame": int(clip["source_start_frame"]),
        "clip_source_end_frame": int(clip["source_end_frame"]),
    }


async def _revision_parent(
    session: AsyncSession,
    body: schemas.FaceReplacementCreate,
    actor: AuthenticatedUser,
) -> FaceReplacementRequest | None:
    if body.parent_request_id is None:
        if body.revision_reason.strip():
            raise HTTPException(422, "revision_reason requires a parent_request_id")
        return None
    parent = await session.get(FaceReplacementRequest, body.parent_request_id)
    if parent is None:
        raise HTTPException(404, "parent face replacement request not found")
    if actor.role != UserRole.ADMIN and parent.requested_by != actor.email:
        raise HTTPException(403, "parent face replacement request is restricted")
    if parent.status != "succeeded" or parent.output_asset_id is None:
        raise HTTPException(
            409,
            "corrective revisions require a completed output",
        )
    if (
        parent.source_observation_id != body.source_observation_id
        or parent.target_identity_id != body.target_identity_id
    ):
        raise HTTPException(
            422,
            "a corrective revision must retain the source observation and target identity",
        )
    if len(body.revision_reason.strip()) < 10:
        raise HTTPException(422, "a corrective revision requires a specific reason")
    if parent.revision_number >= 100:
        raise HTTPException(409, "the corrective revision depth limit has been reached")
    return parent


async def _prepare_face_replacement(
    session: AsyncSession,
    body: schemas.FaceReplacementCreate,
    actor: AuthenticatedUser,
) -> _ReplacementPreparation:
    parent = await _revision_parent(session, body, actor)
    observation = await session.get(IdentityObservation, body.source_observation_id)
    if (
        observation is None
        or observation.modality
        not in {
            ObservationModality.PHOTO_FACE,
            ObservationModality.VIDEO_FACE_TRACK,
        }
        or observation.status != ObservationStatus.ACTIVE
        or observation.media_file_id is None
        or observation.project_id is None
    ):
        raise HTTPException(422, "source must be an active photo face or video face track")
    media = await session.get(MediaFile, observation.media_file_id)
    is_video = observation.modality == ObservationModality.VIDEO_FACE_TRACK
    expected_media = {MediaKind.VIDEO, MediaKind.COMPOUND} if is_video else {MediaKind.IMAGE}
    if media is None or media.kind not in expected_media:
        raise HTTPException(422, "source observation modality does not match its media")
    if is_video:
        if observation.start_ms is None or observation.end_ms is None:
            raise HTTPException(422, "video face track has no bounded source range")
        source_start_ms = (
            body.source_start_ms if body.source_start_ms is not None else observation.start_ms
        )
        source_end_ms = body.source_end_ms if body.source_end_ms is not None else observation.end_ms
        if source_start_ms < observation.start_ms or source_end_ms > observation.end_ms:
            raise HTTPException(422, "video replacement range must stay inside the face track")
        source_track_regions = _video_track_regions(
            observation,
            start_ms=source_start_ms,
            end_ms=source_end_ms,
        )
        source_asset = await assets_svc.latest_of_kind(
            session,
            media.id,
            AssetKind.SOURCE,
        )
    else:
        if body.source_start_ms is not None or body.source_end_ms is not None:
            raise HTTPException(422, "photo replacement does not accept a source time range")
        source_start_ms = None
        source_end_ms = None
        source_track_regions = []
        source_asset = await assets_svc.latest_of_kind(
            session,
            media.id,
            AssetKind.SOURCE,
        )
    if source_asset is None:
        detail = (
            "original video is unavailable; re-ingest with source retention enabled "
            "before requesting face replacement"
            if is_video
            else "original source media is unavailable"
        )
        raise HTTPException(409, detail)
    target_identity = await session.get(Identity, body.target_identity_id)
    if target_identity is None or target_identity.status != IdentityStatus.ACTIVE:
        raise HTTPException(404, "target identity not found")
    if observation.identity_id == target_identity.id:
        raise HTTPException(422, "source and target identities must be different")
    target_reference = await session.get(IdentityReference, body.target_reference_id)
    if (
        target_reference is None
        or target_reference.identity_id != target_identity.id
        or target_reference.status != IdentityReferenceStatus.ACTIVE
        or target_reference.modality != ObservationModality.PHOTO_FACE
    ):
        raise HTTPException(422, "target must be an active photo reference")
    target_observation = await session.get(
        IdentityObservation,
        target_reference.observation_id,
    )
    target_asset = (
        await session.get(Asset, target_observation.asset_id)
        if target_observation and target_observation.asset_id
        else None
    )
    if (
        target_asset is None
        or target_asset.kind != AssetKind.IDENTITY_CROP
    ):
        raise HTTPException(409, "target reference has no face crop")
    editor_binding = await _editor_binding(
        session,
        body,
        media,
        source_start_ms=source_start_ms,
        source_end_ms=source_end_ms,
    )
    if parent is not None and (
        parent.source_modality != observation.modality.value
        or parent.source_start_ms != source_start_ms
        or parent.source_end_ms != source_end_ms
        or parent.edit_sequence_id != body.edit_sequence_id
        or (parent.integrated_timeline_revision_id or parent.timeline_revision_id)
        != body.timeline_revision_id
        or parent.timeline_clip_id != body.timeline_clip_id
    ):
        raise HTTPException(
            422,
            "a corrective revision must retain its media, range, and editor scope",
        )

    generation_parameters = dict(body.parameters)
    generation_parameters.setdefault(
        "seed",
        int(
            hashlib.sha256(f"{source_asset.sha256}:{target_asset.sha256}".encode()).hexdigest()[:8],
            16,
        ),
    )
    material = {
        "schema": "identity-media-studio.face-replacement-request.v2",
        "project_id": str(media.project_id),
        "media_file_id": str(media.id),
        "source_asset_id": str(source_asset.id),
        "source_asset_sha256": source_asset.sha256,
        "source_observation_id": str(observation.id),
        "source_identity_id": (str(observation.identity_id) if observation.identity_id else None),
        "source_modality": observation.modality.value,
        "source_start_ms": source_start_ms,
        "source_end_ms": source_end_ms,
        "source_region": observation.region,
        "source_track_regions": source_track_regions,
        "target_identity_id": str(target_identity.id),
        "target_reference_id": str(target_reference.id),
        "target_asset_id": str(target_asset.id),
        "target_asset_sha256": target_asset.sha256,
        "parameters": generation_parameters,
        "use_context": body.use_context,
        "disclosure": body.disclosure.strip(),
        "parent_request_id": str(parent.id) if parent else None,
        "parent_output_asset_id": (
            str(parent.output_asset_id) if parent and parent.output_asset_id else None
        ),
        "revision_number": (parent.revision_number + 1) if parent else 1,
        "revision_reason": body.revision_reason.strip(),
        "editor_binding": editor_binding,
    }
    return _ReplacementPreparation(
        observation=observation,
        media=media,
        source_asset=source_asset,
        target_identity=target_identity,
        target_reference=target_reference,
        target_asset=target_asset,
        source_start_ms=source_start_ms,
        source_end_ms=source_end_ms,
        source_track_regions=source_track_regions,
        editor_binding=editor_binding,
        generation_parameters=generation_parameters,
        material=material,
        parent=parent,
        revision_number=(parent.revision_number + 1) if parent else 1,
    )


def _replacement_input_hash(material: dict) -> tuple[dict, str]:
    exact_material = dict(material)
    digest = hashlib.sha256(
        json.dumps(
            exact_material,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    return exact_material, digest


@router.post("/face-replacement-emergency-disable")
async def emergency_disable_face_replacement(
    body: schemas.FaceReplacementEmergencyDisableIn,
    actor: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    providers = list((await session.execute(sa.select(ModelProvider).with_for_update())).scalars())
    replacement_providers = [
        provider for provider in providers if EngineTask.REPLACEMENT.value in provider.capabilities
    ]
    for provider in replacement_providers:
        provider.enabled = False
        provider.lifecycle = ProviderLifecycle.DISABLED
    jobs = list(
        (
            await session.execute(
                sa.select(Job)
                .where(
                    Job.type == JobType.FACE_REPLACEMENT,
                    Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
                )
                .with_for_update()
            )
        ).scalars()
    )
    canceled_at = datetime.now(UTC)
    for job in jobs:
        job.status = JobStatus.CANCELED
        job.finished_at = canceled_at
        await events.emit(
            session,
            "job",
            job_id=str(job.id),
            type=job.type.value,
            status=job.status.value,
            project_id=str(job.project_id) if job.project_id else None,
            media_file_id=str(job.media_file_id) if job.media_file_id else None,
            progress=job.progress,
            message="Canceled by face-replacement emergency disable",
        )
    if jobs:
        await session.execute(
            sa.update(FaceReplacementRequest)
            .where(FaceReplacementRequest.job_id.in_([job.id for job in jobs]))
            .values(
                status="failed",
                error=f"Emergency disabled by {actor.email}: {body.reason.strip()}",
            )
        )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="face_replacement_emergency_disabled",
            entity_type="face_replacement_control",
            entity_id=None,
            details={
                "reason": body.reason.strip(),
                "disabled_provider_ids": [str(provider.id) for provider in replacement_providers],
                "canceled_job_ids": [str(job.id) for job in jobs],
            },
        )
    )
    await events.emit(
        session,
        "face_replacement",
        action="emergency_disabled",
        disabled_providers=len(replacement_providers),
        canceled_jobs=len(jobs),
    )
    await session.commit()
    return {
        "disabled_providers": len(replacement_providers),
        "canceled_jobs": len(jobs),
        "reason": body.reason.strip(),
    }


@router.post(
    "/face-replacements/preview",
    response_model=schemas.FaceReplacementPreviewOut,
)
async def preview_face_replacement(
    body: schemas.FaceReplacementCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    prepared = await _prepare_face_replacement(session, body, actor)
    _, digest = _replacement_input_hash(prepared.material)
    blockers: list[str] = []
    provider = None
    if not blockers:
        try:
            engine, _ = await select_engine(
                session,
                registry,
                EngineTask.REPLACEMENT,
                settings,
                None,
                project_id=prepared.media.project_id,
                routing_context={
                    "preview": True,
                    "input_hash": digest,
                    "use_context": body.use_context,
                    "synthetic_identity": True,
                },
                request_id=f"face-replacement-preview:{digest}",
                persist=False,
            )
            requested_kind = (
                "video"
                if prepared.observation.modality == ObservationModality.VIDEO_FACE_TRACK
                else "image"
            )
            if (
                not isinstance(engine, ReplacementEngine)
                or requested_kind not in engine.supported_media_kinds
            ):
                blockers.append(
                    f"selected provider does not support {requested_kind} replacement"
                )
            else:
                provider = {
                    "id": engine.id,
                    "version": engine.version,
                    "media_kind": requested_kind,
                }
        except (KeyError, RuntimeError, ValueError) as exc:
            blockers.append(f"no promoted replacement provider is eligible: {exc}")
    warnings: list[str] = []
    if (
        prepared.observation.modality == ObservationModality.VIDEO_FACE_TRACK
        and prepared.editor_binding is None
    ):
        warnings.append(
            "video output is track-bounded but is not bound to an immutable editor clip"
        )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="face_replacement_previewed",
            entity_type="face_replacement_preview",
            entity_id=digest,
            details={
                "eligible": not blockers,
                "project_id": str(prepared.media.project_id),
                "source_observation_id": str(prepared.observation.id),
                "target_identity_id": str(prepared.target_identity.id),
                "provider": provider,
            },
        )
    )
    await session.commit()
    return schemas.FaceReplacementPreviewOut(
        eligible=not blockers,
        input_hash=digest,
        source_media_file_id=prepared.media.id,
        source_observation_id=prepared.observation.id,
        source_crop_asset_id=prepared.observation.asset_id,
        source_identity_id=prepared.observation.identity_id,
        source_modality=prepared.observation.modality.value,
        source_start_ms=prepared.source_start_ms,
        source_end_ms=prepared.source_end_ms,
        source_region=prepared.observation.region,
        target_identity_id=prepared.target_identity.id,
        target_display_name=prepared.target_identity.display_name,
        target_reference_id=prepared.target_reference.id,
        target_reference_asset_id=prepared.target_asset.id,
        provider=provider,
        blockers=blockers,
        warnings=warnings,
        disclosure=body.disclosure.strip(),
        parent_request_id=(prepared.parent.id if prepared.parent else None),
        revision_number=prepared.revision_number,
        edit_sequence_id=body.edit_sequence_id,
        timeline_revision_id=body.timeline_revision_id,
        timeline_clip_id=body.timeline_clip_id,
    )


@router.post(
    "/face-replacements",
    response_model=schemas.FaceReplacementOut,
    status_code=201,
)
async def create_face_replacement(
    body: schemas.FaceReplacementCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    registry: EngineRegistry = Depends(get_registry),
):
    if not registry.for_task(EngineTask.REPLACEMENT):
        raise HTTPException(
            409,
            {
                "code": "face_replacement_coming_soon",
                "message": (
                    "Face replacement is Coming soon; no production replacement "
                    "adapter is installed."
                ),
            },
        )
    prepared = await _prepare_face_replacement(session, body, actor)
    parent = prepared.parent
    observation = prepared.observation
    media = prepared.media
    source_asset = prepared.source_asset
    target_identity = prepared.target_identity
    target_reference = prepared.target_reference
    generation_parameters = prepared.generation_parameters
    _, digest = _replacement_input_hash(prepared.material)
    replacement = FaceReplacementRequest(
        project_id=media.project_id,
        media_file_id=media.id,
        source_asset_id=source_asset.id,
        source_observation_id=observation.id,
        source_modality=observation.modality.value,
        source_start_ms=prepared.source_start_ms,
        source_end_ms=prepared.source_end_ms,
        source_identity_id=observation.identity_id,
        target_identity_id=target_identity.id,
        target_reference_id=target_reference.id,
        parameters=generation_parameters,
        use_context=body.use_context,
        disclosure=body.disclosure.strip(),
        requested_by=actor.email,
        status="ready",
        parent_request_id=parent.id if parent else None,
        revision_number=(parent.revision_number + 1) if parent else 1,
        revision_reason=body.revision_reason.strip(),
        edit_sequence_id=body.edit_sequence_id,
        timeline_revision_id=body.timeline_revision_id,
        timeline_clip_id=body.timeline_clip_id,
        editor_integration_status=("pending" if prepared.editor_binding else "not_requested"),
    )
    session.add(replacement)
    await session.flush()
    session.add(
        AuditEvent(
            actor=actor.email,
            action="face_replacement_requested",
            entity_type="face_replacement_request",
            entity_id=str(replacement.id),
            details={
                "input_hash": digest,
                "source_observation_id": str(observation.id),
                "source_modality": observation.modality.value,
                "source_start_ms": prepared.source_start_ms,
                "source_end_ms": prepared.source_end_ms,
                "target_identity_id": str(target_identity.id),
                "parent_request_id": str(parent.id) if parent else None,
                "revision_number": replacement.revision_number,
                "revision_reason": replacement.revision_reason,
            },
        )
    )
    await session.commit()
    await session.refresh(replacement)
    return replacement


@router.get(
    "/face-replacements",
    response_model=list[schemas.FaceReplacementOut],
)
async def list_face_replacements(
    project_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    statement = sa.select(FaceReplacementRequest)
    if project_id is not None:
        statement = statement.where(FaceReplacementRequest.project_id == project_id)
    if actor.role != UserRole.ADMIN:
        statement = statement.where(FaceReplacementRequest.requested_by == actor.email)
    return list(
        (
            await session.execute(
                statement.order_by(
                    FaceReplacementRequest.created_at.desc(),
                    FaceReplacementRequest.id.desc(),
                ).limit(limit)
            )
        ).scalars()
    )


@router.get(
    "/face-replacements/{request_id}",
    response_model=schemas.FaceReplacementOut,
)
async def get_face_replacement(
    request_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    replacement = await session.get(FaceReplacementRequest, request_id)
    if replacement is None:
        raise HTTPException(404, "face replacement request not found")
    if actor.role != UserRole.ADMIN and replacement.requested_by != actor.email:
        raise HTTPException(403, "face replacement request is restricted")
    return replacement


@router.post(
    "/face-replacements/{request_id}/execute",
    response_model=schemas.JobOut,
    status_code=201,
)
async def execute_face_replacement(
    request_id: uuid.UUID,
    body: schemas.FaceReplacementExecuteIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    registry: EngineRegistry = Depends(get_registry),
    settings: Settings = Depends(get_app_settings),
):
    replacement = await session.get(
        FaceReplacementRequest,
        request_id,
        with_for_update=True,
    )
    if replacement is None:
        raise HTTPException(404, "face replacement request not found")
    if actor.role != UserRole.ADMIN and replacement.requested_by != actor.email:
        raise HTTPException(403, "face replacement request is restricted")
    if replacement.status not in {"ready", "failed"}:
        raise HTTPException(
            409,
            f"face replacement is {replacement.status}, not executable",
        )
    try:
        engine, _ = await select_engine(
            session,
            registry,
            EngineTask.REPLACEMENT,
            settings,
            body.engine,
            project_id=replacement.project_id,
            routing_context={
                "use_context": replacement.use_context,
                "synthetic_identity": True,
                "source_modality": replacement.source_modality,
                "source_start_ms": replacement.source_start_ms,
                "source_end_ms": replacement.source_end_ms,
                "edit_sequence_id": (
                    str(replacement.edit_sequence_id) if replacement.edit_sequence_id else None
                ),
            },
            request_id=f"face-replacement:{replacement.id}:preflight",
            persist=False,
        )
    except (KeyError, RuntimeError, ValueError) as exc:
        raise HTTPException(
            409,
            {
                "code": "replacement_provider_unavailable",
                "message": str(exc),
            },
        ) from None
    requested_kind = (
        "video"
        if replacement.source_modality == ObservationModality.VIDEO_FACE_TRACK.value
        else "image"
    )
    if (
        not isinstance(engine, ReplacementEngine)
        or requested_kind not in engine.supported_media_kinds
    ):
        raise HTTPException(
            409,
            f"selected replacement provider does not support {requested_kind} output",
        )
    if replacement.edit_sequence_id is not None:
        sequence = await session.get(EditSequence, replacement.edit_sequence_id)
        revision = await session.get(TimelineRevision, replacement.timeline_revision_id)
        if (
            sequence is None
            or revision is None
            or sequence.current_revision_id != revision.id
        ):
            replacement.editor_integration_status = "rebase_required"
            await session.commit()
            raise HTTPException(
                409,
                "the bound editor revision changed; create a new exact-input request",
            )
    job = await queue.enqueue(
        session,
        type=JobType.FACE_REPLACEMENT,
        lane=Lane.GPU,
        payload={
            "face_replacement_request_id": str(replacement.id),
            "engine": engine.id,
        },
        project_id=replacement.project_id,
        media_file_id=replacement.media_file_id,
    )
    replacement.job_id = job.id
    replacement.status = "queued"
    replacement.error = ""
    session.add(
        AuditEvent(
            actor=actor.email,
            action="face_replacement_queued",
            entity_type="face_replacement_request",
            entity_id=str(replacement.id),
            details={
                "job_id": str(job.id),
                "engine": engine.id,
            },
        )
    )
    await session.commit()
    return job
