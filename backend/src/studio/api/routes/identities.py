"""Canonical cross-modal identity, observation, assertion, and reference API."""

import asyncio
import hashlib
import hmac
import json
import uuid
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    get_app_settings,
    get_session,
    get_storage,
    require_user,
)
from studio.core.config import Settings
from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    CrossModalIdentityAssociation,
    FaceNameSuggestion,
    FaceNameSuggestionStatus,
    Identity,
    IdentityAlias,
    IdentityExternalId,
    IdentityMatchAssertion,
    IdentityObservation,
    IdentityObservationEmbedding,
    IdentityOperation,
    IdentityPin,
    IdentityReference,
    IdentityReferenceStatus,
    IdentityScope,
    IdentityStatus,
    JobType,
    Lane,
    MatchDecision,
    MatchSource,
    MediaFile,
    MediaKind,
    ObservationModality,
    ObservationStatus,
    Project,
    Segment,
    SegmentRevision,
    Speaker,
    VideoIdentityCorrection,
    VoiceProfile,
)
from studio.jobs import queue
from studio.services import assets as assets_svc
from studio.services import (
    content_credentials,
    cross_modal,
    identity_reports,
    overlap_diarization,
    similarity_search,
)
from studio.services import identities as identities_svc
from studio.storage import Storage

router = APIRouter(tags=["identities"], dependencies=[Depends(require_user)])


async def _emit_identity(
    session: AsyncSession,
    action: str,
    identity_id: uuid.UUID | None,
    **data,
) -> None:
    await events.emit(
        session,
        "identity",
        action=action,
        identity_id=str(identity_id) if identity_id else None,
        **data,
    )


async def _identity_out(session: AsyncSession, identity: Identity) -> schemas.IdentityOut:
    aliases = (
        (
            await session.execute(
                sa.select(IdentityAlias)
                .where(IdentityAlias.identity_id == identity.id)
                .order_by(
                    IdentityAlias.is_primary.desc(), IdentityAlias.created_at, IdentityAlias.id
                )
            )
        )
        .scalars()
        .all()
    )
    external_ids = (
        (
            await session.execute(
                sa.select(IdentityExternalId)
                .where(IdentityExternalId.identity_id == identity.id)
                .order_by(
                    IdentityExternalId.system,
                    IdentityExternalId.namespace,
                    IdentityExternalId.value,
                    IdentityExternalId.id,
                )
            )
        )
        .scalars()
        .all()
    )
    observation_count = (
        await session.execute(
            sa.select(sa.func.count(IdentityObservation.id)).where(
                IdentityObservation.identity_id == identity.id
            )
        )
    ).scalar_one()
    reference_count = (
        await session.execute(
            sa.select(sa.func.count(IdentityReference.id)).where(
                IdentityReference.identity_id == identity.id
            )
        )
    ).scalar_one()
    return schemas.IdentityOut(
        id=identity.id,
        display_name=identity.display_name,
        description=identity.description,
        status=identity.status.value,
        scope=identity.scope.value,
        tags=identity.tags,
        meta=identity.meta,
        merged_into_id=identity.merged_into_id,
        created_at=identity.created_at,
        updated_at=identity.updated_at,
        aliases=[schemas.IdentityAliasOut.model_validate(alias) for alias in aliases],
        external_ids=[
            schemas.IdentityExternalIdOut.model_validate(external_id)
            for external_id in external_ids
        ],
        observation_count=int(observation_count),
        reference_count=int(reference_count),
        quality=schemas.IdentityQualityOut.model_validate(
            await identities_svc.identity_quality(session, identity.id)
        ),
    )


async def _identity_or_404(session: AsyncSession, identity_id: uuid.UUID) -> Identity:
    identity = await session.get(Identity, identity_id)
    if identity is None:
        raise HTTPException(404, "identity not found")
    return identity


async def _identity_activity(
    session: AsyncSession,
    identity_id: uuid.UUID,
    *,
    limit: int = 200,
) -> list[schemas.IdentityActivityOut]:
    observation_ids = list(
        (
            await session.execute(
                sa.select(IdentityObservation.id).where(
                    IdentityObservation.identity_id == identity_id
                )
            )
        ).scalars()
    )
    reference_ids = list(
        (
            await session.execute(
                sa.select(IdentityReference.id).where(IdentityReference.identity_id == identity_id)
            )
        ).scalars()
    )
    operation_ids = list(
        (
            await session.execute(
                sa.select(IdentityOperation.id).where(
                    sa.or_(
                        IdentityOperation.source_identity_id == identity_id,
                        IdentityOperation.target_identity_id == identity_id,
                    )
                )
            )
        ).scalars()
    )
    external_ids = list(
        (
            await session.execute(
                sa.select(IdentityExternalId.id).where(
                    IdentityExternalId.identity_id == identity_id
                )
            )
        ).scalars()
    )
    suggestion_rows = (
        await session.execute(
            sa.select(FaceNameSuggestion.id).where(
                sa.or_(
                    FaceNameSuggestion.observation_id.in_(observation_ids),
                    FaceNameSuggestion.candidate_identity_id == identity_id,
                )
            )
        )
    ).all()
    voice_ids = list(
        (
            await session.execute(
                sa.select(VoiceProfile.id).where(VoiceProfile.identity_id == identity_id)
            )
        ).scalars()
    )
    entity_ids = {
        "identity": [identity_id],
        "identity_observation": observation_ids,
        "identity_reference": reference_ids,
        "identity_operation": operation_ids,
        "identity_external_id": external_ids,
        "face_name_suggestion": [row[0] for row in suggestion_rows],
        "voice_profile": voice_ids,
    }
    conditions = [
        sa.and_(
            AuditEvent.entity_type == entity_type,
            AuditEvent.entity_id.in_([str(value) for value in ids]),
        )
        for entity_type, ids in entity_ids.items()
        if ids
    ]
    if not conditions:
        return []
    audit_events = list(
        (
            await session.execute(
                sa.select(AuditEvent)
                .where(sa.or_(*conditions))
                .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
                .limit(limit)
            )
        ).scalars()
    )
    return [
        schemas.IdentityActivityOut(
            id=event.id,
            action=event.action,
            actor=event.actor,
            entity_type=event.entity_type,
            entity_id=event.entity_id,
            details=event.details,
            occurred_at=event.created_at,
        )
        for event in audit_events
    ]


