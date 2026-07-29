"""Canonical cross-modal identity helpers used by legacy speaker workflows.

The current UI and API still expose ``GlobalSpeaker`` while Phase 1 is migrated.
These helpers make every new or changed audio identity produce the canonical
Identity/Observation/Assertion records without breaking that compatibility surface.
"""

import uuid
from datetime import UTC, datetime

import numpy as np
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import (
    GlobalSpeaker,
    Identity,
    IdentityAlias,
    IdentityExternalId,
    IdentityMatchAssertion,
    IdentityObservation,
    IdentityObservationEmbedding,
    IdentityOperation,
    IdentityOperationStatus,
    IdentityOperationType,
    IdentityReference,
    IdentityReferenceStatus,
    IdentityStatus,
    MatchDecision,
    MatchSource,
    ObservationModality,
    Speaker,
    SpeakerEmbedding,
    VoiceProfile,
)


def normalize_identity_name(value: str) -> str:
    return " ".join(value.strip().casefold().split())


async def ensure_global_identity(
    session: AsyncSession,
    global_speaker: GlobalSpeaker,
) -> Identity:
    """Return/create the canonical identity paired with a legacy global speaker."""
    identity = None
    if global_speaker.identity_id is not None:
        identity = await session.get(Identity, global_speaker.identity_id)
    if identity is None:
        # Migration and new audio identities deliberately share UUIDs. This preserves
        # stable external identifiers while the compatibility API is phased out.
        identity = await session.get(Identity, global_speaker.id)
    if identity is None:
        identity = Identity(
            id=global_speaker.id,
            display_name=global_speaker.name,
            description=global_speaker.notes,
            meta={"created_from": "global_speaker"},
        )
        session.add(identity)
        await session.flush()
        session.add(
            IdentityAlias(
                identity_id=identity.id,
                value=global_speaker.name,
                normalized_value=normalize_identity_name(global_speaker.name),
                kind="alias",
                source="global_speaker",
                is_primary=True,
            )
        )
    global_speaker.identity_id = identity.id
    await session.flush()
    return identity


async def ensure_voice_identity(
    session: AsyncSession,
    profile: VoiceProfile,
) -> Identity:
    if profile.identity_id is not None:
        identity = await session.get(Identity, profile.identity_id)
        if identity is not None:
            return identity
    if profile.global_speaker_id is not None:
        global_speaker = await session.get(GlobalSpeaker, profile.global_speaker_id)
        if global_speaker is not None:
            identity = await ensure_global_identity(session, global_speaker)
            profile.identity_id = identity.id
            await session.flush()
            return identity
    identity = Identity(
        display_name=profile.name,
        description=profile.description,
        meta={"created_from": "voice_profile"},
    )
    session.add(identity)
    await session.flush()
    profile.identity_id = identity.id
    session.add(
        IdentityAlias(
            identity_id=identity.id,
            value=profile.name,
            normalized_value=normalize_identity_name(profile.name),
            kind="alias",
            source="voice_profile",
            is_primary=True,
        )
    )
    await session.flush()
    return identity


async def speaker_observation(
    session: AsyncSession,
    speaker: Speaker,
) -> IdentityObservation:
    observation = (
        await session.execute(
            sa.select(IdentityObservation).where(
                IdentityObservation.source_entity_type == "speaker",
                IdentityObservation.source_entity_id == speaker.id,
                IdentityObservation.modality == ObservationModality.AUDIO_SPEAKER,
            )
        )
    ).scalar_one_or_none()
    if observation is not None:
        return observation

    identity_id = None
    if speaker.global_speaker_id is not None:
        global_speaker = await session.get(GlobalSpeaker, speaker.global_speaker_id)
        if global_speaker is not None:
            identity_id = (await ensure_global_identity(session, global_speaker)).id
    observation = IdentityObservation(
        identity_id=identity_id,
        project_id=speaker.project_id,
        media_file_id=speaker.media_file_id,
        modality=ObservationModality.AUDIO_SPEAKER,
        source_entity_type="speaker",
        source_entity_id=speaker.id,
        meta={"source_label": speaker.label},
    )
    session.add(observation)
    await session.flush()
    return observation


