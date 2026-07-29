"""Exact-input, blind side-by-side voice model evaluations."""

import asyncio
import hashlib
import json
import re
import secrets
import uuid
from datetime import UTC, datetime
from pathlib import Path

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas, upload_safety
from studio.api.deps import (
    AuthenticatedUser,
    get_app_settings,
    get_registry,
    get_session,
    get_storage,
    require_user,
)
from studio.core.config import Settings
from studio.db.models import (
    AssetKind,
    AuditEvent,
    JobType,
    Lane,
    Project,
    RenderStatus,
    VoiceLabMode,
    VoiceLabRender,
    VoiceModelEvaluation,
    VoiceModelEvaluationCandidate,
    VoiceModelEvaluationRating,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.base import EngineTask
from studio.engines.registry import EngineRegistry
from studio.jobs import queue
from studio.media import ffmpeg
from studio.services import assets as assets_svc
from studio.services import voice_model_evaluations as evaluation_svc
from studio.storage import Storage

router = APIRouter(
    prefix="/voice-model-evaluations",
    tags=["voice-model-evaluations"],
    dependencies=[Depends(require_user)],
)

_EXT_RE = re.compile(r"^[a-z0-9]{1,10}$")


def _safe_ext(filename: str | None) -> str:
    ext = Path(filename or "").suffix.lstrip(".").lower()
    return ext if _EXT_RE.match(ext) else "bin"


async def _evaluation_out(
    session: AsyncSession,
    evaluation: VoiceModelEvaluation,
    *,
    actor: str,
) -> schemas.VoiceModelEvaluationOut:
    candidates = list(
        (
            await session.execute(
                sa.select(VoiceModelEvaluationCandidate)
                .where(VoiceModelEvaluationCandidate.evaluation_id == evaluation.id)
                .order_by(VoiceModelEvaluationCandidate.label)
            )
        ).scalars()
    )
    render_ids = [candidate.render_id for candidate in candidates]
    renders = {
        render.id: render
        for render in (
            (
                await session.execute(
                    sa.select(VoiceLabRender).where(VoiceLabRender.id.in_(render_ids))
                )
            )
            .scalars()
            .all()
        )
    }
    ratings = list(
        (
            await session.execute(
                sa.select(VoiceModelEvaluationRating).where(
                    VoiceModelEvaluationRating.evaluation_id == evaluation.id
                )
            )
        ).scalars()
    )
    my_rating = next((rating for rating in ratings if rating.reviewer == actor), None)
    revealed = evaluation.revealed_at is not None
    candidate_out: list[schemas.VoiceModelEvaluationCandidateOut] = []
    statuses: list[RenderStatus] = []
    for candidate in candidates:
        render = renders[candidate.render_id]
        statuses.append(render.status)
        snapshot = dict(candidate.model_snapshot or {})
        candidate_out.append(
            schemas.VoiceModelEvaluationCandidateOut(
                id=candidate.id,
                label=candidate.label,
                render_id=render.id,
                status=render.status.value,
                error=render.error,
                output_asset_id=render.output_asset_id,
                automated_metrics=candidate.automated_metrics or {},
                voice_profile_id=candidate.voice_profile_id if revealed else None,
                profile_name=snapshot.get("profile_name") if revealed else None,
                engine_id=snapshot.get("engine_id") if revealed else None,
                model_fingerprint=snapshot.get("model_fingerprint") if revealed else None,
            )
        )
    status = (
        "failed"
        if any(value == RenderStatus.FAILED for value in statuses)
        else "ready"
        if statuses and all(value == RenderStatus.SUCCEEDED for value in statuses)
        else "running"
    )
    aggregate = evaluation_svc.aggregate_ratings(
        [candidate.label for candidate in candidates],
        ratings,
    )
    return schemas.VoiceModelEvaluationOut(
        id=evaluation.id,
        project_id=evaluation.project_id,
        name=evaluation.name,
        source_asset_id=evaluation.source_asset_id,
        input_hash=evaluation.input_hash,
        params=evaluation.params,
        status=status,
        revealed_at=evaluation.revealed_at,
        revealed_by=evaluation.revealed_by,
        created_by=evaluation.created_by,
        created_at=evaluation.created_at,
        updated_at=evaluation.updated_at,
        candidates=candidate_out,
        aggregate=aggregate,
        provider_evidence=evaluation_svc.provider_evidence_contribution(
            params=evaluation.params or {},
            candidate_metrics={
                candidate.label: dict(candidate.automated_metrics or {}) for candidate in candidates
            },
            aggregate=aggregate,
            revealed=revealed,
        ),
        my_rating=schemas.VoiceModelEvaluationRatingOut.model_validate(my_rating)
        if my_rating
        else None,
    )


async def _ready_profiles(
    session: AsyncSession,
    registry: EngineRegistry,
    profile_ids: list[uuid.UUID],
) -> list[VoiceProfile]:
    profiles: list[VoiceProfile] = []
    for profile_id in profile_ids:
        profile = await session.get(VoiceProfile, profile_id)
        if profile is None:
            raise HTTPException(404, f"voice profile {profile_id} not found")
        try:
            engine = registry.get(profile.engine_id or "")
        except KeyError:
            engine = None
        if (
            profile.status != VoiceProfileStatus.READY
            or engine is None
            or engine.task != EngineTask.VC
        ):
            raise HTTPException(
                409,
                f"voice profile {profile.name!r} is not backed by a ready VC model",
            )
        profiles.append(profile)
    return profiles


@router.post("", response_model=schemas.VoiceModelEvaluationOut, status_code=201)
async def create_evaluation(
    file: UploadFile,
    name: str = Form(..., min_length=1, max_length=200),
    profile_ids: str = Form(...),
    project_id: uuid.UUID | None = Form(None),
    isolate_vocals: bool = Form(False),
    pitch_shift_semitones: int = Form(0, ge=-24, le=24),
    reference_text: str = Form(default="", max_length=12_000),
    language: str = Form(default="", max_length=32),
    recording_condition: str = Form(default="", max_length=100),
    evaluation_cohort: str = Form(default="", max_length=100),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
    registry: EngineRegistry = Depends(get_registry),
):
    try:
        raw_ids = json.loads(profile_ids)
        ids = [uuid.UUID(str(value)) for value in raw_ids]
    except (json.JSONDecodeError, TypeError, ValueError):
        raise HTTPException(422, "profile_ids must be a JSON array of UUIDs") from None
    if not evaluation_svc.MIN_CANDIDATES <= len(ids) <= evaluation_svc.MAX_CANDIDATES:
        raise HTTPException(422, "choose between 2 and 4 voice models")
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "voice model choices must be unique")
    if project_id is not None and await session.get(Project, project_id) is None:
        raise HTTPException(404, "project not found")
    profiles = await _ready_profiles(session, registry, ids)

    tmp = storage.tmp / f"voice-evaluation-{uuid.uuid4().hex}"
    digest = hashlib.sha256()
    size = 0
    try:
        out = await asyncio.to_thread(tmp.open, "wb")
        try:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > settings.upload_max_bytes:
                    raise HTTPException(413, "evaluation source exceeds upload limit")
                digest.update(chunk)
                await asyncio.to_thread(out.write, chunk)
        finally:
            await asyncio.to_thread(out.close)
        if size == 0:
            raise HTTPException(400, "evaluation source is empty")
        malware_scan = await upload_safety.scan_staged_upload(tmp, settings)
        try:
            probe = await ffmpeg.probe(tmp)
        except ffmpeg.FfmpegError:
            raise HTTPException(400, "could not read evaluation source") from None
        if ffmpeg.audio_stream(probe) is None:
            raise HTTPException(400, "evaluation source has no audio stream")
        source_sha256 = digest.hexdigest()
        normalized_reference = reference_text.strip()
        quality_context = {
            "reference_text_sha256": (
                hashlib.sha256(normalized_reference.encode()).hexdigest()
                if normalized_reference
                else None
            ),
            "language": language.strip() or None,
            "recording_condition": recording_condition.strip() or None,
            "evaluation_cohort": evaluation_cohort.strip() or None,
        }
        params = {
            "isolate_vocals": isolate_vocals,
            "f0_method": "rmvpe",
            "pitch_shift_semitones": pitch_shift_semitones,
            "quality_context": quality_context,
        }
        snapshots = {
            profile.id: await evaluation_svc.model_snapshot(
                session,
                profile,
                engine_version=registry.get(profile.engine_id or "").version,
            )
            for profile in profiles
        }
        shuffled = list(profiles)
        secrets.SystemRandom().shuffle(shuffled)
        labels = [chr(ord("A") + index) for index in range(len(shuffled))]
        frozen = {
            "schema_version": 1,
            "source_sha256": source_sha256,
            "params": params,
            "candidates": [
                {
                    "label": label,
                    "model_fingerprint": snapshots[profile.id]["model_fingerprint"],
                }
                for label, profile in zip(labels, shuffled, strict=True)
            ],
        }
        input_hash = evaluation_svc.canonical_hash(frozen)
        evaluation_id = uuid.uuid4()
        render_ids = {profile.id: uuid.uuid4() for profile in shuffled}
        source = await assets_svc.add_asset(
            session,
            storage,
            project_id=project_id,
            media_file_id=None,
            kind=AssetKind.VOICE_LAB_SOURCE,
            src=tmp,
            ext=_safe_ext(file.filename),
            meta={
                "role": "voice_model_evaluation_source",
                "original_name": Path(file.filename or "comparison-source").name[:400],
                "upload_sha256": source_sha256,
                "malware_scan": malware_scan,
            },
            known_sha256=source_sha256,
        )
        evaluation = VoiceModelEvaluation(
            id=evaluation_id,
            project_id=project_id,
            name=name.strip(),
            source_asset_id=source.id,
            input_hash=input_hash,
            params={**params, "schema_version": 1},
            created_by=actor.email,
        )
        session.add(evaluation)
        await session.flush()
        for label, profile in zip(
            labels,
            shuffled,
            strict=True,
        ):
            render = VoiceLabRender(
                id=render_ids[profile.id],
                project_id=project_id,
                mode=VoiceLabMode.UPLOAD,
                display_name=f"{evaluation.name} · candidate {label}",
                voice_profile_id=profile.id,
                source_asset_id=source.id,
                params=params,
            )
            session.add(render)
            await session.flush()
            candidate = VoiceModelEvaluationCandidate(
                evaluation_id=evaluation.id,
                label=label,
                render_id=render.id,
                voice_profile_id=profile.id,
                model_snapshot=snapshots[profile.id],
            )
            session.add(candidate)
            await session.flush()
            render.params = {
                **params,
                "voice_model_evaluation": {
                    "evaluation_id": str(evaluation.id),
                    "candidate_id": str(candidate.id),
                    "label": label,
                    "input_hash": input_hash,
                    "model_snapshot": snapshots[profile.id],
                    "quality_context": quality_context,
                },
            }
            job = await queue.enqueue(
                session,
                type=JobType.VOICE_LAB,
                lane=Lane.GPU,
                payload={
                    "render_id": str(render.id),
                    "evaluation_reference_text": normalized_reference,
                },
                project_id=project_id,
            )
            render.job_id = job.id
        session.add(
            AuditEvent(
                actor=actor.email,
                action="voice_model_evaluation_created",
                entity_type="voice_model_evaluation",
                entity_id=str(evaluation.id),
                details={
                    "input_hash": input_hash,
                    "candidate_count": len(shuffled),
                    "source_asset_id": str(source.id),
                    "project_id": str(project_id) if project_id else None,
                },
            )
        )
        await session.commit()
        return await _evaluation_out(session, evaluation, actor=actor.email)
    finally:
        await asyncio.to_thread(tmp.unlink, missing_ok=True)