@router.get("/identities", response_model=schemas.IdentityPage)
async def list_identities(
    cursor: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    status: IdentityStatus | None = None,
    scope: IdentityScope | None = None,
    session: AsyncSession = Depends(get_session),
):
    stmt = sa.select(Identity)
    if status is not None:
        stmt = stmt.where(Identity.status == status)
    if scope is not None:
        stmt = stmt.where(Identity.scope == scope)
    if cursor is not None:
        cursor_row = await session.get(Identity, cursor)
        if cursor_row is None:
            raise HTTPException(400, "identity cursor is invalid")
        stmt = stmt.where(
            sa.or_(
                Identity.created_at < cursor_row.created_at,
                sa.and_(
                    Identity.created_at == cursor_row.created_at,
                    Identity.id < cursor_row.id,
                ),
            )
        )
    rows = (
        (
            await session.execute(
                stmt.order_by(Identity.created_at.desc(), Identity.id.desc()).limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    return schemas.IdentityPage(
        items=[await _identity_out(session, identity) for identity in rows],
        next_cursor=rows[-1].id if has_more and rows else None,
    )


@router.post("/identities", response_model=schemas.IdentityOut, status_code=201)
async def create_identity(
    body: schemas.IdentityCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    display_name = body.display_name.strip()
    identity = Identity(
        display_name=display_name,
        description=body.description,
        scope=IdentityScope(body.scope),
        tags=list(dict.fromkeys(tag.strip() for tag in body.tags if tag.strip())),
        meta=body.meta,
    )
    session.add(identity)
    await session.flush()
    names = [display_name, *body.aliases]
    normalized_seen: set[str] = set()
    for index, value in enumerate(names):
        value = value.strip()
        normalized = identities_svc.normalize_identity_name(value)
        if not value or normalized in normalized_seen:
            continue
        normalized_seen.add(normalized)
        session.add(
            IdentityAlias(
                identity_id=identity.id,
                value=value,
                normalized_value=normalized,
                kind="alias",
                source="manual",
                is_primary=index == 0,
            )
        )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_created",
            entity_type="identity",
            entity_id=str(identity.id),
            details={"display_name": display_name, "scope": body.scope},
        )
    )
    await _emit_identity(session, "created", identity.id)
    await session.commit()
    return await _identity_out(session, identity)


@router.get("/identities/{identity_id}", response_model=schemas.IdentityOut)
async def get_identity(
    identity_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    return await _identity_out(session, await _identity_or_404(session, identity_id))


@router.get("/identity-pins", response_model=list[schemas.IdentityPinOut])
async def list_identity_pins(
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    return list(
        (
            await session.execute(
                sa.select(IdentityPin)
                .where(IdentityPin.principal == actor.email)
                .order_by(IdentityPin.created_at, IdentityPin.id)
            )
        ).scalars()
    )


@router.put(
    "/identities/{identity_id}/pin",
    response_model=schemas.IdentityPinOut,
)
async def pin_identity(
    identity_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    identity = await session.get(Identity, identity_id, with_for_update=True)
    if identity is None:
        raise HTTPException(404, "identity not found")
    if identity.status == IdentityStatus.MERGED:
        raise HTTPException(409, "merged identities cannot be pinned")
    pin = await session.scalar(
        sa.select(IdentityPin).where(
            IdentityPin.identity_id == identity.id,
            IdentityPin.principal == actor.email,
        )
    )
    if pin is None:
        pin = IdentityPin(identity_id=identity.id, principal=actor.email)
        session.add(pin)
        await session.flush()
        session.add(
            AuditEvent(
                actor=actor.email,
                action="identity_pinned",
                entity_type="identity",
                entity_id=str(identity.id),
                details={"pin_id": str(pin.id), "principal": actor.email},
            )
        )
        await _emit_identity(
            session,
            "pinned",
            identity.id,
            principal=actor.email,
        )
        await session.commit()
        await session.refresh(pin)
    return pin


@router.delete("/identities/{identity_id}/pin", status_code=204)
async def unpin_identity(
    identity_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    pin = await session.scalar(
        sa.select(IdentityPin)
        .where(
            IdentityPin.identity_id == identity_id,
            IdentityPin.principal == actor.email,
        )
        .with_for_update()
    )
    if pin is not None:
        pin_id = pin.id
        await session.delete(pin)
        session.add(
            AuditEvent(
                actor=actor.email,
                action="identity_unpinned",
                entity_type="identity",
                entity_id=str(identity_id),
                details={"pin_id": str(pin_id), "principal": actor.email},
            )
        )
        await _emit_identity(
            session,
            "unpinned",
            identity_id,
            principal=actor.email,
        )
        await session.commit()
    return Response(status_code=204)


@router.get(
    "/identities/{identity_id}/activity",
    response_model=list[schemas.IdentityActivityOut],
)
async def get_identity_activity(
    identity_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
):
    await _identity_or_404(session, identity_id)
    return await _identity_activity(session, identity_id, limit=limit)


@router.get(
    "/identities/{identity_id}/report",
    response_model=schemas.IdentityReportOut,
)
async def export_identity_report(
    identity_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    identity = await _identity_or_404(session, identity_id)
    observations = list(
        (
            await session.execute(
                sa.select(IdentityObservation)
                .where(IdentityObservation.identity_id == identity_id)
                .order_by(IdentityObservation.created_at, IdentityObservation.id)
            )
        ).scalars()
    )
    references = list(
        (
            await session.execute(
                sa.select(IdentityReference)
                .where(IdentityReference.identity_id == identity_id)
                .order_by(IdentityReference.created_at, IdentityReference.id)
            )
        ).scalars()
    )
    voices = list(
        (
            await session.execute(
                sa.select(VoiceProfile)
                .where(VoiceProfile.identity_id == identity_id)
                .order_by(VoiceProfile.created_at, VoiceProfile.id)
            )
        ).scalars()
    )
    activity = await _identity_activity(session, identity_id, limit=500)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_report_exported",
            entity_type="identity",
            entity_id=str(identity_id),
            details={
                "observation_count": len(observations),
                "reference_count": len(references),
                "voice_count": len(voices),
                "format": "json",
            },
        )
    )
    await session.commit()
    return schemas.IdentityReportOut(
        schema_version="identity-media-studio.identity-report.v1",
        generated_at=datetime.now(UTC),
        generated_by=actor.email,
        identity=await _identity_out(session, identity),
        observations=[schemas.IdentityObservationOut.model_validate(row) for row in observations],
        references=[
            schemas.IdentityReferenceOut.model_validate(row).model_dump(mode="json")
            for row in references
        ],
        voices=[
            schemas.VoiceProfileOut.model_validate(row).model_dump(mode="json") for row in voices
        ],
        activity=activity,
    )


def _appearance_timecode(start_ms: int | None, end_ms: int | None) -> str | None:
    if start_ms is None:
        return None
    start = f"{start_ms / 1000:.3f}s"
    return f"{start}–{end_ms / 1000:.3f}s" if end_ms is not None else start


@router.post(
    "/identities/{identity_id}/appearance-reel",
    response_model=schemas.JobOut,
    status_code=202,
)
async def create_identity_appearance_reel(
    identity_id: uuid.UUID,
    body: schemas.IdentityAppearanceReelCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    identity = await _identity_or_404(session, identity_id)
    project = await session.get(Project, body.project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    observation_ids = list(
        (
            await session.execute(
                sa.select(IdentityObservation.id)
                .where(
                    IdentityObservation.identity_id == identity.id,
                    IdentityObservation.project_id == project.id,
                    IdentityObservation.status == ObservationStatus.ACTIVE,
                    IdentityObservation.modality
                    == ObservationModality.VIDEO_FACE_TRACK,
                    IdentityObservation.media_file_id.is_not(None),
                    IdentityObservation.start_ms.is_not(None),
                    IdentityObservation.end_ms.is_not(None),
                )
                .order_by(
                    IdentityObservation.created_at,
                    IdentityObservation.id,
                )
            )
        ).scalars()
    )
    if not observation_ids:
        raise HTTPException(
            422,
            "this identity has no active bounded video appearances in the selected project",
        )
    job = await queue.enqueue(
        session,
        type=JobType.RENDER_APPEARANCE_REEL,
        lane=Lane.CPU,
        project_id=project.id,
        payload={
            "identity_id": str(identity.id),
            "project_id": str(project.id),
            "observation_ids": [str(value) for value in observation_ids],
            "context_ms": body.context_ms,
            "maximum_clips": body.maximum_clips,
            "maximum_clip_ms": body.maximum_clip_ms,
            "maximum_total_ms": body.maximum_total_ms,
            "reason": body.reason,
            "requested_by": actor.email,
        },
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_appearance_reel_requested",
            entity_type="job",
            entity_id=str(job.id),
            details={
                "identity_id": str(identity.id),
                "project_id": str(project.id),
                "observation_count": len(observation_ids),
            },
        )
    )
    await _emit_identity(
        session,
        "appearance_reel_requested",
        identity.id,
        project_id=str(project.id),
        job_id=str(job.id),
        observation_count=len(observation_ids),
    )
    await session.commit()
    return job


@router.get(
    "/identities/{identity_id}/appearance-reels",
    response_model=list[schemas.AssetOut],
)
async def list_identity_appearance_reels(
    identity_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    session: AsyncSession = Depends(get_session),
):
    await _identity_or_404(session, identity_id)
    statement = sa.select(Asset).where(
        Asset.kind == AssetKind.APPEARANCE_REEL,
        Asset.meta["identity_id"].as_string() == str(identity_id),
    )
    if project_id is not None:
        statement = statement.where(Asset.project_id == project_id)
    return list(
        (
            await session.execute(
                statement.order_by(Asset.created_at.desc(), Asset.id.desc()).limit(100)
            )
        ).scalars()
    )


@router.post(
    "/identities/{identity_id}/appearance-report",
    response_model=schemas.AssetOut,
    status_code=201,
)
async def create_identity_appearance_report(
    identity_id: uuid.UUID,
    body: schemas.IdentityAppearanceReportCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
):
    identity = await _identity_or_404(session, identity_id)
    project = await session.get(Project, body.project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    rows = (
        await session.execute(
            sa.select(IdentityObservation, MediaFile)
            .outerjoin(MediaFile, MediaFile.id == IdentityObservation.media_file_id)
            .where(
                IdentityObservation.identity_id == identity.id,
                IdentityObservation.project_id == project.id,
                IdentityObservation.status == ObservationStatus.ACTIVE,
            )
            .order_by(
                IdentityObservation.created_at,
                IdentityObservation.id,
            )
        )
    ).all()
    if not rows:
        raise HTTPException(
            422,
            "this identity has no active appearances in the selected project",
        )

    modalities = sorted(
        {observation.modality for observation, _media in rows},
        key=lambda value: value.value,
    )
    asset_ids = {
        observation.asset_id
        for observation, _media in rows
        if observation.asset_id is not None
    }
    evidence_assets = {
        asset.id: asset
        for asset in (
            (
                await session.execute(
                    sa.select(Asset).where(Asset.id.in_(asset_ids))
                )
            ).scalars()
            if asset_ids
            else []
        )
    }
    appearances: list[dict] = []
    crop_paths: dict[str, Path] = {}
    for observation, media in rows:
        evidence = (
            evidence_assets.get(observation.asset_id)
            if observation.asset_id is not None
            else None
        )
        appearances.append(
            {
                "observation_id": str(observation.id),
                "modality": observation.modality.value,
                "project_id": str(project.id),
                "media_file_id": str(observation.media_file_id)
                if observation.media_file_id
                else None,
                "media_name": media.display_name if media is not None else None,
                "media_kind": media.kind.value if media is not None else None,
                "start_ms": observation.start_ms,
                "end_ms": observation.end_ms,
                "timecode": _appearance_timecode(
                    observation.start_ms,
                    observation.end_ms,
                ),
                "region": observation.region,
                "quality_score": observation.quality_score,
                "engine_id": observation.engine_id,
                "engine_version": observation.engine_version,
                "evidence_asset_id": str(evidence.id) if evidence else None,
                "evidence_sha256": evidence.sha256 if evidence else None,
                "created_at": observation.created_at.isoformat(),
            }
        )
        if evidence is not None:
            crop_paths[str(observation.id)] = storage.path_for(evidence.uri)

    report_id = uuid.uuid4()
    work_dir = storage.tmp / f"identity-report-{report_id.hex}"
    work_dir.mkdir(parents=True, exist_ok=False)
    try:
        contact_sheet = work_dir / "contact-sheet.jpg"
        contact_transform = await asyncio.to_thread(
            identity_reports.render_contact_sheet,
            appearances,
            crop_paths,
            contact_sheet,
            identity_name=identity.display_name,
            project_name=project.name,
            maximum_items=body.maximum_contact_sheet_items,
        )
        contact_manifest = {
            "schema": "identity-media-studio.identity-contact-sheet.v1",
            "identity_id": str(identity.id),
            "project_id": str(project.id),
            "appearance_observation_ids": [
                appearance["observation_id"] for appearance in appearances
            ],
            "transform": contact_transform,
        }
        credential = await content_credentials.embed_and_verify(
            contact_sheet,
            internal_manifest=contact_manifest,
            settings=settings,
            work_dir=work_dir / "c2pa",
        )
        contact_sheet = credential.path
        if credential.metadata is not None:
            contact_manifest["content_credentials"] = credential.metadata

        manifest = {
            "schema": "identity-media-studio.identity-appearance-report.v1",
            "report_id": str(report_id),
            "generated_at": datetime.now(UTC).isoformat(),
            "generated_by": actor.email,
            "identity": {
                "id": str(identity.id),
                "display_name": identity.display_name,
            },
            "project": {"id": str(project.id), "name": project.name},
            "appearance_count": len(appearances),
            "modality_counts": {
                modality.value: sum(
                    1
                    for appearance in appearances
                    if appearance["modality"] == modality.value
                )
                for modality in modalities
            },
            "contact_sheet": contact_manifest,
        }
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
                settings.secret_key.get_secret_value().encode(),
                digest.encode("ascii"),
                hashlib.sha256,
            ).hexdigest(),
        }
        bundle = work_dir / "identity-appearance-report.zip"
        package = await asyncio.to_thread(
            identity_reports.package_appearance_report,
            bundle,
            contact_sheet=contact_sheet,
            appearances=appearances,
            identity={
                "id": str(identity.id),
                "display_name": identity.display_name,
                "scope": identity.scope.value,
                "tags": identity.tags,
            },
            project={"id": str(project.id), "name": project.name},
            manifest=manifest,
        )
        asset = await assets_svc.add_asset(
            session,
            storage,
            project_id=project.id,
            media_file_id=None,
            kind=AssetKind.EXPORT_BUNDLE,
            src=bundle,
            ext="zip",
            parents=list(evidence_assets.values()),
            meta={
                "content_type": "application/zip",
                "report_type": "identity_appearance",
                "identity_id": str(identity.id),
                "project_id": str(project.id),
                "manifest": manifest,
                "package": package,
            },
        )
    finally:
        for candidate in sorted(work_dir.rglob("*"), reverse=True):
            if candidate.is_file():
                candidate.unlink(missing_ok=True)
            elif candidate.is_dir():
                candidate.rmdir()
        work_dir.rmdir()

    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_appearance_report_exported",
            entity_type="asset",
            entity_id=str(asset.id),
            details={
                "identity_id": str(identity.id),
                "project_id": str(project.id),
                "appearance_count": len(appearances),
                "payload_sha256": digest,
            },
        )
    )
    await _emit_identity(
        session,
        "appearance_report_exported",
        identity.id,
        project_id=str(project.id),
        asset_id=str(asset.id),
        appearance_count=len(appearances),
    )
    await session.commit()
    await session.refresh(asset)
    return asset


@router.patch("/identities/{identity_id}", response_model=schemas.IdentityOut)
async def patch_identity(
    identity_id: uuid.UUID,
    body: schemas.IdentityPatch,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    identity = await _identity_or_404(session, identity_id)
    if identity.status == IdentityStatus.MERGED:
        raise HTTPException(409, "a merged identity cannot be edited")
    changes = body.model_dump(exclude_unset=True)
    if body.display_name is not None:
        identity.display_name = body.display_name.strip()
    if body.description is not None:
        identity.description = body.description
    if body.status is not None:
        identity.status = IdentityStatus(body.status)
    if body.scope is not None:
        identity.scope = IdentityScope(body.scope)
    if body.tags is not None:
        identity.tags = list(dict.fromkeys(tag.strip() for tag in body.tags if tag.strip()))
    if body.meta is not None:
        identity.meta = body.meta
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_updated",
            entity_type="identity",
            entity_id=str(identity.id),
            details={"fields": sorted(changes)},
        )
    )
    await _emit_identity(session, "updated", identity.id, fields=sorted(changes))
    await session.commit()
    return await _identity_out(session, identity)


@router.post(
    "/identities/{identity_id}/aliases",
    response_model=schemas.IdentityAliasOut,
    status_code=201,
)
async def add_alias(
    identity_id: uuid.UUID,
    body: schemas.IdentityAliasCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    identity = await _identity_or_404(session, identity_id)
    value = body.value.strip()
    if not value:
        raise HTTPException(400, "alias name is required")
    alias = IdentityAlias(
        identity_id=identity.id,
        value=value,
        normalized_value=identities_svc.normalize_identity_name(value),
        kind=body.kind,
        source=body.source or "manual",
    )
    session.add(alias)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_alias_added",
            entity_type="identity",
            entity_id=str(identity.id),
            details={"value": value, "kind": body.kind, "source": body.source},
        )
    )
    try:
        await session.flush()
        await _emit_identity(session, "alias_added", identity.id, alias_id=str(alias.id))
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(409, "this alias already exists on the identity") from None
    return alias


async def _external_id_or_404(
    session: AsyncSession,
    identity_id: uuid.UUID,
    external_id: uuid.UUID,
) -> IdentityExternalId:
    row = await session.get(IdentityExternalId, external_id)
    if row is None or row.identity_id != identity_id:
        raise HTTPException(404, "external identity ID not found")
    return row


@router.get(
    "/identities/{identity_id}/external-ids",
    response_model=list[schemas.IdentityExternalIdOut],
)
async def list_external_identity_ids(
    identity_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    await _identity_or_404(session, identity_id)
    return list(
        (
            await session.execute(
                sa.select(IdentityExternalId)
                .where(IdentityExternalId.identity_id == identity_id)
                .order_by(
                    IdentityExternalId.system,
                    IdentityExternalId.namespace,
                    IdentityExternalId.value,
                    IdentityExternalId.id,
                )
            )
        ).scalars()
    )


@router.post(
    "/identities/{identity_id}/external-ids",
    response_model=schemas.IdentityExternalIdOut,
    status_code=201,
)
async def add_external_identity_id(
    identity_id: uuid.UUID,
    body: schemas.IdentityExternalIdCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    identity = await _identity_or_404(session, identity_id)
    if identity.status == IdentityStatus.MERGED:
        raise HTTPException(409, "external IDs cannot be added to a merged identity")
    value = body.value.strip()
    row = IdentityExternalId(
        id=uuid.uuid4(),
        identity_id=identity.id,
        system=body.system.strip().casefold(),
        namespace=body.namespace.strip().casefold(),
        value=value,
        normalized_value=value,
        url=body.url,
        metadata_json=body.metadata_json,
        verified_at=datetime.now(UTC) if body.verified else None,
        verified_by=actor.email if body.verified else None,
        created_by=actor.email,
    )
    try:
        session.add(row)
        session.add(
            AuditEvent(
                actor=actor.email,
                action="identity_external_id_added",
                entity_type="identity_external_id",
                entity_id=str(row.id),
                details={
                    "identity_id": str(identity.id),
                    "system": row.system,
                    "namespace": row.namespace,
                    "verified": body.verified,
                },
            )
        )
        await _emit_identity(
            session,
            "external_id_added",
            identity.id,
            external_id=str(row.id),
            system=row.system,
            namespace=row.namespace,
        )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            409,
            "this external identifier is already bound to an identity",
        ) from None
    await session.refresh(row)
    return row


@router.patch(
    "/identities/{identity_id}/external-ids/{external_id}",
    response_model=schemas.IdentityExternalIdOut,
)
async def patch_external_identity_id(
    identity_id: uuid.UUID,
    external_id: uuid.UUID,
    body: schemas.IdentityExternalIdPatch,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    row = await _external_id_or_404(session, identity_id, external_id)
    changes = body.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(row, key, value)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_external_id_updated",
            entity_type="identity_external_id",
            entity_id=str(row.id),
            details={"identity_id": str(identity_id), "fields": sorted(changes)},
        )
    )
    await _emit_identity(
        session,
        "external_id_updated",
        identity_id,
        external_id=str(row.id),
        fields=sorted(changes),
    )
    await session.commit()
    await session.refresh(row)
    return row


@router.post(
    "/identities/{identity_id}/external-ids/{external_id}/verify",
    response_model=schemas.IdentityExternalIdOut,
)
async def verify_external_identity_id(
    identity_id: uuid.UUID,
    external_id: uuid.UUID,
    body: schemas.IdentityExternalIdVerifyIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    row = await _external_id_or_404(session, identity_id, external_id)
    row.verified_at = datetime.now(UTC) if body.verified else None
    row.verified_by = actor.email if body.verified else None
    action = "verified" if body.verified else "verification_removed"
    session.add(
        AuditEvent(
            actor=actor.email,
            action=f"identity_external_id_{action}",
            entity_type="identity_external_id",
            entity_id=str(row.id),
            details={
                "identity_id": str(identity_id),
                "reason": body.reason.strip(),
            },
        )
    )
    await _emit_identity(
        session,
        f"external_id_{action}",
        identity_id,
        external_id=str(row.id),
    )
    await session.commit()
    await session.refresh(row)
    return row


@router.post(
    "/identities/{identity_id}/external-ids/{external_id}/remove",
    status_code=204,
)
async def remove_external_identity_id(
    identity_id: uuid.UUID,
    external_id: uuid.UUID,
    body: schemas.IdentityExternalIdRemoveIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    row = await _external_id_or_404(session, identity_id, external_id)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_external_id_removed",
            entity_type="identity_external_id",
            entity_id=str(row.id),
            details={
                "identity_id": str(identity_id),
                "system": row.system,
                "namespace": row.namespace,
                "reason": body.reason.strip(),
            },
        )
    )
    await _emit_identity(
        session,
        "external_id_removed",
        identity_id,
        external_id=str(row.id),
        system=row.system,
        namespace=row.namespace,
    )
    await session.delete(row)
    await session.commit()


@router.get(
    "/identity-external-ids/resolve",
    response_model=schemas.IdentityOut,
)
async def resolve_external_identity_id(
    system: str = Query(min_length=1, max_length=80),
    namespace: str = Query(default="default", min_length=1, max_length=120),
    value: str = Query(min_length=1, max_length=300),
    session: AsyncSession = Depends(get_session),
):
    row = await session.scalar(
        sa.select(IdentityExternalId).where(
            IdentityExternalId.system == system.strip().casefold(),
            IdentityExternalId.namespace == namespace.strip().casefold(),
            IdentityExternalId.normalized_value == value.strip(),
        )
    )
    if row is None:
        raise HTTPException(404, "external identity ID not found")
    return await _identity_out(session, await _identity_or_404(session, row.identity_id))


@router.get(
    "/identity-observations",
    response_model=schemas.IdentityObservationPage,
)
async def list_observations(
    identity_id: uuid.UUID | None = None,
    unassigned: bool = False,
    modality: ObservationModality | None = None,
    cursor: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
):
    stmt = sa.select(IdentityObservation)
    if identity_id is not None:
        stmt = stmt.where(IdentityObservation.identity_id == identity_id)
    elif unassigned:
        stmt = stmt.where(IdentityObservation.identity_id.is_(None))
    if modality is not None:
        stmt = stmt.where(IdentityObservation.modality == modality)
    if cursor is not None:
        cursor_row = await session.get(IdentityObservation, cursor)
        if cursor_row is None:
            raise HTTPException(400, "observation cursor is invalid")
        stmt = stmt.where(
            sa.or_(
                IdentityObservation.created_at < cursor_row.created_at,
                sa.and_(
                    IdentityObservation.created_at == cursor_row.created_at,
                    IdentityObservation.id < cursor_row.id,
                ),
            )
        )
    rows = (
        (
            await session.execute(
                stmt.order_by(
                    IdentityObservation.created_at.desc(), IdentityObservation.id.desc()
                ).limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    return schemas.IdentityObservationPage(
        items=[schemas.IdentityObservationOut.model_validate(row) for row in rows],
        next_cursor=rows[-1].id if has_more and rows else None,
    )


@router.post(
    "/identity-observations",
    response_model=schemas.IdentityObservationOut,
    status_code=201,
)
async def create_observation(
    body: schemas.IdentityObservationCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    if body.end_ms is not None and (body.start_ms is None or body.end_ms <= body.start_ms):
        raise HTTPException(400, "end_ms requires start_ms and must be greater")
    if body.identity_id is not None:
        await _identity_or_404(session, body.identity_id)
    if body.project_id is not None and await session.get(Project, body.project_id) is None:
        raise HTTPException(404, "project not found")
    if body.media_file_id is not None and await session.get(MediaFile, body.media_file_id) is None:
        raise HTTPException(404, "media not found")
    if body.asset_id is not None and await session.get(Asset, body.asset_id) is None:
        raise HTTPException(404, "asset not found")
    observation = IdentityObservation(
        identity_id=body.identity_id,
        project_id=body.project_id,
        media_file_id=body.media_file_id,
        asset_id=body.asset_id,
        modality=ObservationModality(body.modality),
        source_entity_type=body.source_entity_type,
        source_entity_id=body.source_entity_id,
        start_ms=body.start_ms,
        end_ms=body.end_ms,
        region=body.region,
        quality_score=body.quality_score,
        engine_id=body.engine_id,
        engine_version=body.engine_version,
        meta=body.meta,
    )
    session.add(observation)
    await session.flush()
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_observation_created",
            entity_type="identity_observation",
            entity_id=str(observation.id),
            details={
                "modality": body.modality,
                "identity_id": str(body.identity_id) if body.identity_id else None,
            },
        )
    )
    await _emit_identity(
        session,
        "observation_created",
        observation.identity_id,
        observation_id=str(observation.id),
        modality=observation.modality.value,
    )
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(409, "this source observation already exists") from None
    return observation


def _track_fragment_meta(
    observation: IdentityObservation,
    *,
    correction_id: uuid.UUID,
    role: str,
    start_ms: int,
    end_ms: int,
) -> dict:
    meta = deepcopy(observation.meta or {})
    samples = meta.get("sampled_observations")
    if isinstance(samples, list):
        meta["sampled_observations"] = [
            sample
            for sample in samples
            if isinstance(sample, dict)
            and int(sample.get("end_ms", sample.get("start_ms", -1))) > start_ms
            and int(sample.get("start_ms", -1)) < end_ms
        ]
    meta["range_correction"] = {
        "correction_id": str(correction_id),
        "source_observation_id": str(observation.id),
        "fragment_role": role,
        "start_ms": start_ms,
        "end_ms": end_ms,
    }
    meta["name_visibility"] = (
        "canonical_assignment"
        if role == "corrected" and observation.identity_id is not None
        else meta.get("name_visibility", "unassigned")
    )
    return meta


@router.post(
    "/identity-observations/{observation_id}/correct-range",
    response_model=schemas.VideoIdentityCorrectionResult,
    status_code=201,
)
async def correct_video_identity_range(
    observation_id: uuid.UUID,
    body: schemas.VideoIdentityCorrectionCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    observation = await session.scalar(
        sa.select(IdentityObservation)
        .where(IdentityObservation.id == observation_id)
        .with_for_update()
    )
    if observation is None:
        raise HTTPException(404, "identity observation not found")
    if (
        observation.modality != ObservationModality.VIDEO_FACE_TRACK
        or observation.start_ms is None
        or observation.end_ms is None
        or observation.project_id is None
        or observation.media_file_id is None
    ):
        raise HTTPException(
            422,
            "range correction requires a project-bound, bounded video face track",
        )
    if observation.status != ObservationStatus.ACTIVE:
        raise HTTPException(409, "only an active face track can be corrected")
    if body.start_ms < observation.start_ms or body.end_ms > observation.end_ms:
        raise HTTPException(422, "correction range must remain inside the face track")
    if body.corrected_identity_id == observation.identity_id:
        raise HTTPException(422, "corrected identity must change the selected range")
    if body.corrected_identity_id is not None:
        await _identity_or_404(session, body.corrected_identity_id)

    correction_id = uuid.uuid4()
    source_embeddings = list(
        (
            await session.execute(
                sa.select(IdentityObservationEmbedding).where(
                    IdentityObservationEmbedding.observation_id == observation.id
                )
            )
        ).scalars()
    )
    pending_suggestions = list(
        (
            await session.execute(
                sa.select(FaceNameSuggestion).where(
                    FaceNameSuggestion.observation_id == observation.id,
                    FaceNameSuggestion.status == FaceNameSuggestionStatus.PENDING,
                )
            )
        ).scalars()
    )
    for suggestion in pending_suggestions:
        suggestion.status = FaceNameSuggestionStatus.SUPERSEDED
        suggestion.reviewed_by = actor.email
        suggestion.reviewed_at = datetime.now(UTC)

    ranges: list[tuple[str, int, int, uuid.UUID | None]] = []
    if observation.start_ms < body.start_ms:
        ranges.append(
            (
                "before",
                observation.start_ms,
                body.start_ms,
                observation.identity_id,
            )
        )
    ranges.append(
        (
            "corrected",
            body.start_ms,
            body.end_ms,
            body.corrected_identity_id,
        )
    )
    if body.end_ms < observation.end_ms:
        ranges.append(
            (
                "after",
                body.end_ms,
                observation.end_ms,
                observation.identity_id,
            )
        )

    fragments: list[IdentityObservation] = []
    for role, start_ms, end_ms, identity_id in ranges:
        fragment_id = uuid.uuid4()
        fragment = IdentityObservation(
            id=fragment_id,
            identity_id=identity_id,
            project_id=observation.project_id,
            media_file_id=observation.media_file_id,
            asset_id=observation.asset_id,
            modality=ObservationModality.VIDEO_FACE_TRACK,
            status=ObservationStatus.ACTIVE,
            source_entity_type="video_face_track_correction",
            source_entity_id=fragment_id,
            start_ms=start_ms,
            end_ms=end_ms,
            region=deepcopy(observation.region or {}),
            quality_score=observation.quality_score,
            engine_id=observation.engine_id,
            engine_version=observation.engine_version,
            review_tags=list(observation.review_tags or []),
            review_assigned_to=observation.review_assigned_to,
            meta=_track_fragment_meta(
                observation,
                correction_id=correction_id,
                role=role,
                start_ms=start_ms,
                end_ms=end_ms,
            ),
        )
        if role == "corrected":
            fragment.meta["name_visibility"] = (
                "canonical_assignment"
                if body.corrected_identity_id is not None
                else "unassigned_after_human_correction"
        )
        session.add(fragment)
        # Explicitly establish the fragment before dependent embeddings/assertions;
        # these mappers intentionally have no ORM relationship to the observation.
        await session.flush([fragment])
        fragments.append(fragment)
        if role != "corrected":
            for embedding in source_embeddings:
                session.add(
                    IdentityObservationEmbedding(
                        observation_id=fragment.id,
                        modality=embedding.modality,
                        model_id=embedding.model_id,
                        model_version=embedding.model_version,
                        dimension=embedding.dimension,
                        vector=list(embedding.vector),
                        normalized=embedding.normalized,
                        meta={
                            **dict(embedding.meta or {}),
                            "derived_from_embedding_id": str(embedding.id),
                            "range_correction_id": str(correction_id),
                        },
                    )
                )
    selected = next(
        fragment
        for fragment in fragments
        if fragment.meta["range_correction"]["fragment_role"] == "corrected"
    )
    if observation.identity_id is not None:
        session.add(
            IdentityMatchAssertion(
                observation_id=selected.id,
                candidate_identity_id=observation.identity_id,
                decision=MatchDecision.REJECTED,
                source=MatchSource.HUMAN,
                actor=actor.email,
                reason=body.reason.strip(),
            )
        )
    if body.corrected_identity_id is not None:
        session.add(
            IdentityMatchAssertion(
                observation_id=selected.id,
                candidate_identity_id=body.corrected_identity_id,
                decision=MatchDecision.CONFIRMED,
                source=MatchSource.HUMAN,
                actor=actor.email,
                reason=body.reason.strip(),
            )
        )
    observation.status = ObservationStatus.INVALIDATED
    correction = VideoIdentityCorrection(
        id=correction_id,
        source_observation_id=observation.id,
        project_id=observation.project_id,
        media_file_id=observation.media_file_id,
        previous_identity_id=observation.identity_id,
        corrected_identity_id=body.corrected_identity_id,
        start_ms=body.start_ms,
        end_ms=body.end_ms,
        created_observation_ids=[str(fragment.id) for fragment in fragments],
        status="applied",
        reason=body.reason.strip(),
        actor=actor.email,
    )
    session.add(correction)
    await session.flush()
    session.add(
        AuditEvent(
            actor=actor.email,
            action="video_identity_range_corrected",
            entity_type="video_identity_correction",
            entity_id=str(correction.id),
            details={
                "source_observation_id": str(observation.id),
                "created_observation_ids": correction.created_observation_ids,
                "start_ms": body.start_ms,
                "end_ms": body.end_ms,
                "previous_identity_id": (
                    str(observation.identity_id) if observation.identity_id else None
                ),
                "corrected_identity_id": (
                    str(body.corrected_identity_id)
                    if body.corrected_identity_id
                    else None
                ),
                "superseded_suggestion_ids": [
                    str(suggestion.id) for suggestion in pending_suggestions
                ],
                "reason": correction.reason,
            },
        )
    )
    await _emit_identity(
        session,
        "video_range_corrected",
        body.corrected_identity_id or observation.identity_id,
        correction_id=str(correction.id),
        media_file_id=str(observation.media_file_id),
        start_ms=body.start_ms,
        end_ms=body.end_ms,
    )
    await session.commit()
    await session.refresh(correction)
    return schemas.VideoIdentityCorrectionResult(
        correction=schemas.VideoIdentityCorrectionOut.model_validate(correction),
        observations=[
            schemas.IdentityObservationOut.model_validate(fragment)
            for fragment in fragments
        ],
    )


@router.get(
    "/media/{media_id}/identity-corrections",
    response_model=list[schemas.VideoIdentityCorrectionOut],
)
async def list_video_identity_corrections(
    media_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    return list(
        (
            await session.execute(
                sa.select(VideoIdentityCorrection)
                .where(VideoIdentityCorrection.media_file_id == media_id)
                .order_by(
                    VideoIdentityCorrection.created_at.desc(),
                    VideoIdentityCorrection.id.desc(),
                )
            )
        ).scalars()
    )


@router.post(
    "/video-identity-corrections/{correction_id}/revert",
    response_model=schemas.VideoIdentityCorrectionResult,
)
async def revert_video_identity_correction(
    correction_id: uuid.UUID,
    body: schemas.VideoIdentityCorrectionRevertIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    correction = await session.scalar(
        sa.select(VideoIdentityCorrection)
        .where(VideoIdentityCorrection.id == correction_id)
        .with_for_update()
    )
    if correction is None:
        raise HTTPException(404, "video identity correction not found")
    if correction.status != "applied":
        raise HTTPException(409, "video identity correction is already reverted")
    source = await session.get(IdentityObservation, correction.source_observation_id)
    if source is None:
        raise HTTPException(409, "source face track no longer exists")
    fragments = list(
        (
            await session.execute(
                sa.select(IdentityObservation)
                .where(
                    IdentityObservation.id.in_(
                        [uuid.UUID(value) for value in correction.created_observation_ids]
                    )
                )
                .with_for_update()
            )
        ).scalars()
    )
    if len(fragments) != len(correction.created_observation_ids) or any(
        fragment.status != ObservationStatus.ACTIVE for fragment in fragments
    ):
        raise HTTPException(
            409,
            "a later correction depends on these fragments; revert it first",
        )
    for fragment in fragments:
        fragment.status = ObservationStatus.INVALIDATED
    source.status = ObservationStatus.ACTIVE
    source.identity_id = correction.previous_identity_id
    correction.status = "reverted"
    correction.reverted_by = actor.email
    correction.reverted_at = datetime.now(UTC)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="video_identity_range_correction_reverted",
            entity_type="video_identity_correction",
            entity_id=str(correction.id),
            details={
                "source_observation_id": str(source.id),
                "invalidated_observation_ids": [
                    str(fragment.id) for fragment in fragments
                ],
                "reason": body.reason.strip(),
            },
        )
    )
    await _emit_identity(
        session,
        "video_range_correction_reverted",
        source.identity_id,
        correction_id=str(correction.id),
        media_file_id=str(source.media_file_id),
    )
    await session.commit()
    await session.refresh(correction)
    await session.refresh(source)
    return schemas.VideoIdentityCorrectionResult(
        correction=schemas.VideoIdentityCorrectionOut.model_validate(correction),
        observations=[schemas.IdentityObservationOut.model_validate(source)],
    )


async def _cross_modal_association_out(
    session: AsyncSession,
    association: CrossModalIdentityAssociation,
) -> schemas.CrossModalAssociationOut:
    face = await session.get(IdentityObservation, association.face_observation_id)
    speaker_observation = await session.get(
        IdentityObservation,
        association.speaker_observation_id,
    )
    speaker = await session.get(Speaker, association.speaker_id)
    if face is None or speaker_observation is None or speaker is None:
        raise HTTPException(409, "cross-modal association evidence is incomplete")
    face_identity = (
        await session.get(Identity, face.identity_id)
        if face.identity_id is not None
        else None
    )
    speaker_identity = (
        await session.get(Identity, speaker_observation.identity_id)
        if speaker_observation.identity_id is not None
        else None
    )
    if face.start_ms is None or face.end_ms is None:
        raise HTTPException(409, "cross-modal face track is no longer time bounded")
    return schemas.CrossModalAssociationOut(
        id=association.id,
        project_id=association.project_id,
        media_file_id=association.media_file_id,
        face_observation_id=association.face_observation_id,
        speaker_observation_id=association.speaker_observation_id,
        speaker_id=association.speaker_id,
        speaker_label=speaker.label,
        status=association.status,
        temporal_overlap_ms=association.temporal_overlap_ms,
        temporal_coverage=association.temporal_coverage,
        active_speaker_score=association.active_speaker_score,
        confidence=association.confidence,
        evidence=association.evidence,
        face_identity_id=face.identity_id,
        face_identity_name=face_identity.display_name if face_identity else None,
        speaker_identity_id=speaker_observation.identity_id,
        speaker_identity_name=(
            speaker_identity.display_name if speaker_identity else None
        ),
        face_start_ms=face.start_ms,
        face_end_ms=face.end_ms,
        created_by=association.created_by,
        reviewed_by=association.reviewed_by,
        reviewed_at=association.reviewed_at,
        review_reason=association.review_reason,
        created_at=association.created_at,
        updated_at=association.updated_at,
    )


@router.get(
    "/media/{media_id}/identity-associations",
    response_model=list[schemas.CrossModalAssociationOut],
)
async def list_cross_modal_identity_associations(
    media_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    associations = list(
        (
            await session.execute(
                sa.select(CrossModalIdentityAssociation)
                .where(CrossModalIdentityAssociation.media_file_id == media_id)
                .order_by(
                    CrossModalIdentityAssociation.confidence.desc(),
                    CrossModalIdentityAssociation.created_at,
                    CrossModalIdentityAssociation.id,
                )
            )
        ).scalars()
    )
    return [
        await _cross_modal_association_out(session, association)
        for association in associations
    ]


@router.post(
    "/media/{media_id}/identity-associations/analyze",
    response_model=list[schemas.CrossModalAssociationOut],
    status_code=201,
)
async def analyze_cross_modal_identity_associations(
    media_id: uuid.UUID,
    body: schemas.CrossModalAssociationAnalyzeIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    media = await session.get(MediaFile, media_id)
    if media is None:
        raise HTTPException(404, "media not found")
    if media.kind not in {MediaKind.VIDEO, MediaKind.COMPOUND}:
        raise HTTPException(409, "face/speaker association requires video with audio")
    if media.current_revision_id is None:
        raise HTTPException(409, "run diarization before associating visible speakers")
    revision = await session.get(SegmentRevision, media.current_revision_id)
    if revision is None or not revision.has_diarization:
        raise HTTPException(409, "run diarization before associating visible speakers")
    segments = list(
        (
            await session.execute(
                sa.select(Segment).where(
                    Segment.revision_id == revision.id,
                    Segment.speaker_id.is_not(None),
                    Segment.overlap_status == "none",
                )
            )
        ).scalars()
    )
    unsafe_speech = overlap_diarization.unsafe_speaker_audio_indexes(segments)
    segments = [
        segment
        for index, segment in enumerate(segments)
        if index not in unsafe_speech
    ]
    intervals_by_speaker: dict[uuid.UUID, list[tuple[int, int]]] = {}
    for segment in segments:
        if segment.speaker_id is not None:
            intervals_by_speaker.setdefault(segment.speaker_id, []).append(
                (segment.start_ms, segment.end_ms)
            )
    speakers = {
        speaker.id: speaker
        for speaker in (
            (
                await session.execute(
                    sa.select(Speaker).where(
                        Speaker.id.in_(list(intervals_by_speaker)),
                        Speaker.media_file_id == media.id,
                    )
                )
            ).scalars()
            if intervals_by_speaker
            else []
        )
    }
    faces = list(
        (
            await session.execute(
                sa.select(IdentityObservation).where(
                    IdentityObservation.media_file_id == media.id,
                    IdentityObservation.modality
                    == ObservationModality.VIDEO_FACE_TRACK,
                    IdentityObservation.status == ObservationStatus.ACTIVE,
                    IdentityObservation.start_ms.is_not(None),
                    IdentityObservation.end_ms.is_not(None),
                )
            )
        ).scalars()
    )
    created_or_current: list[CrossModalIdentityAssociation] = []
    speaker_observations: dict[uuid.UUID, IdentityObservation] = {}
    for speaker_id, intervals in intervals_by_speaker.items():
        speaker = speakers.get(speaker_id)
        if speaker is None:
            continue
        speaker_observation = await identities_svc.speaker_observation(session, speaker)
        speaker_observations[speaker.id] = speaker_observation
        merged = cross_modal.merge_intervals(intervals)
        speaker_observation.start_ms = min(start for start, _end in merged)
        speaker_observation.end_ms = max(end for _start, end in merged)
    for speaker_id, intervals in intervals_by_speaker.items():
        speaker = speakers.get(speaker_id)
        speaker_observation = (
            speaker_observations.get(speaker_id)
            if speaker is not None
            else None
        )
        if speaker is None or speaker_observation is None:
            continue
        merged = cross_modal.merge_intervals(intervals)
        for face in faces:
            evidence = cross_modal.association_evidence(
                face_start_ms=int(face.start_ms),
                face_end_ms=int(face.end_ms),
                speaker_intervals=merged,
                face_meta=dict(face.meta or {}),
            )
            if evidence is None:
                continue
            if (
                int(evidence["temporal_overlap_ms"]) < body.minimum_overlap_ms
                or float(evidence["temporal_coverage"])
                < body.minimum_temporal_coverage
                or float(evidence["confidence"]) < body.minimum_confidence
            ):
                continue
            association = await session.scalar(
                sa.select(CrossModalIdentityAssociation).where(
                    CrossModalIdentityAssociation.face_observation_id == face.id,
                    CrossModalIdentityAssociation.speaker_observation_id
                    == speaker_observation.id,
                )
            )
            evidence.update(
                {
                    "segment_revision_id": str(revision.id),
                    "segment_revision": revision.rev,
                    "face_observation_id": str(face.id),
                    "speaker_observation_id": str(speaker_observation.id),
                    "speaker_id": str(speaker.id),
                    "speaker_label": speaker.label,
                    "face_identity_id_at_analysis": (
                        str(face.identity_id) if face.identity_id else None
                    ),
                    "speaker_identity_id_at_analysis": (
                        str(speaker_observation.identity_id)
                        if speaker_observation.identity_id
                        else None
                    ),
                    "thresholds": body.model_dump(),
                }
            )
            if association is None:
                association = CrossModalIdentityAssociation(
                    project_id=media.project_id,
                    media_file_id=media.id,
                    face_observation_id=face.id,
                    speaker_observation_id=speaker_observation.id,
                    speaker_id=speaker.id,
                    status="pending",
                    temporal_overlap_ms=int(evidence["temporal_overlap_ms"]),
                    temporal_coverage=float(evidence["temporal_coverage"]),
                    active_speaker_score=float(evidence["active_speaker_score"]),
                    confidence=float(evidence["confidence"]),
                    evidence=evidence,
                    created_by=actor.email,
                )
                session.add(association)
                await session.flush()
                session.add(
                    AuditEvent(
                        actor=actor.email,
                        action="cross_modal_identity_association_suggested",
                        entity_type="cross_modal_identity_association",
                        entity_id=str(association.id),
                        details={
                            "face_observation_id": str(face.id),
                            "speaker_observation_id": str(speaker_observation.id),
                            "confidence": association.confidence,
                        },
                    )
                )
            elif association.status == "pending":
                association.temporal_overlap_ms = int(evidence["temporal_overlap_ms"])
                association.temporal_coverage = float(evidence["temporal_coverage"])
                association.active_speaker_score = float(
                    evidence["active_speaker_score"]
                )
                association.confidence = float(evidence["confidence"])
                association.evidence = evidence
            created_or_current.append(association)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="cross_modal_identity_associations_analyzed",
            entity_type="media_file",
            entity_id=str(media.id),
            details={
                "segment_revision_id": str(revision.id),
                "face_track_count": len(faces),
                "speaker_count": len(speakers),
                "eligible_association_ids": [
                    str(association.id) for association in created_or_current
                ],
            },
        )
    )
    await events.emit(
        session,
        "identity",
        action="cross_modal_associations_analyzed",
        media_file_id=str(media.id),
        association_count=len(created_or_current),
    )
    await session.commit()
    return [
        await _cross_modal_association_out(session, association)
        for association in created_or_current
    ]


@router.post(
    "/identity-associations/{association_id}/review",
    response_model=schemas.CrossModalAssociationOut,
)
async def review_cross_modal_identity_association(
    association_id: uuid.UUID,
    body: schemas.CrossModalAssociationReviewIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    association = await session.scalar(
        sa.select(CrossModalIdentityAssociation)
        .where(CrossModalIdentityAssociation.id == association_id)
        .with_for_update()
    )
    if association is None:
        raise HTTPException(404, "cross-modal identity association not found")
    if association.status != "pending":
        raise HTTPException(409, "cross-modal identity association was already reviewed")
    media = await session.get(MediaFile, association.media_file_id)
    face = await session.get(IdentityObservation, association.face_observation_id)
    speaker_observation = await session.get(
        IdentityObservation,
        association.speaker_observation_id,
    )
    if (
        media is None
        or face is None
        or speaker_observation is None
        or face.status != ObservationStatus.ACTIVE
        or speaker_observation.status != ObservationStatus.ACTIVE
    ):
        raise HTTPException(409, "association evidence is stale; analyze again")
    if str(media.current_revision_id) != association.evidence.get(
        "segment_revision_id"
    ):
        raise HTTPException(409, "diarization changed; analyze associations again")
    previous_assignments = {
        "face_identity_id": str(face.identity_id) if face.identity_id else None,
        "speaker_identity_id": (
            str(speaker_observation.identity_id)
            if speaker_observation.identity_id
            else None
        ),
    }
    if body.decision == "confirmed":
        if (
            face.identity_id is not None
            and speaker_observation.identity_id is not None
            and face.identity_id != speaker_observation.identity_id
        ):
            raise HTTPException(
                409,
                "face and speaker currently resolve to different identities; correct one first",
            )
        shared_identity_id = face.identity_id or speaker_observation.identity_id
        if shared_identity_id is not None:
            for observation in (face, speaker_observation):
                if observation.identity_id is not None:
                    continue
                observation.identity_id = shared_identity_id
                observation.meta = {
                    **dict(observation.meta or {}),
                    "name_visibility": "canonical_assignment",
                    "cross_modal_association_id": str(association.id),
                }
                session.add(
                    IdentityMatchAssertion(
                        observation_id=observation.id,
                        candidate_identity_id=shared_identity_id,
                        decision=MatchDecision.CONFIRMED,
                        source=MatchSource.HUMAN,
                        score=association.confidence,
                        confidence=association.confidence,
                        model_id="temporal-active-speaker",
                        model_version="v1",
                        actor=actor.email,
                        reason=body.reason.strip(),
                    )
                )
    association.status = body.decision
    association.reviewed_by = actor.email
    association.reviewed_at = datetime.now(UTC)
    association.review_reason = body.reason.strip()
    association.evidence = {
        **dict(association.evidence or {}),
        "review": {
            "decision": body.decision,
            "reviewed_by": actor.email,
            "reviewed_at": association.reviewed_at.isoformat(),
            "reason": association.review_reason,
            "previous_assignments": previous_assignments,
        },
    }
    session.add(
        AuditEvent(
            actor=actor.email,
            action=f"cross_modal_identity_association_{body.decision}",
            entity_type="cross_modal_identity_association",
            entity_id=str(association.id),
            details={
                "face_observation_id": str(face.id),
                "speaker_observation_id": str(speaker_observation.id),
                "previous_assignments": previous_assignments,
                "resulting_identity_id": (
                    str(face.identity_id or speaker_observation.identity_id)
                    if face.identity_id or speaker_observation.identity_id
                    else None
                ),
                "reason": association.review_reason,
            },
        )
    )
    await _emit_identity(
        session,
        f"cross_modal_association_{body.decision}",
        face.identity_id or speaker_observation.identity_id,
        association_id=str(association.id),
        media_file_id=str(association.media_file_id),
    )
    await session.commit()
    await session.refresh(association)
    return await _cross_modal_association_out(session, association)


@router.post(
    "/identity-observations/{observation_id}/assertions",
    response_model=schemas.IdentityMatchAssertionOut,
    status_code=201,
)
async def assert_observation_match(
    observation_id: uuid.UUID,
    body: schemas.MatchAssertionCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    observation = await session.get(IdentityObservation, observation_id)
    if observation is None:
        raise HTTPException(404, "identity observation not found")
    await _identity_or_404(session, body.candidate_identity_id)
    decision = MatchDecision(body.decision)
    previous = (
        await session.execute(
            sa.select(IdentityMatchAssertion)
            .where(
                IdentityMatchAssertion.observation_id == observation.id,
                IdentityMatchAssertion.candidate_identity_id == body.candidate_identity_id,
            )
            .order_by(IdentityMatchAssertion.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    assertion = IdentityMatchAssertion(
        observation_id=observation.id,
        candidate_identity_id=body.candidate_identity_id,
        decision=decision,
        source=MatchSource.HUMAN,
        score=body.score,
        confidence=body.confidence,
        threshold=body.threshold,
        model_id=body.model_id,
        model_version=body.model_version,
        actor=actor.email,
        reason=body.reason,
        supersedes_id=previous.id if previous is not None else None,
    )
    session.add(assertion)
    if decision == MatchDecision.CONFIRMED:
        observation.identity_id = body.candidate_identity_id
    elif (
        decision in {MatchDecision.REJECTED, MatchDecision.NOT_SAME}
        and observation.identity_id == body.candidate_identity_id
    ):
        observation.identity_id = None
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_match_asserted",
            entity_type="identity_observation",
            entity_id=str(observation.id),
            details={
                "candidate_identity_id": str(body.candidate_identity_id),
                "decision": decision.value,
            },
        )
    )
    await _emit_identity(
        session,
        "match_asserted",
        observation.identity_id,
        observation_id=str(observation.id),
        candidate_identity_id=str(body.candidate_identity_id),
        decision=decision.value,
    )
    await session.commit()
    return assertion


@router.post(
    "/identity-observations/bulk",
    response_model=schemas.BulkResult,
)
async def bulk_review_observations(
    body: schemas.IdentityObservationBulkIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    observations = list(
        (
            await session.execute(
                sa.select(IdentityObservation)
                .where(IdentityObservation.id.in_(body.ids))
                .order_by(IdentityObservation.id)
                .with_for_update()
            )
        ).scalars()
    )
    found_ids = {row.id for row in observations}
    missing = [value for value in body.ids if value not in found_ids]
    if missing and not body.dry_run:
        raise HTTPException(
            409,
            {
                "code": "bulk_target_missing",
                "missing_ids": [str(value) for value in missing],
            },
        )
    candidate = None
    if body.action in {"confirm", "reject"}:
        candidate = await session.get(Identity, body.candidate_identity_id)
        if candidate is None or candidate.status != IdentityStatus.ACTIVE:
            raise HTTPException(409, "bulk identity decisions require an active candidate")
        if any(row.status.value != "active" for row in observations):
            raise HTTPException(409, "invalidated observations cannot receive identity decisions")
    tags = list(dict.fromkeys(tag.strip() for tag in body.tags if tag.strip()))
    changed = 0
    for observation in observations:
        if body.action == "add_tags":
            before = list(observation.review_tags or [])
            observation.review_tags = list(dict.fromkeys([*before, *tags]))
            changed += observation.review_tags != before
        elif body.action == "remove_tags":
            before = list(observation.review_tags or [])
            observation.review_tags = [tag for tag in before if tag not in set(tags)]
            changed += observation.review_tags != before
        elif body.action == "assign":
            next_assignee = None if body.clear_assignment else (body.assigned_to or "").strip()
            changed += observation.review_assigned_to != next_assignee
            observation.review_assigned_to = next_assignee
        else:
            changed += 1
            if body.dry_run:
                continue
            decision = (
                MatchDecision.CONFIRMED if body.action == "confirm" else MatchDecision.REJECTED
            )
            previous = await session.scalar(
                sa.select(IdentityMatchAssertion)
                .where(
                    IdentityMatchAssertion.observation_id == observation.id,
                    IdentityMatchAssertion.candidate_identity_id == candidate.id,
                )
                .order_by(
                    IdentityMatchAssertion.created_at.desc(),
                    IdentityMatchAssertion.id.desc(),
                )
                .limit(1)
            )
            session.add(
                IdentityMatchAssertion(
                    observation_id=observation.id,
                    candidate_identity_id=candidate.id,
                    decision=decision,
                    source=MatchSource.HUMAN,
                    actor=actor.email,
                    reason=body.reason.strip(),
                    supersedes_id=previous.id if previous is not None else None,
                )
            )
            if decision == MatchDecision.CONFIRMED:
                observation.identity_id = candidate.id
            elif observation.identity_id == candidate.id:
                observation.identity_id = None
    if body.dry_run:
        await session.rollback()
    else:
        session.add(
            AuditEvent(
                actor=actor.email,
                action="identity_observations_bulk_reviewed",
                entity_type="identity_observation",
                entity_id="bulk",
                details={
                    "observation_ids": [str(row.id) for row in observations],
                    "action": body.action,
                    "candidate_identity_id": (str(candidate.id) if candidate is not None else None),
                    "tags": tags,
                    "assigned_to": body.assigned_to,
                    "clear_assignment": body.clear_assignment,
                    "reason": body.reason.strip(),
                },
            )
        )
        for observation in observations:
            await _emit_identity(
                session,
                f"observations_bulk_{body.action}",
                observation.identity_id,
                observation_id=str(observation.id),
                candidate_identity_id=(str(candidate.id) if candidate is not None else None),
            )
        await session.commit()
    return schemas.BulkResult(
        action=body.action,
        requested=len(body.ids),
        matched=len(observations),
        changed=changed,
        missing_ids=missing,
        dry_run=body.dry_run,
    )


@router.post(
    "/identities/{identity_id}/not-same",
    response_model=schemas.IdentityMatchAssertionOut,
    status_code=201,
)
async def assert_identities_not_same(
    identity_id: uuid.UUID,
    body: schemas.IdentityNotSameCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    await _identity_or_404(session, identity_id)
    await _identity_or_404(session, body.other_identity_id)
    if identity_id == body.other_identity_id:
        raise HTTPException(400, "an identity cannot be marked different from itself")
    assertion = IdentityMatchAssertion(
        subject_identity_id=identity_id,
        candidate_identity_id=body.other_identity_id,
        decision=MatchDecision.NOT_SAME,
        source=MatchSource.HUMAN,
        actor=actor.email,
        reason=body.reason,
    )
    session.add(assertion)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identities_marked_not_same",
            entity_type="identity",
            entity_id=str(identity_id),
            details={"other_identity_id": str(body.other_identity_id)},
        )
    )
    await _emit_identity(
        session,
        "not_same_asserted",
        identity_id,
        other_identity_id=str(body.other_identity_id),
    )
    await session.commit()
    return assertion


@router.post(
    "/identities/{identity_id}/references",
    response_model=schemas.IdentityReferenceOut,
    status_code=201,
)
async def create_reference(
    identity_id: uuid.UUID,
    body: schemas.IdentityReferenceCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    await _identity_or_404(session, identity_id)
    observation = await session.get(IdentityObservation, body.observation_id)
    if observation is None:
        raise HTTPException(404, "identity observation not found")
    if observation.identity_id != identity_id:
        raise HTTPException(409, "the observation must be confirmed for this identity first")
    reference = IdentityReference(
        identity_id=identity_id,
        observation_id=observation.id,
        modality=observation.modality,
        quality_score=body.quality_score,
        confirmed_by=actor.email,
        confirmed_at=datetime.now(UTC),
        note=body.note,
    )
    session.add(reference)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_reference_confirmed",
            entity_type="identity",
            entity_id=str(identity_id),
            details={"observation_id": str(observation.id)},
        )
    )
    try:
        await session.flush()
        await _emit_identity(
            session,
            "reference_confirmed",
            identity_id,
            reference_id=str(reference.id),
            observation_id=str(observation.id),
        )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(409, "this observation is already a reference") from None
    return reference


@router.get(
    "/identities/{identity_id}/references",
    response_model=list[schemas.IdentityReferenceOut],
)
async def list_references(
    identity_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    await _identity_or_404(session, identity_id)
    rows = (
        (
            await session.execute(
                sa.select(IdentityReference)
                .where(IdentityReference.identity_id == identity_id)
                .order_by(IdentityReference.created_at.desc(), IdentityReference.id)
            )
        )
        .scalars()
        .all()
    )
    return rows


@router.patch(
    "/identity-references/{reference_id}",
    response_model=schemas.IdentityReferenceOut,
)
async def patch_reference(
    reference_id: uuid.UUID,
    body: schemas.IdentityReferencePatch,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    reference = await session.get(IdentityReference, reference_id)
    if reference is None:
        raise HTTPException(404, "identity reference not found")
    previous = reference.status
    reference.status = IdentityReferenceStatus(body.status)
    if body.note is not None:
        reference.note = body.note
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_reference_status_changed",
            entity_type="identity_reference",
            entity_id=str(reference.id),
            details={"from": previous.value, "to": reference.status.value},
        )
    )
    await _emit_identity(
        session,
        "reference_status_changed",
        reference.identity_id,
        reference_id=str(reference.id),
        status=reference.status.value,
    )
    await session.commit()
    await session.refresh(reference)
    return reference


@router.post(
    "/identity-observations/{observation_id}/embeddings",
    response_model=schemas.IdentityEmbeddingOut,
    status_code=201,
)
async def add_observation_embedding(
    observation_id: uuid.UUID,
    body: schemas.IdentityEmbeddingCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    observation = await session.get(IdentityObservation, observation_id)
    if observation is None:
        raise HTTPException(404, "identity observation not found")
    try:
        embedding = await identities_svc.add_observation_embedding(
            session,
            observation,
            model_id=body.model_id,
            model_version=body.model_version,
            vector=body.vector,
            normalized=body.normalized,
            meta=body.meta,
        )
        session.add(
            AuditEvent(
                actor=actor.email,
                action="identity_observation_embedded",
                entity_type="identity_observation",
                entity_id=str(observation.id),
                details={
                    "model_id": body.model_id,
                    "model_version": body.model_version,
                    "dimension": embedding.dimension,
                },
            )
        )
        await _emit_identity(
            session,
            "observation_embedded",
            observation.identity_id,
            observation_id=str(observation.id),
            model_id=body.model_id,
            model_version=body.model_version,
        )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            409, "this model version already has an embedding for the observation"
        ) from None
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(400, str(exc)) from None
    return embedding


@router.get(
    "/identity-observations/{observation_id}/candidates",
    response_model=list[schemas.IdentityCandidateOut],
)
async def observation_candidates(
    observation_id: uuid.UUID,
    limit: int = Query(default=10, ge=1, le=100),
    max_distance: float = Query(default=0.7, ge=0, le=2),
    session: AsyncSession = Depends(get_session),
):
    observation = await session.get(IdentityObservation, observation_id)
    if observation is None:
        raise HTTPException(404, "identity observation not found")
    return await identities_svc.candidate_identities(
        session,
        [observation.id],
        exclude_identity_id=observation.identity_id,
        limit=limit,
        max_distance=max_distance,
    )


@router.get(
    "/identity-observations/{observation_id}/similar",
    response_model=list[schemas.IdentityObservationSimilarityOut],
)
async def observation_similarity(
    observation_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    max_distance: float = Query(default=0.7, ge=0, le=2),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    observation = await session.get(IdentityObservation, observation_id)
    if observation is None:
        raise HTTPException(404, "identity observation not found")
    try:
        rows, visibility_filtered = (
            await similarity_search.similar_face_observations(
                session,
                observation,
                actor=actor.email,
                actor_role=actor.role,
                limit=limit,
                max_distance=max_distance,
            )
        )
    except similarity_search.SimilarityEvidenceUnavailable as exc:
        raise HTTPException(404, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_visual_similarity_viewed",
            entity_type="identity_observation",
            entity_id=str(observation.id),
            details={
                "project_id": (str(observation.project_id) if observation.project_id else None),
                "result_count": len(rows),
                "visibility_filtered_count": visibility_filtered,
                "max_distance": max_distance,
                "provider_ids": sorted(
                    {
                        str(value)
                        for row in rows
                        for value in (
                            row["provider_id"],
                            row["candidate_provider_id"],
                        )
                    }
                ),
                "evaluation_run_ids": sorted(
                    {
                        str(value)
                        for row in rows
                        for value in (
                            row["evaluation_run_id"],
                            row["candidate_evaluation_run_id"],
                        )
                    }
                ),
            },
        )
    )
    await session.commit()
    return rows


def _face_monitor_group(key: str, label: str, rows: list[FaceNameSuggestion]) -> dict:
    applied = sum(row.status == FaceNameSuggestionStatus.APPLIED for row in rows)
    dismissed = sum(row.status == FaceNameSuggestionStatus.DISMISSED for row in rows)
    rolled_back = sum(row.status == FaceNameSuggestionStatus.ROLLED_BACK for row in rows)
    reviewed = applied + dismissed + rolled_back
    post_application = applied + rolled_back
    return {
        "key": key,
        "label": label,
        "reviewed": reviewed,
        "applied": applied,
        "dismissed": dismissed,
        "rolled_back": rolled_back,
        "proposal_dismissal_rate": dismissed / reviewed if reviewed else 0.0,
        "post_application_false_match_rate": (
            rolled_back / post_application if post_application else 0.0
        ),
    }


@router.get(
    "/identity-monitoring/face-matches",
    response_model=schemas.FaceMatchMonitoringOut,
)
async def face_match_monitoring(
    project_id: uuid.UUID | None = None,
    days: int = Query(default=30, ge=1, le=365),
    minimum_sample: int = Query(default=20, ge=1, le=10000),
    warning_rate: float = Query(default=0.02, ge=0, le=1),
    critical_rate: float = Query(default=0.05, ge=0, le=1),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    if critical_rate < warning_rate:
        raise HTTPException(422, "critical_rate must be greater than or equal to warning_rate")
    window_end = datetime.now(UTC)
    window_start = window_end - timedelta(days=days)
    statement = (
        sa.select(FaceNameSuggestion, IdentityObservation.project_id, Project.name)
        .join(
            IdentityObservation,
            IdentityObservation.id == FaceNameSuggestion.observation_id,
        )
        .outerjoin(Project, Project.id == IdentityObservation.project_id)
        .where(
            FaceNameSuggestion.created_at >= window_start,
            FaceNameSuggestion.created_at <= window_end,
        )
    )
    if project_id is not None:
        statement = statement.where(IdentityObservation.project_id == project_id)
    raw = (await session.execute(statement)).all()
    rows = [row[0] for row in raw]
    grouped_models: dict[str, list[FaceNameSuggestion]] = {}
    grouped_projects: dict[str, tuple[str, list[FaceNameSuggestion]]] = {}
    grouped_confidence: dict[str, list[FaceNameSuggestion]] = {}
    grouped_daily: dict[str, list[FaceNameSuggestion]] = {}
    confidence_bounds = [
        (0.0, 0.7),
        (0.7, 0.8),
        (0.8, 0.85),
        (0.85, 0.9),
        (0.9, 0.95),
        (0.95, 1.0000001),
    ]
    for suggestion, suggestion_project_id, project_name in raw:
        model_key = f"{suggestion.model_id}@{suggestion.model_version or 'unknown'}"
        grouped_models.setdefault(model_key, []).append(suggestion)
        project_key = (
            str(suggestion_project_id) if suggestion_project_id is not None else "unscoped"
        )
        grouped_projects.setdefault(
            project_key,
            (project_name or "Unscoped", []),
        )[1].append(suggestion)
        for lower, upper in confidence_bounds:
            if lower <= suggestion.confidence < upper:
                label = f"{lower:.2f}–{min(upper, 1.0):.2f}"
                grouped_confidence.setdefault(label, []).append(suggestion)
                break
        day = suggestion.created_at.date().isoformat()
        grouped_daily.setdefault(day, []).append(suggestion)
    overall = _face_monitor_group("overall", "Overall", rows)
    if overall["reviewed"] < minimum_sample:
        alert_state = "insufficient_data"
    elif overall["post_application_false_match_rate"] >= critical_rate:
        alert_state = "critical"
    elif overall["post_application_false_match_rate"] >= warning_rate:
        alert_state = "warning"
    else:
        alert_state = "healthy"
    session.add(
        AuditEvent(
            actor=actor.email,
            action="face_match_monitoring_viewed",
            entity_type="face_name_suggestion",
            details={
                "project_id": str(project_id) if project_id else None,
                "days": days,
                "reviewed": overall["reviewed"],
                "alert_state": alert_state,
            },
        )
    )
    await session.commit()
    return schemas.FaceMatchMonitoringOut(
        window_start=window_start,
        window_end=window_end,
        project_id=project_id,
        total_suggestions=len(rows),
        pending=sum(row.status == FaceNameSuggestionStatus.PENDING for row in rows),
        reviewed=overall["reviewed"],
        applied=overall["applied"],
        dismissed=overall["dismissed"],
        rolled_back=overall["rolled_back"],
        proposal_dismissal_rate=overall["proposal_dismissal_rate"],
        post_application_false_match_rate=overall["post_application_false_match_rate"],
        alert_state=alert_state,
        minimum_sample=minimum_sample,
        warning_rate=warning_rate,
        critical_rate=critical_rate,
        by_model=[
            schemas.FaceMatchMonitoringGroup(**_face_monitor_group(key, key, values))
            for key, values in sorted(grouped_models.items())
        ],
        by_project=[
            schemas.FaceMatchMonitoringGroup(**_face_monitor_group(key, label, values))
            for key, (label, values) in sorted(grouped_projects.items())
        ],
        by_confidence=[
            schemas.FaceMatchMonitoringGroup(**_face_monitor_group(key, key, values))
            for key, values in sorted(grouped_confidence.items())
        ],
        daily=[
            schemas.FaceMatchMonitoringGroup(**_face_monitor_group(key, key, values))
            for key, values in sorted(grouped_daily.items())
        ],
    )


@router.get(
    "/identities/{identity_id}/duplicates",
    response_model=list[schemas.IdentityCandidateOut],
)
async def identity_duplicates(
    identity_id: uuid.UUID,
    limit: int = Query(default=10, ge=1, le=100),
    max_distance: float = Query(default=0.7, ge=0, le=2),
    session: AsyncSession = Depends(get_session),
):
    await _identity_or_404(session, identity_id)
    observation_ids = list(
        (
            await session.execute(
                sa.select(IdentityReference.observation_id).where(
                    IdentityReference.identity_id == identity_id,
                    IdentityReference.status == IdentityReferenceStatus.ACTIVE,
                )
            )
        ).scalars()
    )
    return await identities_svc.candidate_identities(
        session,
        observation_ids,
        exclude_identity_id=identity_id,
        limit=limit,
        max_distance=max_distance,
    )


@router.get(
    "/identity-match-assertions",
    response_model=list[schemas.IdentityMatchAssertionOut],
)
async def list_match_assertions(
    observation_id: uuid.UUID | None = None,
    identity_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
):
    stmt = sa.select(IdentityMatchAssertion)
    if observation_id is not None:
        stmt = stmt.where(IdentityMatchAssertion.observation_id == observation_id)
    if identity_id is not None:
        stmt = stmt.where(
            sa.or_(
                IdentityMatchAssertion.subject_identity_id == identity_id,
                IdentityMatchAssertion.candidate_identity_id == identity_id,
            )
        )
    return list(
        (
            await session.execute(
                stmt.order_by(
                    IdentityMatchAssertion.created_at.desc(),
                    IdentityMatchAssertion.id.desc(),
                ).limit(limit)
            )
        ).scalars()
    )


@router.post(
    "/identities/{identity_id}/merge",
    response_model=schemas.IdentityMergeOut,
    status_code=201,
)
async def merge_identity(
    identity_id: uuid.UUID,
    body: schemas.IdentityMergeCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    keep = await _identity_or_404(session, identity_id)
    absorb = await _identity_or_404(session, body.absorb_identity_id)
    try:
        operation = await identities_svc.merge_identities(session, keep, absorb, actor=actor.email)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_merged",
            entity_type="identity",
            entity_id=str(keep.id),
            details={
                "absorbed_identity_id": str(absorb.id),
                "operation_id": str(operation.id),
            },
        )
    )
    await _emit_identity(
        session,
        "merged",
        keep.id,
        absorbed_identity_id=str(absorb.id),
        operation_id=str(operation.id),
    )
    await session.commit()
    return schemas.IdentityMergeOut(
        identity=await _identity_out(session, keep),
        operation=schemas.IdentityOperationOut.model_validate(operation),
    )


@router.post(
    "/identities/{identity_id}/split",
    response_model=schemas.IdentitySplitOut,
    status_code=201,
)
async def split_identity(
    identity_id: uuid.UUID,
    body: schemas.IdentitySplitCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    source = await _identity_or_404(session, identity_id)
    try:
        created, operation = await identities_svc.split_identity(
            session,
            source,
            body.observation_ids,
            display_name=body.display_name,
            actor=actor.email,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_split",
            entity_type="identity",
            entity_id=str(source.id),
            details={
                "created_identity_id": str(created.id),
                "operation_id": str(operation.id),
                "observation_count": len(body.observation_ids),
            },
        )
    )
    await _emit_identity(
        session,
        "split",
        source.id,
        created_identity_id=str(created.id),
        operation_id=str(operation.id),
    )
    await session.commit()
    return schemas.IdentitySplitOut(
        source=await _identity_out(session, source),
        created=await _identity_out(session, created),
        operation=schemas.IdentityOperationOut.model_validate(operation),
    )


@router.get(
    "/identities/{identity_id}/operations",
    response_model=list[schemas.IdentityOperationOut],
)
async def list_identity_operations(
    identity_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    await _identity_or_404(session, identity_id)
    return list(
        (
            await session.execute(
                sa.select(IdentityOperation)
                .where(
                    sa.or_(
                        IdentityOperation.source_identity_id == identity_id,
                        IdentityOperation.target_identity_id == identity_id,
                    )
                )
                .order_by(IdentityOperation.created_at.desc(), IdentityOperation.id.desc())
            )
        ).scalars()
    )


@router.post(
    "/identity-operations/{operation_id}/reverse",
    response_model=schemas.IdentityOperationOut,
)
async def reverse_identity_operation(
    operation_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    operation = await session.get(IdentityOperation, operation_id)
    if operation is None:
        raise HTTPException(404, "identity operation not found")
    try:
        await identities_svc.reverse_operation(session, operation, actor=actor.email)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_operation_reversed",
            entity_type="identity_operation",
            entity_id=str(operation.id),
            details={
                "type": operation.type.value,
                "source_identity_id": str(operation.source_identity_id),
                "target_identity_id": str(operation.target_identity_id),
            },
        )
    )
    await _emit_identity(
        session,
        "operation_reversed",
        operation.source_identity_id,
        operation_id=str(operation.id),
        target_identity_id=str(operation.target_identity_id),
    )
    await session.commit()
    return operation