async def assign_speaker_identity(
    session: AsyncSession,
    speaker: Speaker,
    global_speaker: GlobalSpeaker | None,
    *,
    actor: str,
    source: MatchSource,
    score: float | None = None,
    confidence: float | None = None,
    threshold: float | None = None,
    model_id: str | None = None,
    model_version: str | None = None,
    reason: str = "",
) -> IdentityObservation:
    """Synchronize a legacy speaker link and append its canonical decision evidence."""
    observation = await speaker_observation(session, speaker)
    previous_identity_id = observation.identity_id
    next_identity = (
        await ensure_global_identity(session, global_speaker)
        if global_speaker is not None
        else None
    )
    next_identity_id = next_identity.id if next_identity is not None else None
    if previous_identity_id == next_identity_id:
        return observation

    observation.identity_id = next_identity_id
    if next_identity_id is not None:
        session.add(
            IdentityMatchAssertion(
                observation_id=observation.id,
                candidate_identity_id=next_identity_id,
                decision=MatchDecision.CONFIRMED,
                source=source,
                score=score,
                confidence=confidence,
                threshold=threshold,
                model_id=model_id,
                model_version=model_version,
                actor=actor,
                reason=reason,
            )
        )
    if previous_identity_id is not None:
        session.add(
            IdentityMatchAssertion(
                observation_id=observation.id,
                candidate_identity_id=previous_identity_id,
                decision=MatchDecision.REJECTED,
                source=source,
                actor=actor,
                reason=reason or "Speaker was detached or reassigned",
            )
        )
    await session.flush()
    return observation


async def merge_identities(
    session: AsyncSession,
    keep: Identity,
    absorb: Identity,
    *,
    actor: str = "system",
) -> IdentityOperation:
    """Move current canonical evidence while preserving the absorbed identity as history."""
    if keep.id == absorb.id:
        raise ValueError("cannot merge an identity into itself")
    if keep.status == IdentityStatus.MERGED or absorb.status == IdentityStatus.MERGED:
        raise ValueError("a merged identity cannot participate in another merge")
    observation_ids = list(
        (
            await session.execute(
                sa.select(IdentityObservation.id).where(
                    IdentityObservation.identity_id == absorb.id
                )
            )
        ).scalars()
    )
    reference_ids = list(
        (
            await session.execute(
                sa.select(IdentityReference.id).where(IdentityReference.identity_id == absorb.id)
            )
        ).scalars()
    )
    voice_profile_ids = list(
        (
            await session.execute(
                sa.select(VoiceProfile.id).where(VoiceProfile.identity_id == absorb.id)
            )
        ).scalars()
    )
    external_id_ids = list(
        (
            await session.execute(
                sa.select(IdentityExternalId.id).where(IdentityExternalId.identity_id == absorb.id)
            )
        ).scalars()
    )
    absorb_global = (
        await session.execute(
            sa.select(GlobalSpeaker).where(GlobalSpeaker.identity_id == absorb.id)
        )
    ).scalar_one_or_none()
    legacy_speaker_ids: list[uuid.UUID] = []
    legacy_voice_profile_ids: list[uuid.UUID] = []
    legacy_global: dict | None = None
    if absorb_global is not None:
        legacy_speaker_ids = list(
            (
                await session.execute(
                    sa.select(Speaker.id).where(Speaker.global_speaker_id == absorb_global.id)
                )
            ).scalars()
        )
        legacy_voice_profile_ids = list(
            (
                await session.execute(
                    sa.select(VoiceProfile.id).where(
                        VoiceProfile.global_speaker_id == absorb_global.id
                    )
                )
            ).scalars()
        )
        legacy_global = {
            "name": absorb_global.name,
            "notes": absorb_global.notes,
            "embedding_model_id": absorb_global.embedding_model_id,
        }
    operation = IdentityOperation(
        type=IdentityOperationType.MERGE,
        source_identity_id=absorb.id,
        target_identity_id=keep.id,
        actor=actor,
        snapshot={
            "observation_ids": [str(value) for value in observation_ids],
            "reference_ids": [str(value) for value in reference_ids],
            "voice_profile_ids": [str(value) for value in voice_profile_ids],
            "external_id_ids": [str(value) for value in external_id_ids],
            "legacy_speaker_ids": [str(value) for value in legacy_speaker_ids],
            "legacy_voice_profile_ids": [str(value) for value in legacy_voice_profile_ids],
            "legacy_global": legacy_global,
            "source_status": absorb.status.value,
            "source_display_name": absorb.display_name,
        },
    )
    session.add(operation)
    await _merge_legacy_audio_identity(session, keep, absorb)
    await session.execute(
        sa.update(IdentityObservation)
        .where(IdentityObservation.identity_id == absorb.id)
        .values(identity_id=keep.id)
    )
    await session.execute(
        sa.update(IdentityReference)
        .where(IdentityReference.identity_id == absorb.id)
        .values(identity_id=keep.id)
    )
    await session.execute(
        sa.update(VoiceProfile)
        .where(VoiceProfile.identity_id == absorb.id)
        .values(identity_id=keep.id)
    )
    await session.execute(
        sa.update(IdentityExternalId)
        .where(IdentityExternalId.identity_id == absorb.id)
        .values(identity_id=keep.id)
    )
    absorb.status = IdentityStatus.MERGED
    absorb.merged_into_id = keep.id
    await session.flush()
    return operation


