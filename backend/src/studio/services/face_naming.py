"""Automatic face naming over canonical identity observations."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import (
    AuditEvent,
    FaceNameSuggestion,
    FaceNameSuggestionStatus,
    FaceNamingPolicy,
    Identity,
    IdentityMatchAssertion,
    IdentityObservation,
    MatchDecision,
    MatchSource,
    MediaFile,
    RouteDecision,
)


async def project_policy(
    session: AsyncSession,
    project_id: uuid.UUID,
) -> FaceNamingPolicy | None:
    return await session.scalar(
        sa.select(FaceNamingPolicy).where(FaceNamingPolicy.project_id == project_id)
    )


async def create_suggestion(
    session: AsyncSession,
    *,
    observation: IdentityObservation,
    candidate: dict,
    policy: FaceNamingPolicy,
    media: MediaFile,
    route_decision: RouteDecision | None,
    requester: str,
) -> FaceNameSuggestion:
    """Persist a high-confidence match and apply it immediately."""
    del media
    identity = await session.get(Identity, candidate["identity_id"])
    if identity is None:
        raise ValueError("candidate identity no longer exists")
    existing = await session.scalar(
        sa.select(FaceNameSuggestion).where(
            FaceNameSuggestion.observation_id == observation.id,
            FaceNameSuggestion.candidate_identity_id == identity.id,
            FaceNameSuggestion.model_id == candidate["model_id"],
            FaceNameSuggestion.model_version == candidate["model_version"],
        )
    )
    if existing is not None:
        return existing
    suggestion = FaceNameSuggestion(
        observation_id=observation.id,
        candidate_identity_id=identity.id,
        status=FaceNameSuggestionStatus.APPLIED,
        distance=candidate["distance"],
        confidence=candidate["confidence"],
        threshold=policy.minimum_confidence,
        model_id=candidate["model_id"],
        model_version=candidate["model_version"],
        route_decision_id=route_decision.id if route_decision else None,
        evidence={
            "candidate_display_name": identity.display_name,
            "observation_crop_asset_id": (
                str(observation.asset_id) if observation.asset_id else None
            ),
            "distance": candidate["distance"],
            "confidence": candidate["confidence"],
            "threshold": policy.minimum_confidence,
            "model_id": candidate["model_id"],
            "model_version": candidate["model_version"],
            "route_decision_id": str(route_decision.id) if route_decision else None,
        },
        reviewed_by=requester,
        reviewed_at=datetime.now(UTC),
    )
    observation.identity_id = identity.id
    observation.meta = {
        key: value
        for key, value in (observation.meta or {}).items()
        if key != "face_cluster"
    }
    session.add(suggestion)
    await session.flush()
    session.add(
        IdentityMatchAssertion(
            observation_id=observation.id,
            candidate_identity_id=identity.id,
            decision=MatchDecision.CONFIRMED,
            source=MatchSource.AUTOMATIC,
            score=1.0 - suggestion.distance,
            confidence=suggestion.confidence,
            threshold=suggestion.threshold,
            model_id=suggestion.model_id,
            model_version=suggestion.model_version,
            actor=requester,
            reason="Applied automatic face match",
        )
    )
    session.add(
        AuditEvent(
            actor=requester,
            action="face_name_applied",
            entity_type="face_name_suggestion",
            entity_id=str(suggestion.id),
            details={
                "observation_id": str(observation.id),
                "candidate_identity_id": str(identity.id),
                "confidence": suggestion.confidence,
            },
        )
    )
    return suggestion


async def rollback_suggestion(
    session: AsyncSession,
    suggestion: FaceNameSuggestion,
    *,
    actor: str,
    reason: str,
) -> FaceNameSuggestion:
    observation = await session.get(IdentityObservation, suggestion.observation_id)
    if observation is None:
        raise ValueError("face observation no longer exists")
    if observation.identity_id == suggestion.candidate_identity_id:
        observation.identity_id = None
    suggestion.status = FaceNameSuggestionStatus.ROLLED_BACK
    suggestion.reviewed_by = actor
    suggestion.reviewed_at = datetime.now(UTC)
    suggestion.rolled_back_at = datetime.now(UTC)
    suggestion.rollback_reason = reason
    session.add(
        IdentityMatchAssertion(
            observation_id=observation.id,
            candidate_identity_id=suggestion.candidate_identity_id,
            decision=MatchDecision.REJECTED,
            source=MatchSource.HUMAN,
            confidence=suggestion.confidence,
            threshold=suggestion.threshold,
            model_id=suggestion.model_id,
            model_version=suggestion.model_version,
            actor=actor,
            reason=reason,
        )
    )
    session.add(
        AuditEvent(
            actor=actor,
            action="face_name_rolled_back",
            entity_type="face_name_suggestion",
            entity_id=str(suggestion.id),
            details={
                "observation_id": str(observation.id),
                "candidate_identity_id": str(suggestion.candidate_identity_id),
                "reason": reason,
            },
        )
    )
    await session.flush()
    return suggestion
