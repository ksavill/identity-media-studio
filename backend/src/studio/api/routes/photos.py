"""Photo renditions, face observations, and automatic naming."""

import json
import uuid
from typing import Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_session, require_admin, require_user
from studio.db.models import (
    AssetKind,
    AuditEvent,
    FaceNameSuggestion,
    FaceNamingPolicy,
    Identity,
    IdentityObservation,
    Job,
    JobStatus,
    JobType,
    Lane,
    MediaFile,
    MediaKind,
    ObservationModality,
    ObservationStatus,
    Project,
)
from studio.jobs import queue
from studio.services import assets as assets_svc
from studio.services import face_naming, face_track_export

router = APIRouter(tags=["photos"], dependencies=[Depends(require_user)])


@router.get(
    "/projects/{project_id}/face-naming-policy",
    response_model=schemas.FaceNamingPolicyOut | None,
)
async def get_face_naming_policy(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    return await face_naming.project_policy(session, project_id)


@router.put(
    "/projects/{project_id}/face-naming-policy",
    response_model=schemas.FaceNamingPolicyOut,
)
async def put_face_naming_policy(
    project_id: uuid.UUID,
    body: schemas.FaceNamingPolicyIn,
    actor: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    policy = await face_naming.project_policy(session, project_id)
    if policy is None:
        policy = FaceNamingPolicy(
            project_id=project_id,
            created_by=actor.email,
        )
        session.add(policy)
    data = body.model_dump()
    for key, value in data.items():
        setattr(policy, key, value)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="face_naming_policy_updated",
            entity_type="project",
            entity_id=str(project_id),
            details={
                "enabled": policy.enabled,
                "minimum_confidence": policy.minimum_confidence,
                "clustering_distance": policy.clustering_distance,
            },
        )
    )
    await session.commit()
    await session.refresh(policy)
    return policy