async def _recompute_legacy_centroid(session: AsyncSession, global_speaker: GlobalSpeaker) -> None:
    rows = (
        (
            await session.execute(
                sa.select(SpeakerEmbedding).where(
                    SpeakerEmbedding.global_speaker_id == global_speaker.id
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        global_speaker.centroid = None
        global_speaker.sample_seconds = 0.0
        return
    centroid = np.mean(np.stack([np.asarray(row.vector, dtype=np.float32) for row in rows]), axis=0)
    norm = float(np.linalg.norm(centroid))
    global_speaker.centroid = (centroid / norm if norm > 0 else centroid).tolist()
    global_speaker.sample_seconds = float(sum(row.speech_seconds for row in rows))
    if global_speaker.embedding_model_id is None:
        global_speaker.embedding_model_id = rows[0].model_id


async def _merge_legacy_audio_identity(
    session: AsyncSession, keep: Identity, absorb: Identity
) -> None:
    absorb_global = (
        await session.execute(
            sa.select(GlobalSpeaker).where(GlobalSpeaker.identity_id == absorb.id)
        )
    ).scalar_one_or_none()
    if absorb_global is None:
        return
    keep_global = (
        await session.execute(sa.select(GlobalSpeaker).where(GlobalSpeaker.identity_id == keep.id))
    ).scalar_one_or_none()
    if keep_global is None:
        keep_global = await session.get(GlobalSpeaker, keep.id)
    if keep_global is None:
        keep_global = GlobalSpeaker(
            id=keep.id,
            name=keep.display_name,
            notes=keep.description,
            identity_id=keep.id,
            embedding_model_id=absorb_global.embedding_model_id,
        )
        session.add(keep_global)
        await session.flush()
    else:
        keep_global.identity_id = keep.id
    await session.execute(
        sa.update(Speaker)
        .where(Speaker.global_speaker_id == absorb_global.id)
        .values(global_speaker_id=keep_global.id)
    )
    await session.execute(
        sa.update(SpeakerEmbedding)
        .where(SpeakerEmbedding.global_speaker_id == absorb_global.id)
        .values(global_speaker_id=keep_global.id)
    )
    await session.execute(
        sa.update(VoiceProfile)
        .where(VoiceProfile.global_speaker_id == absorb_global.id)
        .values(global_speaker_id=keep_global.id)
    )
    await session.flush()
    await _recompute_legacy_centroid(session, keep_global)
    await session.delete(absorb_global)
    await session.flush()


def _snapshot_ids(operation: IdentityOperation, key: str) -> list[uuid.UUID]:
    values = operation.snapshot.get(key, []) if isinstance(operation.snapshot, dict) else []
    if not isinstance(values, list):
        return []
    result: list[uuid.UUID] = []
    for value in values:
        try:
            result.append(uuid.UUID(str(value)))
        except (TypeError, ValueError):
            continue
    return result


async def split_identity(
    session: AsyncSession,
    source: Identity,
    observation_ids: list[uuid.UUID],
    *,
    display_name: str,
    actor: str,
) -> tuple[Identity, IdentityOperation]:
    if source.status != IdentityStatus.ACTIVE:
        raise ValueError("only an active identity can be split")
    selected = list(dict.fromkeys(observation_ids))
    if not selected:
        raise ValueError("select at least one observation to split")
    rows = (
        (
            await session.execute(
                sa.select(IdentityObservation).where(IdentityObservation.id.in_(selected))
            )
        )
        .scalars()
        .all()
    )
    if len(rows) != len(selected) or any(row.identity_id != source.id for row in rows):
        raise ValueError("every selected observation must belong to the source identity")
    total = (
        await session.execute(
            sa.select(sa.func.count(IdentityObservation.id)).where(
                IdentityObservation.identity_id == source.id
            )
        )
    ).scalar_one()
    if total == len(selected):
        raise ValueError("a split must leave at least one observation on the source identity")
    display_name = display_name.strip()
    if not display_name:
        raise ValueError("split identity name cannot be blank")

    target = Identity(
        display_name=display_name,
        description=f"Split from {source.display_name}",
        scope=source.scope,
        tags=list(source.tags),
        meta={"split_from": str(source.id)},
    )
    session.add(target)
    await session.flush()
    session.add(
        IdentityAlias(
            identity_id=target.id,
            value=target.display_name,
            normalized_value=normalize_identity_name(target.display_name),
            kind="alias",
            source="split",
            is_primary=True,
        )
    )
    reference_ids = list(
        (
            await session.execute(
                sa.select(IdentityReference.id).where(
                    IdentityReference.observation_id.in_(selected)
                )
            )
        ).scalars()
    )
    selected_speaker_ids = [
        row.source_entity_id
        for row in rows
        if row.source_entity_type == "speaker" and row.source_entity_id is not None
    ]
    operation = IdentityOperation(
        type=IdentityOperationType.SPLIT,
        source_identity_id=source.id,
        target_identity_id=target.id,
        actor=actor,
        snapshot={
            "observation_ids": [str(value) for value in selected],
            "reference_ids": [str(value) for value in reference_ids],
            "legacy_speaker_ids": [str(value) for value in selected_speaker_ids],
            "target_display_name": target.display_name,
        },
    )
    session.add(operation)
    if selected_speaker_ids:
        source_global = (
            await session.execute(
                sa.select(GlobalSpeaker).where(GlobalSpeaker.identity_id == source.id)
            )
        ).scalar_one_or_none()
        target_global = GlobalSpeaker(
            id=target.id,
            name=target.display_name,
            notes=target.description,
            identity_id=target.id,
            embedding_model_id=(
                source_global.embedding_model_id if source_global is not None else None
            ),
        )
        session.add(target_global)
        await session.flush()
        await session.execute(
            sa.update(Speaker)
            .where(Speaker.id.in_(selected_speaker_ids))
            .values(global_speaker_id=target_global.id)
        )
        await session.execute(
            sa.update(SpeakerEmbedding)
            .where(SpeakerEmbedding.speaker_id.in_(selected_speaker_ids))
            .values(global_speaker_id=target_global.id)
        )
        await session.flush()
        await _recompute_legacy_centroid(session, target_global)
        if source_global is not None:
            await _recompute_legacy_centroid(session, source_global)
    await session.execute(
        sa.update(IdentityObservation)
        .where(IdentityObservation.id.in_(selected))
        .values(identity_id=target.id)
    )
    if reference_ids:
        await session.execute(
            sa.update(IdentityReference)
            .where(IdentityReference.id.in_(reference_ids))
            .values(identity_id=target.id)
        )
    await session.flush()
    return target, operation


async def reverse_operation(
    session: AsyncSession,
    operation: IdentityOperation,
    *,
    actor: str,
) -> None:
    if operation.status != IdentityOperationStatus.APPLIED:
        raise ValueError("identity operation is already reversed")
    source = await session.get(Identity, operation.source_identity_id)
    target = await session.get(Identity, operation.target_identity_id)
    if source is None or target is None:
        raise ValueError("identity operation references missing identities")
    observation_ids = _snapshot_ids(operation, "observation_ids")
    reference_ids = _snapshot_ids(operation, "reference_ids")
    voice_profile_ids = _snapshot_ids(operation, "voice_profile_ids")
    external_id_ids = _snapshot_ids(operation, "external_id_ids")
    selected_speaker_ids = _snapshot_ids(operation, "legacy_speaker_ids")
    legacy_voice_profile_ids = _snapshot_ids(operation, "legacy_voice_profile_ids")

    if operation.type == IdentityOperationType.MERGE:
        if source.status != IdentityStatus.MERGED or source.merged_into_id != target.id:
            raise ValueError("the merged identity state has changed and cannot be reversed")
        if observation_ids:
            await session.execute(
                sa.update(IdentityObservation)
                .where(
                    IdentityObservation.id.in_(observation_ids),
                    IdentityObservation.identity_id == target.id,
                )
                .values(identity_id=source.id)
            )
        if reference_ids:
            await session.execute(
                sa.update(IdentityReference)
                .where(
                    IdentityReference.id.in_(reference_ids),
                    IdentityReference.identity_id == target.id,
                )
                .values(identity_id=source.id)
            )
        if voice_profile_ids:
            await session.execute(
                sa.update(VoiceProfile)
                .where(
                    VoiceProfile.id.in_(voice_profile_ids),
                    VoiceProfile.identity_id == target.id,
                )
                .values(identity_id=source.id)
            )
        if external_id_ids:
            await session.execute(
                sa.update(IdentityExternalId)
                .where(
                    IdentityExternalId.id.in_(external_id_ids),
                    IdentityExternalId.identity_id == target.id,
                )
                .values(identity_id=source.id)
            )
        source.status = IdentityStatus(operation.snapshot.get("source_status", "active"))
        source.merged_into_id = None
        legacy_global = operation.snapshot.get("legacy_global")
        if isinstance(legacy_global, dict):
            target_global = (
                await session.execute(
                    sa.select(GlobalSpeaker).where(GlobalSpeaker.identity_id == target.id)
                )
            ).scalar_one_or_none()
            source_global = (
                await session.execute(
                    sa.select(GlobalSpeaker).where(GlobalSpeaker.identity_id == source.id)
                )
            ).scalar_one_or_none()
            if source_global is None:
                source_global = GlobalSpeaker(
                    id=source.id,
                    name=str(legacy_global.get("name") or source.display_name),
                    notes=str(legacy_global.get("notes") or ""),
                    identity_id=source.id,
                    embedding_model_id=legacy_global.get("embedding_model_id"),
                )
                session.add(source_global)
                await session.flush()
            if selected_speaker_ids:
                await session.execute(
                    sa.update(Speaker)
                    .where(Speaker.id.in_(selected_speaker_ids))
                    .values(global_speaker_id=source_global.id)
                )
                await session.execute(
                    sa.update(SpeakerEmbedding)
                    .where(SpeakerEmbedding.speaker_id.in_(selected_speaker_ids))
                    .values(global_speaker_id=source_global.id)
                )
            if legacy_voice_profile_ids:
                await session.execute(
                    sa.update(VoiceProfile)
                    .where(VoiceProfile.id.in_(legacy_voice_profile_ids))
                    .values(global_speaker_id=source_global.id)
                )
            await session.flush()
            await _recompute_legacy_centroid(session, source_global)
            if target_global is not None:
                await _recompute_legacy_centroid(session, target_global)
    else:
        current_target_observation_ids = set(
            (
                await session.execute(
                    sa.select(IdentityObservation.id).where(
                        IdentityObservation.identity_id == target.id
                    )
                )
            ).scalars()
        )
        if current_target_observation_ids - set(observation_ids):
            raise ValueError("the split identity has new observations and cannot be reversed")
        target_global = (
            await session.execute(
                sa.select(GlobalSpeaker).where(GlobalSpeaker.identity_id == target.id)
            )
        ).scalar_one_or_none()
        if target_global is not None:
            current_target_speaker_ids = set(
                (
                    await session.execute(
                        sa.select(Speaker.id).where(Speaker.global_speaker_id == target_global.id)
                    )
                ).scalars()
            )
            if current_target_speaker_ids - set(selected_speaker_ids):
                raise ValueError("the split identity has new speaker links and cannot be reversed")
            has_voice_profiles = (
                await session.execute(
                    sa.select(sa.func.count(VoiceProfile.id)).where(
                        VoiceProfile.global_speaker_id == target_global.id
                    )
                )
            ).scalar_one()
            if has_voice_profiles:
                raise ValueError("the split identity has voice profiles and cannot be reversed")
        if observation_ids:
            await session.execute(
                sa.update(IdentityObservation)
                .where(
                    IdentityObservation.id.in_(observation_ids),
                    IdentityObservation.identity_id == target.id,
                )
                .values(identity_id=source.id)
            )
        if reference_ids:
            await session.execute(
                sa.update(IdentityReference)
                .where(
                    IdentityReference.id.in_(reference_ids),
                    IdentityReference.identity_id == target.id,
                )
                .values(identity_id=source.id)
            )
        remaining = (
            await session.execute(
                sa.select(sa.func.count(IdentityObservation.id)).where(
                    IdentityObservation.identity_id == target.id
                )
            )
        ).scalar_one()
        if remaining == 0:
            target.status = IdentityStatus.ARCHIVED
        if selected_speaker_ids:
            source_global = (
                await session.execute(
                    sa.select(GlobalSpeaker).where(GlobalSpeaker.identity_id == source.id)
                )
            ).scalar_one_or_none()
            if source_global is not None:
                await session.execute(
                    sa.update(Speaker)
                    .where(Speaker.id.in_(selected_speaker_ids))
                    .values(global_speaker_id=source_global.id)
                )
                await session.execute(
                    sa.update(SpeakerEmbedding)
                    .where(SpeakerEmbedding.speaker_id.in_(selected_speaker_ids))
                    .values(global_speaker_id=source_global.id)
                )
                await session.flush()
                await _recompute_legacy_centroid(session, source_global)
            if target_global is not None:
                await session.delete(target_global)

    operation.status = IdentityOperationStatus.REVERSED
    operation.reversed_by = actor
    operation.reversed_at = datetime.now(UTC)
    await session.flush()


async def add_observation_embedding(
    session: AsyncSession,
    observation: IdentityObservation,
    *,
    model_id: str,
    model_version: str | None,
    vector: list[float],
    normalized: bool = False,
    meta: dict | None = None,
    evaluated_job_id: uuid.UUID | None = None,
    route_decision_id: uuid.UUID | None = None,
) -> IdentityObservationEmbedding:
    values = np.asarray(vector, dtype=np.float32)
    if values.ndim != 1 or values.size == 0 or not np.all(np.isfinite(values)):
        raise ValueError("embedding must be a finite, non-empty vector")
    norm = float(np.linalg.norm(values))
    if not normalized:
        if norm <= 0:
            raise ValueError("embedding norm must be positive")
        values = values / norm
        normalized = True
    caller_meta = {
        key: value
        for key, value in (meta or {}).items()
        if key not in {"provenance", "producer_job_id", "route_decision_id"}
    }
    embedding_meta = {
        **caller_meta,
        "provenance": (
            "evaluated_worker" if evaluated_job_id is not None else "manual_api"
        ),
    }
    if evaluated_job_id is not None:
        if route_decision_id is None:
            raise ValueError("evaluated worker embeddings require a route decision")
        embedding_meta.update(
            {
                "producer_job_id": str(evaluated_job_id),
                "route_decision_id": str(route_decision_id),
            }
        )
    embedding = IdentityObservationEmbedding(
        observation_id=observation.id,
        modality=observation.modality,
        model_id=model_id,
        model_version=model_version,
        dimension=int(values.size),
        vector=values.tolist(),
        normalized=normalized,
        meta=embedding_meta,
    )
    session.add(embedding)
    await session.flush()
    return embedding


async def candidate_identities(
    session: AsyncSession,
    observation_ids: list[uuid.UUID],
    *,
    exclude_identity_id: uuid.UUID | None = None,
    limit: int = 10,
    max_distance: float = 0.7,
) -> list[dict]:
    """Compare observation features only against confirmed, model-compatible references."""
    subject_embeddings = (
        (
            await session.execute(
                sa.select(IdentityObservationEmbedding).where(
                    IdentityObservationEmbedding.observation_id.in_(observation_ids)
                )
            )
        )
        .scalars()
        .all()
    )
    if not subject_embeddings:
        return []
    subject_observations = {
        observation.id: observation
        for observation in (
            (
                await session.execute(
                    sa.select(IdentityObservation).where(
                        IdentityObservation.id.in_(
                            [embedding.observation_id for embedding in subject_embeddings]
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
    }
    candidate_rows = (
        await session.execute(
            sa.select(
                IdentityObservationEmbedding,
                IdentityReference.identity_id,
                Identity.display_name,
                IdentityObservation,
            )
            .join(
                IdentityReference,
                IdentityReference.observation_id == IdentityObservationEmbedding.observation_id,
            )
            .join(Identity, Identity.id == IdentityReference.identity_id)
            .join(
                IdentityObservation,
                IdentityObservation.id == IdentityObservationEmbedding.observation_id,
            )
            .where(
                IdentityReference.status == IdentityReferenceStatus.ACTIVE,
                Identity.status == IdentityStatus.ACTIVE,
            )
        )
    ).all()
    negative_pairs = set(
        (
            await session.execute(
                sa.select(
                    IdentityMatchAssertion.subject_identity_id,
                    IdentityMatchAssertion.candidate_identity_id,
                ).where(
                    IdentityMatchAssertion.decision == MatchDecision.NOT_SAME,
                    IdentityMatchAssertion.subject_identity_id.is_not(None),
                )
            )
        ).all()
    )
    best: dict[uuid.UUID, dict] = {}
    visual_face_modalities = {
        ObservationModality.PHOTO_FACE,
        ObservationModality.VIDEO_FACE_TRACK,
    }
    for subject in subject_embeddings:
        subject_observation = subject_observations.get(subject.observation_id)
        if subject_observation is None:
            continue
        subject_vector = np.asarray(subject.vector, dtype=np.float32)
        for candidate, identity_id, display_name, reference_observation in candidate_rows:
            if exclude_identity_id is not None and identity_id == exclude_identity_id:
                continue
            if exclude_identity_id is not None and (
                (exclude_identity_id, identity_id) in negative_pairs
                or (identity_id, exclude_identity_id) in negative_pairs
            ):
                continue
            modalities_compatible = (
                candidate.modality == subject.modality
                or {
                    candidate.modality,
                    subject.modality,
                }
                <= visual_face_modalities
            )
            if (
                candidate.model_id != subject.model_id
                or candidate.model_version != subject.model_version
                or candidate.dimension != subject.dimension
                or not modalities_compatible
            ):
                continue
            candidate_vector = np.asarray(candidate.vector, dtype=np.float32)
            distance = float(
                1.0
                - np.dot(subject_vector, candidate_vector)
                / (
                    float(np.linalg.norm(subject_vector)) * float(np.linalg.norm(candidate_vector))
                    + 1e-12
                )
            )
            if distance > max_distance:
                continue
            current = best.get(identity_id)
            if current is None or distance < current["distance"]:
                best[identity_id] = {
                    "identity_id": identity_id,
                    "display_name": display_name,
                    "distance": distance,
                    "confidence": max(0.0, min(1.0, 1.0 - distance)),
                    "model_id": subject.model_id,
                    "model_version": subject.model_version,
                    "modality": subject.modality.value,
                    "subject_observation_id": subject_observation.id,
                    "subject_asset_id": subject_observation.asset_id,
                    "subject_media_file_id": subject_observation.media_file_id,
                    "subject_start_ms": subject_observation.start_ms,
                    "subject_end_ms": subject_observation.end_ms,
                    "reference_observation_id": reference_observation.id,
                    "reference_asset_id": reference_observation.asset_id,
                    "reference_media_file_id": reference_observation.media_file_id,
                    "reference_start_ms": reference_observation.start_ms,
                    "reference_end_ms": reference_observation.end_ms,
                    "reference_quality_score": reference_observation.quality_score,
                }
    return sorted(best.values(), key=lambda row: (row["distance"], row["display_name"]))[:limit]


async def identity_quality(session: AsyncSession, identity_id: uuid.UUID) -> dict:
    observations = (
        await session.execute(
            sa.select(
                IdentityObservation.modality,
                IdentityObservation.project_id,
                IdentityObservation.quality_score,
                IdentityObservation.updated_at,
            ).where(IdentityObservation.identity_id == identity_id)
        )
    ).all()
    reference_count = (
        await session.execute(
            sa.select(sa.func.count(IdentityReference.id)).where(
                IdentityReference.identity_id == identity_id,
                IdentityReference.status == IdentityReferenceStatus.ACTIVE,
            )
        )
    ).scalar_one()
    confidences = list(
        (
            await session.execute(
                sa.select(IdentityMatchAssertion.confidence).where(
                    IdentityMatchAssertion.candidate_identity_id == identity_id,
                    IdentityMatchAssertion.decision == MatchDecision.CONFIRMED,
                    IdentityMatchAssertion.confidence.is_not(None),
                )
            )
        ).scalars()
    )
    modalities = sorted({row.modality.value for row in observations})
    project_count = len({row.project_id for row in observations if row.project_id is not None})
    quality_scores = [row.quality_score for row in observations if row.quality_score is not None]
    observation_count = len(observations)
    if reference_count >= 2 and len(modalities) >= 2 and observation_count >= 5:
        grade = "strong"
    elif reference_count >= 2 and observation_count >= 3:
        grade = "good"
    elif observation_count:
        grade = "limited"
    else:
        grade = "insufficient"
    return {
        "grade": grade,
        "observation_count": observation_count,
        "reference_count": int(reference_count),
        "modalities": modalities,
        "project_count": project_count,
        "average_quality": (
            float(sum(quality_scores) / len(quality_scores)) if quality_scores else None
        ),
        "average_confirmation_confidence": (
            float(sum(confidences) / len(confidences)) if confidences else None
        ),
        "last_observed_at": (max(row.updated_at for row in observations) if observations else None),
    }


async def sync_global_identity_text(
    session: AsyncSession,
    global_speaker: GlobalSpeaker,
) -> Identity:
    identity = await ensure_global_identity(session, global_speaker)
    identity.display_name = global_speaker.name
    identity.description = global_speaker.notes
    await session.flush()
    return identity


async def create_voice_reference(
    session: AsyncSession,
    profile: VoiceProfile,
    *,
    actor: str,
) -> IdentityObservation:
    """Create the canonical voice-reference evidence for a newly created profile."""
    existing = (
        await session.execute(
            sa.select(IdentityObservation).where(
                IdentityObservation.source_entity_type == "voice_profile",
                IdentityObservation.source_entity_id == profile.id,
                IdentityObservation.modality == ObservationModality.VOICE_REFERENCE,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    identity = await ensure_voice_identity(session, profile)
    observation = IdentityObservation(
        identity_id=identity.id,
        modality=ObservationModality.VOICE_REFERENCE,
        source_entity_type="voice_profile",
        source_entity_id=profile.id,
        meta={"profile_name": profile.name},
    )
    session.add(observation)
    await session.flush()
    session.add(
        IdentityReference(
            identity_id=identity.id,
            observation_id=observation.id,
            modality=ObservationModality.VOICE_REFERENCE,
            confirmed_by=actor,
            confirmed_at=datetime.now(UTC),
            note="Voice profile reference",
        )
    )
    await session.flush()
    return observation
