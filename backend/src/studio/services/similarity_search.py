"""Face and voice similarity over evaluated, model-compatible evidence."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import numpy as np
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import (
    EvaluationRun,
    EvaluationRunStatus,
    Identity,
    IdentityObservation,
    IdentityObservationEmbedding,
    IdentityScope,
    IdentityStatus,
    Job,
    JobStatus,
    JobType,
    MediaFile,
    ModelProvider,
    ObservationModality,
    ObservationStatus,
    ProviderLifecycle,
    RouteDecision,
    Segment,
    Speaker,
    SpeakerEmbedding,
    UserRole,
)

_FACE_MODALITIES = {
    ObservationModality.PHOTO_FACE,
    ObservationModality.VIDEO_FACE_TRACK,
}
_FACE_CAPABILITIES = {"detection", "tracking"}


class SimilarityEvidenceUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class EvaluatedEvidence:
    provider_id: uuid.UUID
    evaluation_run_id: uuid.UUID
    route_decision_id: uuid.UUID | None
    model_id: str
    model_version: str | None


def identity_is_disclosed(
    identity: Identity | None,
    *,
    actor_role: UserRole,
    project_id: uuid.UUID,
) -> bool:
    del project_id
    if identity is None:
        return True
    if identity.status != IdentityStatus.ACTIVE:
        return False
    return actor_role == UserRole.ADMIN or identity.scope in {
        IdentityScope.WORKSPACE,
        IdentityScope.PROJECT,
    }


async def _evaluated_face_evidence(
    session: AsyncSession,
    embedding: IdentityObservationEmbedding,
    *,
    expected_project_id: uuid.UUID,
    expected_media_file_id: uuid.UUID,
    cache: dict[tuple, EvaluatedEvidence | None],
) -> EvaluatedEvidence | None:
    metadata = embedding.meta or {}
    if metadata.get("provenance") != "evaluated_worker":
        return None
    raw_route_id = metadata.get("route_decision_id")
    raw_job_id = metadata.get("producer_job_id")
    try:
        route_id = uuid.UUID(str(raw_route_id))
        job_id = uuid.UUID(str(raw_job_id))
    except (TypeError, ValueError):
        return None
    cache_key = (
        route_id,
        job_id,
        embedding.model_id,
        embedding.model_version,
        expected_project_id,
        expected_media_file_id,
    )
    if cache_key in cache:
        return cache[cache_key]
    route = await session.get(RouteDecision, route_id)
    job = await session.get(Job, job_id)
    if (
        route is None
        or job is None
        or job.status != JobStatus.SUCCEEDED
        or route.project_id != expected_project_id
        or job.project_id != expected_project_id
        or job.media_file_id != expected_media_file_id
        or str(route_id) not in {str(value) for value in (job.route_decision_ids or [])}
        or route.capability not in _FACE_CAPABILITIES
        or route.selected_provider_id is None
        or route.evaluation_run_id is None
    ):
        cache[cache_key] = None
        return None
    provider = await session.get(ModelProvider, route.selected_provider_id)
    evaluation = await session.get(EvaluationRun, route.evaluation_run_id)
    if (
        provider is None
        or evaluation is None
        or provider.lifecycle != ProviderLifecycle.ACTIVE
        or not provider.enabled
        or provider.key != embedding.model_id
        or provider.version != embedding.model_version
        or provider.promoted_evaluation_run_id != evaluation.id
        or evaluation.provider_id != provider.id
        or evaluation.status != EvaluationRunStatus.PASSED
        or evaluation.capability != route.capability
        or evaluation.evidence_status not in {"complete", "conformance"}
    ):
        cache[cache_key] = None
        return None
    evidence = EvaluatedEvidence(
        provider_id=provider.id,
        evaluation_run_id=evaluation.id,
        route_decision_id=route.id,
        model_id=embedding.model_id,
        model_version=embedding.model_version,
    )
    cache[cache_key] = evidence
    return evidence


async def _evaluated_voice_evidence(
    session: AsyncSession,
    embedding: SpeakerEmbedding,
    *,
    expected_project_id: uuid.UUID,
    cache: dict[tuple, EvaluatedEvidence | None],
) -> EvaluatedEvidence | None:
    key = (
        embedding.route_decision_id,
        embedding.producer_job_id,
        embedding.model_id,
        embedding.model_version,
        expected_project_id,
    )
    if key in cache:
        return cache[key]
    route = (
        await session.get(RouteDecision, embedding.route_decision_id)
        if embedding.route_decision_id is not None
        else None
    )
    job = (
        await session.get(Job, embedding.producer_job_id)
        if embedding.producer_job_id is not None
        else None
    )
    if (
        route is None
        or job is None
        or job.status != JobStatus.SUCCEEDED
        or job.type != JobType.MATCH_SPEAKERS
        or route.project_id != expected_project_id
        or job.project_id != expected_project_id
        or str(route.id) not in {str(value) for value in (job.route_decision_ids or [])}
        or route.capability != "embedding"
        or route.selected_provider_id is None
        or route.evaluation_run_id is None
    ):
        cache[key] = None
        return None
    provider = await session.get(ModelProvider, route.selected_provider_id)
    evaluation = await session.get(EvaluationRun, route.evaluation_run_id)
    if (
        provider is None
        or evaluation is None
        or provider.lifecycle != ProviderLifecycle.ACTIVE
        or not provider.enabled
        or "embedding" not in (provider.capabilities or [])
        or provider.key != embedding.model_id
        or provider.version != embedding.model_version
        or provider.promoted_evaluation_run_id != evaluation.id
        or evaluation.provider_id != provider.id
        or evaluation.status != EvaluationRunStatus.PASSED
        or evaluation.capability != "embedding"
        or evaluation.evidence_status not in {"complete", "conformance"}
    ):
        cache[key] = None
        return None
    evidence = EvaluatedEvidence(
        provider_id=provider.id,
        evaluation_run_id=evaluation.id,
        route_decision_id=route.id,
        model_id=embedding.model_id,
        model_version=embedding.model_version,
    )
    cache[key] = evidence
    return evidence


def _cosine_distance(left: list[float], right: list[float]) -> float | None:
    left_row = np.asarray(left, dtype=np.float32)
    right_row = np.asarray(right, dtype=np.float32)
    if (
        left_row.ndim != 1
        or right_row.ndim != 1
        or left_row.size == 0
        or left_row.shape != right_row.shape
        or not np.isfinite(left_row).all()
        or not np.isfinite(right_row).all()
    ):
        return None
    denominator = float(np.linalg.norm(left_row)) * float(np.linalg.norm(right_row))
    if denominator <= 1e-12:
        return None
    return float(1 - np.dot(left_row, right_row) / denominator)


async def similar_face_observations(
    session: AsyncSession,
    observation: IdentityObservation,
    *,
    actor: str,
    actor_role: UserRole,
    limit: int,
    max_distance: float,
) -> tuple[list[dict], int]:
    """Compare currently evaluated project face evidence."""
    if observation.modality not in _FACE_MODALITIES:
        raise ValueError("visual similarity requires a photo face or video face track")
    if observation.status != ObservationStatus.ACTIVE or observation.project_id is None:
        raise SimilarityEvidenceUnavailable("source face observation is not active")
    source_identity = (
        await session.get(Identity, observation.identity_id)
        if observation.identity_id is not None
        else None
    )
    if not identity_is_disclosed(
        source_identity,
        actor_role=actor_role,
        project_id=observation.project_id,
    ):
        raise SimilarityEvidenceUnavailable("source face observation is not available")
    source_embeddings = list(
        (
            await session.execute(
                sa.select(IdentityObservationEmbedding).where(
                    IdentityObservationEmbedding.observation_id == observation.id,
                )
            )
        ).scalars()
    )
    route_cache: dict[tuple, EvaluatedEvidence | None] = {}
    evaluated_sources = [
        (embedding, evidence)
        for embedding in source_embeddings
        if (
            evidence := await _evaluated_face_evidence(
                session,
                embedding,
                expected_project_id=observation.project_id,
                expected_media_file_id=observation.media_file_id,
                cache=route_cache,
            )
        )
        is not None
    ]
    if not evaluated_sources:
        raise SimilarityEvidenceUnavailable(
            "source face has no currently promoted evaluated embedding evidence"
        )

    candidate_rows = (
        await session.execute(
            sa.select(IdentityObservation, Identity, MediaFile)
            .outerjoin(Identity, Identity.id == IdentityObservation.identity_id)
            .join(MediaFile, MediaFile.id == IdentityObservation.media_file_id)
            .where(
                IdentityObservation.id != observation.id,
                IdentityObservation.project_id == observation.project_id,
                IdentityObservation.status == ObservationStatus.ACTIVE,
                IdentityObservation.modality.in_(_FACE_MODALITIES),
            )
        )
    ).all()
    allowed: dict[uuid.UUID, tuple[IdentityObservation, Identity | None, MediaFile]] = {}
    visibility_filtered = 0
    for candidate, identity, media in candidate_rows:
        if not identity_is_disclosed(
            identity,
            actor_role=actor_role,
            project_id=observation.project_id,
        ):
            visibility_filtered += 1
            continue
        allowed[candidate.id] = (candidate, identity, media)
    if not allowed:
        return [], visibility_filtered

    candidate_embeddings = list(
        (
            await session.execute(
                sa.select(IdentityObservationEmbedding).where(
                    IdentityObservationEmbedding.observation_id.in_(allowed),
                )
            )
        ).scalars()
    )
    best: dict[uuid.UUID, dict] = {}
    for candidate_embedding in candidate_embeddings:
        candidate, identity, media = allowed[candidate_embedding.observation_id]
        candidate_evidence = await _evaluated_face_evidence(
            session,
            candidate_embedding,
            expected_project_id=observation.project_id,
            expected_media_file_id=candidate.media_file_id,
            cache=route_cache,
        )
        if candidate_evidence is None:
            continue
        for source_embedding, source_evidence in evaluated_sources:
            if (
                candidate_embedding.model_id != source_embedding.model_id
                or candidate_embedding.model_version != source_embedding.model_version
                or candidate_embedding.dimension != source_embedding.dimension
            ):
                continue
            distance = _cosine_distance(
                list(source_embedding.vector),
                list(candidate_embedding.vector),
            )
            if distance is None or distance > max_distance:
                continue
            current = best.get(candidate.id)
            if current is None or distance < current["distance"]:
                best[candidate.id] = {
                    "observation": candidate,
                    "distance": distance,
                    "confidence": max(0.0, min(1.0, 1.0 - distance)),
                    "model_id": source_embedding.model_id,
                    "model_version": source_embedding.model_version,
                    "assigned_identity_id": candidate.identity_id,
                    "assigned_display_name": (
                        identity.display_name if identity is not None else None
                    ),
                    "media_name": media.display_name,
                    "source_route_decision_id": source_evidence.route_decision_id,
                    "candidate_route_decision_id": (
                        candidate_evidence.route_decision_id
                    ),
                    "provider_id": source_evidence.provider_id,
                    "evaluation_run_id": source_evidence.evaluation_run_id,
                    "candidate_provider_id": candidate_evidence.provider_id,
                    "candidate_evaluation_run_id": (
                        candidate_evidence.evaluation_run_id
                    ),
                }
    return (
        sorted(
            best.values(),
            key=lambda row: (
                row["distance"],
                -(row["observation"].quality_score or 0.0),
                row["observation"].created_at,
                row["observation"].id,
            ),
        )[:limit],
        visibility_filtered,
    )


async def similar_voice_appearances(
    session: AsyncSession,
    speaker: Speaker,
    *,
    actor: str,
    actor_role: UserRole,
    limit: int,
    max_distance: float,
) -> tuple[list[dict], int]:
    """Find current voice occurrences from evaluated embeddings."""
    if speaker.media_file_id is None:
        raise SimilarityEvidenceUnavailable("speaker has no source media")
    source_observation = await session.scalar(
        sa.select(IdentityObservation).where(
            IdentityObservation.source_entity_type == "speaker",
            IdentityObservation.source_entity_id == speaker.id,
            IdentityObservation.modality == ObservationModality.AUDIO_SPEAKER,
            IdentityObservation.status == ObservationStatus.ACTIVE,
        )
    )
    source_identity_id = (
        source_observation.identity_id if source_observation is not None else None
    )
    source_identity = (
        await session.get(Identity, source_identity_id)
        if source_identity_id is not None
        else None
    )
    if not identity_is_disclosed(
        source_identity,
        actor_role=actor_role,
        project_id=speaker.project_id,
    ):
        raise SimilarityEvidenceUnavailable("source voice is not available")
    source_embeddings = list(
        (
            await session.execute(
                sa.select(SpeakerEmbedding).where(
                    SpeakerEmbedding.speaker_id == speaker.id,
                    SpeakerEmbedding.stale.is_(False),
                )
            )
        ).scalars()
    )
    provider_cache: dict[tuple, EvaluatedEvidence | None] = {}
    evaluated_sources = [
        (embedding, evidence)
        for embedding in source_embeddings
        if (
            evidence := await _evaluated_voice_evidence(
                session,
                embedding,
                expected_project_id=speaker.project_id,
                cache=provider_cache,
            )
        )
        is not None
    ]
    if not evaluated_sources:
        raise SimilarityEvidenceUnavailable(
            "source voice has no currently promoted evaluated embedding evidence"
        )

    rows = (
        await session.execute(
            sa.select(
                SpeakerEmbedding,
                Speaker,
                MediaFile,
                IdentityObservation,
                Identity,
            )
            .join(Speaker, Speaker.id == SpeakerEmbedding.speaker_id)
            .join(MediaFile, MediaFile.id == SpeakerEmbedding.media_file_id)
            .outerjoin(
                IdentityObservation,
                sa.and_(
                    IdentityObservation.source_entity_type == "speaker",
                    IdentityObservation.source_entity_id == Speaker.id,
                    IdentityObservation.modality
                    == ObservationModality.AUDIO_SPEAKER,
                    IdentityObservation.status == ObservationStatus.ACTIVE,
                ),
            )
            .outerjoin(Identity, Identity.id == IdentityObservation.identity_id)
            .where(
                SpeakerEmbedding.speaker_id != speaker.id,
                SpeakerEmbedding.stale.is_(False),
                Speaker.project_id == speaker.project_id,
            )
        )
    ).all()
    best: dict[uuid.UUID, dict] = {}
    visibility_filtered = 0
    for candidate_embedding, candidate, media, candidate_observation, identity in rows:
        evidence = await _evaluated_voice_evidence(
            session,
            candidate_embedding,
            expected_project_id=speaker.project_id,
            cache=provider_cache,
        )
        if evidence is None or not identity_is_disclosed(
            identity,
            actor_role=actor_role,
            project_id=speaker.project_id,
        ):
            visibility_filtered += 1
            continue
        candidate_identity_id = (
            candidate_observation.identity_id
            if candidate_observation is not None
            else None
        )
        for source_embedding, source_evidence in evaluated_sources:
            if (
                candidate_embedding.model_id != source_embedding.model_id
                or candidate_embedding.model_version != source_embedding.model_version
            ):
                continue
            distance = _cosine_distance(
                list(source_embedding.vector),
                list(candidate_embedding.vector),
            )
            if distance is None or distance > max_distance:
                continue
            current = best.get(candidate.id)
            if current is None or distance < current["distance"]:
                best[candidate.id] = {
                    "speaker_id": candidate.id,
                    "media_file_id": media.id,
                    "media_name": media.display_name,
                    "identity_id": candidate_identity_id,
                    "identity_name": (
                        identity.display_name if identity is not None else None
                    ),
                    "distance": distance,
                    "confidence": max(0.0, min(1.0, 1.0 - distance)),
                    "model_id": source_embedding.model_id,
                    "model_version": source_embedding.model_version,
                    "source_route_decision_id": (
                        source_evidence.route_decision_id
                    ),
                    "candidate_route_decision_id": evidence.route_decision_id,
                    "provider_id": source_evidence.provider_id,
                    "evaluation_run_id": source_evidence.evaluation_run_id,
                    "candidate_provider_id": evidence.provider_id,
                    "candidate_evaluation_run_id": evidence.evaluation_run_id,
                    "speech_seconds": candidate_embedding.speech_seconds,
                }
    ordered = sorted(
        best.values(),
        key=lambda row: (
            row["distance"],
            -row["speech_seconds"],
            row["media_name"],
            row["speaker_id"],
        ),
    )[:limit]
    if ordered:
        ranges = (
            await session.execute(
                sa.select(
                    Segment.speaker_id,
                    sa.func.min(Segment.start_ms).label("start_ms"),
                    sa.func.max(Segment.end_ms).label("end_ms"),
                )
                .join(MediaFile, MediaFile.current_revision_id == Segment.revision_id)
                .where(Segment.speaker_id.in_([row["speaker_id"] for row in ordered]))
                .group_by(Segment.speaker_id)
            )
        ).all()
        range_by_speaker = {
            row.speaker_id: (row.start_ms, row.end_ms) for row in ranges
        }
        for row in ordered:
            row["start_ms"], row["end_ms"] = range_by_speaker.get(
                row["speaker_id"],
                (None, None),
            )
    return ordered, visibility_filtered