@router.get("/face-name-suggestions", response_model=list[schemas.FaceNameSuggestionOut])
async def list_face_name_suggestions(
    project_id: uuid.UUID | None = None,
    status: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    statement = (
        sa.select(FaceNameSuggestion)
        .join(
            IdentityObservation,
            IdentityObservation.id == FaceNameSuggestion.observation_id,
        )
        .order_by(
            FaceNameSuggestion.created_at.desc(),
            FaceNameSuggestion.id.desc(),
        )
    )
    if project_id is not None:
        statement = statement.where(IdentityObservation.project_id == project_id)
    if status:
        statement = statement.where(FaceNameSuggestion.status == status)
    return list((await session.execute(statement.limit(limit))).scalars())


@router.get("/media/{media_id}/faces", response_model=list[schemas.PhotoFaceOut])
async def list_photo_faces(
    media_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    media = await session.get(MediaFile, media_id)
    if media is None or media.kind not in {
        MediaKind.IMAGE,
        MediaKind.VIDEO,
        MediaKind.COMPOUND,
    }:
        raise HTTPException(404, "visual media not found")
    modality = (
        ObservationModality.PHOTO_FACE
        if media.kind == MediaKind.IMAGE
        else ObservationModality.VIDEO_FACE_TRACK
    )
    observations = list(
        (
            await session.execute(
                sa.select(IdentityObservation)
                .where(
                    IdentityObservation.media_file_id == media.id,
                    IdentityObservation.modality == modality,
                    IdentityObservation.status == ObservationStatus.ACTIVE,
                )
                .order_by(IdentityObservation.created_at, IdentityObservation.id)
            )
        ).scalars()
    )
    identity_ids = {row.identity_id for row in observations if row.identity_id is not None}
    identities = {
        row.id: row
        for row in (
            (
                await session.execute(sa.select(Identity).where(Identity.id.in_(identity_ids)))
            ).scalars()
            if identity_ids
            else []
        )
    }
    suggestions_by_observation: dict[uuid.UUID, list[FaceNameSuggestion]] = {}
    if observations:
        for suggestion in (
            await session.execute(
                sa.select(FaceNameSuggestion)
                .where(FaceNameSuggestion.observation_id.in_([row.id for row in observations]))
                .order_by(
                    FaceNameSuggestion.confidence.desc(),
                    FaceNameSuggestion.created_at.desc(),
                )
            )
        ).scalars():
            suggestions_by_observation.setdefault(suggestion.observation_id, []).append(suggestion)
    response = []
    for observation in observations:
        observation_out = schemas.IdentityObservationOut.model_validate(observation)
        cluster = (observation.meta or {}).get("face_cluster")
        response.append(
            schemas.PhotoFaceOut(
                observation=observation_out,
                crop_asset_id=observation.asset_id,
                assigned_identity_id=observation.identity_id,
                assigned_display_name=(
                    identities[observation.identity_id].display_name
                    if observation.identity_id in identities
                    else None
                ),
                cluster=cluster if isinstance(cluster, dict) else None,
                suggestions=[
                    schemas.FaceNameSuggestionOut.model_validate(row)
                    for row in suggestions_by_observation.get(observation.id, [])
                ],
            )
        )
    return response


@router.get("/media/{media_id}/face-tracks/export")
async def export_video_face_tracks(
    media_id: uuid.UUID,
    format_: Literal["json", "csv"] = Query(default="json", alias="format"),
    session: AsyncSession = Depends(get_session),
):
    media = await session.get(MediaFile, media_id)
    if media is None or media.kind not in {MediaKind.VIDEO, MediaKind.COMPOUND}:
        raise HTTPException(404, "video media not found")
    observations = list(
        (
            await session.execute(
                sa.select(IdentityObservation)
                .where(
                    IdentityObservation.media_file_id == media.id,
                    IdentityObservation.modality == ObservationModality.VIDEO_FACE_TRACK,
                    IdentityObservation.status == ObservationStatus.ACTIVE,
                )
                .order_by(
                    IdentityObservation.start_ms,
                    IdentityObservation.created_at,
                    IdentityObservation.id,
                )
            )
        ).scalars()
    )
    identity_ids = {row.identity_id for row in observations if row.identity_id is not None}
    identities = {
        row.id: row.display_name
        for row in (
            (
                await session.execute(sa.select(Identity).where(Identity.id.in_(identity_ids)))
            ).scalars()
            if identity_ids
            else []
        )
    }
    tracks = [
        face_track_export.track_record(
            observation,
            identity_display_name=identities.get(observation.identity_id),
        )
        for observation in observations
    ]
    filename = f"{media.id}-face-tracks.{format_}"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if format_ == "csv":
        return Response(
            face_track_export.csv_text(tracks),
            media_type="text/csv; charset=utf-8",
            headers=headers,
        )
    return Response(
        json.dumps(
            face_track_export.document(media.id, tracks),
            ensure_ascii=False,
            indent=2,
        ),
        media_type="application/json",
        headers=headers,
    )


@router.get(
    "/projects/{project_id}/face-clusters",
    response_model=list[schemas.PhotoFaceClusterOut],
)
async def list_photo_face_clusters(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    if await session.get(Project, project_id) is None:
        raise HTTPException(404, "project not found")
    observations = list(
        (
            await session.execute(
                sa.select(IdentityObservation)
                .where(
                    IdentityObservation.project_id == project_id,
                    IdentityObservation.modality == ObservationModality.PHOTO_FACE,
                    IdentityObservation.status == ObservationStatus.ACTIVE,
                    IdentityObservation.identity_id.is_(None),
                )
                .order_by(IdentityObservation.created_at, IdentityObservation.id)
            )
        ).scalars()
    )
    grouped: dict[str, tuple[dict, list[IdentityObservation]]] = {}
    for observation in observations:
        cluster = (observation.meta or {}).get("face_cluster")
        if not isinstance(cluster, dict) or not cluster.get("id"):
            continue
        grouped.setdefault(str(cluster["id"]), (cluster, []))[1].append(observation)
    result = []
    for cluster_id, (cluster, members) in grouped.items():
        representative_id = uuid.UUID(str(cluster["representative_observation_id"]))
        result.append(
            schemas.PhotoFaceClusterOut(
                id=uuid.UUID(cluster_id),
                model_id=str(cluster["model_id"]),
                model_version=(
                    str(cluster["model_version"])
                    if cluster.get("model_version") is not None
                    else None
                ),
                threshold=float(cluster["threshold"]),
                member_count=len(members),
                representative_observation_id=representative_id,
                members=[
                    schemas.PhotoFaceClusterMemberOut(
                        observation_id=row.id,
                        media_file_id=row.media_file_id,
                        crop_asset_id=row.asset_id,
                        quality_score=row.quality_score,
                        distance_to_centroid=float(
                            ((row.meta or {}).get("face_cluster") or {}).get(
                                "distance_to_centroid",
                                2.0,
                            )
                        ),
                        representative=row.id == representative_id,
                    )
                    for row in members
                ],
            )
        )
    return sorted(
        result,
        key=lambda row: (-row.member_count, str(row.id)),
    )


@router.post(
    "/media/{media_id}/redact",
    response_model=schemas.JobOut,
    status_code=201,
)
async def redact_photo(
    media_id: uuid.UUID,
    body: schemas.PhotoRedactionIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    media = await session.get(MediaFile, media_id)
    if media is None or media.kind != MediaKind.IMAGE:
        raise HTTPException(404, "photo not found")
    source = await assets_svc.latest_of_kind(session, media.id, AssetKind.SOURCE)
    if source is None:
        raise HTTPException(409, "photo source is unavailable")
    requested_ids = set(body.observation_ids)
    observations = list(
        (
            await session.execute(
                sa.select(IdentityObservation).where(
                    IdentityObservation.id.in_(requested_ids),
                    IdentityObservation.media_file_id == media.id,
                    IdentityObservation.modality == ObservationModality.PHOTO_FACE,
                    IdentityObservation.status == ObservationStatus.ACTIVE,
                )
            )
        ).scalars()
    )
    if {row.id for row in observations} != requested_ids:
        raise HTTPException(
            422,
            "every selected face must be an active observation from this photo",
        )
    active_redaction = await session.scalar(
        sa.select(
            sa.exists().where(
                Job.media_file_id == media.id,
                Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                Job.type == JobType.REDACT_PHOTO,
            )
        )
    )
    if active_redaction:
        raise HTTPException(409, "a photo redaction is already queued or running")

    job = await queue.enqueue(
        session,
        type=JobType.REDACT_PHOTO,
        lane=Lane.CPU,
        payload={
            "media_file_id": str(media.id),
            "observation_ids": [str(value) for value in body.observation_ids],
            "mode": body.mode,
            "reason": body.reason.strip(),
        },
        project_id=media.project_id,
        media_file_id=media.id,
    )
    await session.commit()
    return job


@router.post(
    "/media/{media_id}/video-redact",
    response_model=schemas.JobOut,
    status_code=201,
)
async def redact_video(
    media_id: uuid.UUID,
    body: schemas.VideoRedactionIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    media = await session.get(MediaFile, media_id)
    if media is None or media.kind not in {
        MediaKind.VIDEO,
        MediaKind.COMPOUND,
    }:
        raise HTTPException(404, "video not found")
    source = await assets_svc.latest_of_kind(
        session,
        media.id,
        AssetKind.VIDEO_PROXY,
    ) or await assets_svc.latest_of_kind(session, media.id, AssetKind.SOURCE)
    if source is None:
        raise HTTPException(409, "video source or proxy is unavailable")
    requested_ids = set(body.observation_ids)
    observations = list(
        (
            await session.execute(
                sa.select(IdentityObservation).where(
                    IdentityObservation.id.in_(requested_ids),
                    IdentityObservation.media_file_id == media.id,
                    IdentityObservation.modality == ObservationModality.VIDEO_FACE_TRACK,
                    IdentityObservation.status == ObservationStatus.ACTIVE,
                )
            )
        ).scalars()
    )
    if {row.id for row in observations} != requested_ids:
        raise HTTPException(
            422,
            "every selected face must be an active track from this video",
        )
    active_redaction = await session.scalar(
        sa.select(
            sa.exists().where(
                Job.media_file_id == media.id,
                Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                Job.type == JobType.REDACT_VIDEO,
            )
        )
    )
    if active_redaction:
        raise HTTPException(409, "a video redaction is already queued or running")
    job = await queue.enqueue(
        session,
        type=JobType.REDACT_VIDEO,
        lane=Lane.CPU,
        payload={
            "media_file_id": str(media.id),
            "observation_ids": [str(value) for value in body.observation_ids],
            "mode": body.mode,
            "reason": body.reason.strip(),
        },
        project_id=media.project_id,
        media_file_id=media.id,
    )
    await session.commit()
    return job


@router.post(
    "/face-name-suggestions/{suggestion_id}/rollback",
    response_model=schemas.FaceNameSuggestionOut,
)
async def rollback_face_name_suggestion(
    suggestion_id: uuid.UUID,
    body: schemas.FaceSuggestionRollbackIn,
    actor: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    suggestion = await session.get(FaceNameSuggestion, suggestion_id)
    if suggestion is None:
        raise HTTPException(404, "face name suggestion not found")
    try:
        suggestion = await face_naming.rollback_suggestion(
            session,
            suggestion,
            actor=actor.email,
            reason=body.reason.strip(),
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    await session.commit()
    return suggestion


def _hash_distance(left: str, right: str) -> int:
    return (int(left, 16) ^ int(right, 16)).bit_count()


@router.get("/media/{media_id}/photo-similar", response_model=list[schemas.PhotoSimilarOut])
async def photo_similar(
    media_id: uuid.UUID,
    maximum_distance: int = Query(default=8, ge=0, le=64),
    burst_window_ms: int = Query(default=2000, ge=100, le=60000),
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
):
    media = await session.get(MediaFile, media_id)
    if media is None or media.kind != MediaKind.IMAGE:
        raise HTTPException(404, "photo not found")
    subject_hash = ((media.source_metadata or {}).get("image") or {}).get("perceptual_hash")
    if not isinstance(subject_hash, str):
        return []
    candidates = list(
        (
            await session.execute(
                sa.select(MediaFile).where(
                    MediaFile.project_id == media.project_id,
                    MediaFile.kind == MediaKind.IMAGE,
                    MediaFile.id != media.id,
                )
            )
        ).scalars()
    )
    matches = []
    for candidate in candidates:
        candidate_hash = ((candidate.source_metadata or {}).get("image") or {}).get(
            "perceptual_hash"
        )
        distance = (
            _hash_distance(subject_hash, candidate_hash)
            if isinstance(candidate_hash, str)
            else None
        )
        captured_delta_ms = (
            round(abs((candidate.captured_at - media.captured_at).total_seconds()) * 1000)
            if candidate.captured_at is not None and media.captured_at is not None
            else None
        )
        relationship = None
        if captured_delta_ms is not None and captured_delta_ms <= burst_window_ms:
            relationship = "burst_neighbor"
        elif distance is not None and distance <= maximum_distance:
            relationship = "near_duplicate"
        if relationship is not None:
            matches.append((relationship, distance, captured_delta_ms, candidate))
    priority = {"burst_neighbor": 0, "near_duplicate": 1}
    matches.sort(
        key=lambda item: (
            priority[item[0]],
            item[2] if item[2] is not None else 2**63,
            item[1] if item[1] is not None else 65,
            item[3].created_at,
            item[3].id,
        )
    )
    return [
        schemas.PhotoSimilarOut(
            media=schemas.MediaOut.model_validate(candidate),
            relationship=relationship,
            hash_distance=distance,
            captured_delta_ms=captured_delta_ms,
        )
        for relationship, distance, captured_delta_ms, candidate in matches[:limit]
    ]