@router.get("", response_model=list[schemas.VoiceModelEvaluationOut])
async def list_evaluations(
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    evaluations = list(
        (
            await session.execute(
                sa.select(VoiceModelEvaluation)
                .order_by(VoiceModelEvaluation.created_at.desc())
                .limit(100)
            )
        ).scalars()
    )
    return [
        await _evaluation_out(session, evaluation, actor=actor.email) for evaluation in evaluations
    ]


@router.get("/{evaluation_id}", response_model=schemas.VoiceModelEvaluationOut)
async def get_evaluation(
    evaluation_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    evaluation = await session.get(VoiceModelEvaluation, evaluation_id)
    if evaluation is None:
        raise HTTPException(404, "voice model evaluation not found")
    return await _evaluation_out(session, evaluation, actor=actor.email)


@router.get("/{evaluation_id}/evidence")
async def export_evaluation_evidence(
    evaluation_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    evaluation = await session.get(VoiceModelEvaluation, evaluation_id)
    if evaluation is None:
        raise HTTPException(404, "voice model evaluation not found")
    if evaluation.revealed_at is None:
        raise HTTPException(
            409,
            "save a blind rating and reveal model identities before exporting evidence",
        )
    result = await _evaluation_out(session, evaluation, actor=actor.email)
    return {
        "schema": "identity-media-studio.voice-model-evaluation-evidence.v1",
        "evaluation_id": str(result.id),
        "input_hash": result.input_hash,
        "params": result.params,
        "created_at": result.created_at.isoformat(),
        "revealed_at": result.revealed_at.isoformat() if result.revealed_at else None,
        "aggregate": result.aggregate,
        "provider_evidence": result.provider_evidence,
        "candidates": [
            {
                "label": candidate.label,
                "voice_profile_id": str(candidate.voice_profile_id),
                "profile_name": candidate.profile_name,
                "engine_id": candidate.engine_id,
                "model_fingerprint": candidate.model_fingerprint,
                "automated_metrics": candidate.automated_metrics,
            }
            for candidate in result.candidates
        ],
    }


@router.put(
    "/{evaluation_id}/rating",
    response_model=schemas.VoiceModelEvaluationOut,
)
async def rate_evaluation(
    evaluation_id: uuid.UUID,
    body: schemas.VoiceModelEvaluationRatingIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    evaluation = await session.get(VoiceModelEvaluation, evaluation_id)
    if evaluation is None:
        raise HTTPException(404, "voice model evaluation not found")
    if evaluation.revealed_at is not None:
        raise HTTPException(409, "ratings are locked after model identities are revealed")
    candidates = list(
        (
            await session.execute(
                sa.select(VoiceModelEvaluationCandidate).where(
                    VoiceModelEvaluationCandidate.evaluation_id == evaluation.id
                )
            )
        ).scalars()
    )
    renders = list(
        (
            await session.execute(
                sa.select(VoiceLabRender).where(
                    VoiceLabRender.id.in_([candidate.render_id for candidate in candidates])
                )
            )
        ).scalars()
    )
    if not renders or any(render.status != RenderStatus.SUCCEEDED for render in renders):
        raise HTTPException(409, "all candidate renders must succeed before rating")
    try:
        ratings = evaluation_svc.validate_ratings(
            {candidate.label for candidate in candidates},
            [rating.model_dump() for rating in body.ratings],
            body.preferred_label,
        )
    except evaluation_svc.VoiceModelEvaluationError as exc:
        raise HTTPException(422, str(exc)) from None
    row = await session.scalar(
        sa.select(VoiceModelEvaluationRating).where(
            VoiceModelEvaluationRating.evaluation_id == evaluation.id,
            VoiceModelEvaluationRating.reviewer == actor.email,
        )
    )
    created = row is None
    if row is None:
        row = VoiceModelEvaluationRating(
            evaluation_id=evaluation.id,
            reviewer=actor.email,
        )
        session.add(row)
    row.blind = evaluation.revealed_at is None
    row.ratings = ratings
    row.preferred_label = body.preferred_label.strip().upper()
    row.note = body.note.strip()
    await session.flush()
    session.add(
        AuditEvent(
            actor=actor.email,
            action="voice_model_evaluation_rated",
            entity_type="voice_model_evaluation",
            entity_id=str(evaluation.id),
            details={
                "rating_id": str(row.id),
                "created": created,
                "blind": row.blind,
                "preferred_label": row.preferred_label,
            },
        )
    )
    await session.commit()
    return await _evaluation_out(session, evaluation, actor=actor.email)


@router.post(
    "/{evaluation_id}/reveal",
    response_model=schemas.VoiceModelEvaluationOut,
)
async def reveal_evaluation(
    evaluation_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    evaluation = await session.get(VoiceModelEvaluation, evaluation_id)
    if evaluation is None:
        raise HTTPException(404, "voice model evaluation not found")
    if evaluation.revealed_at is None:
        rating = await session.scalar(
            sa.select(VoiceModelEvaluationRating).where(
                VoiceModelEvaluationRating.evaluation_id == evaluation.id,
                VoiceModelEvaluationRating.reviewer == actor.email,
            )
        )
        if rating is None:
            raise HTTPException(409, "submit a blind rating before revealing model identities")
        evaluation.revealed_at = datetime.now(UTC)
        evaluation.revealed_by = actor.email
        session.add(
            AuditEvent(
                actor=actor.email,
                action="voice_model_evaluation_revealed",
                entity_type="voice_model_evaluation",
                entity_id=str(evaluation.id),
                details={"input_hash": evaluation.input_hash},
            )
        )
        await session.commit()
    return await _evaluation_out(session, evaluation, actor=actor.email)
