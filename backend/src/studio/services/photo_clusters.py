"""Deterministic, model-versioned grouping for unassigned photo-face observations."""

import math
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import (
    AuditEvent,
    IdentityObservation,
    IdentityObservationEmbedding,
    ObservationModality,
    ObservationStatus,
)


def _cosine_distance(left: list[float], right: list[float]) -> float:
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        return 2.0
    similarity = sum(a * b for a, b in zip(left, right, strict=True)) / (left_norm * right_norm)
    return max(0.0, min(2.0, 1.0 - similarity))


def _normalized_centroid(vectors: list[list[float]]) -> list[float]:
    dimension = len(vectors[0])
    centroid = [
        sum(vector[index] for vector in vectors) / len(vectors) for index in range(dimension)
    ]
    norm = math.sqrt(sum(value * value for value in centroid))
    return [value / norm for value in centroid] if norm else centroid


async def rebuild_unknown_face_clusters(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    model_id: str,
    model_version: str | None,
    threshold: float,
    actor: str,
) -> list[dict]:
    """Rebuild connected components for compatible, currently unassigned embeddings."""
    rows = (
        await session.execute(
            sa.select(IdentityObservation, IdentityObservationEmbedding)
            .join(
                IdentityObservationEmbedding,
                IdentityObservationEmbedding.observation_id == IdentityObservation.id,
            )
            .where(
                IdentityObservation.project_id == project_id,
                IdentityObservation.modality == ObservationModality.PHOTO_FACE,
                IdentityObservation.status == ObservationStatus.ACTIVE,
                IdentityObservation.identity_id.is_(None),
                IdentityObservationEmbedding.model_id == model_id,
                IdentityObservationEmbedding.model_version == model_version,
            )
            .order_by(IdentityObservation.id)
        )
    ).all()
    if not rows:
        return []
    observations = [row[0] for row in rows]
    vectors = [[float(value) for value in row[1].vector] for row in rows]
    dimensions = {len(vector) for vector in vectors}
    if len(dimensions) != 1:
        raise ValueError("face clustering requires one embedding dimension per model release")

    parents = list(range(len(rows)))

    def find(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parents[max(left_root, right_root)] = min(left_root, right_root)

    for left in range(len(rows)):
        for right in range(left + 1, len(rows)):
            if _cosine_distance(vectors[left], vectors[right]) <= threshold:
                union(left, right)

    components: dict[int, list[int]] = {}
    for index in range(len(rows)):
        components.setdefault(find(index), []).append(index)

    generated_at = datetime.now(UTC).isoformat()
    summaries: list[dict] = []
    for indexes in components.values():
        member_ids = sorted(str(observations[index].id) for index in indexes)
        cluster_id = uuid.uuid5(
            uuid.NAMESPACE_URL,
            "|".join(
                [
                    "identity-media-studio",
                    "photo-face-cluster-v1",
                    str(project_id),
                    model_id,
                    model_version or "",
                    *member_ids,
                ]
            ),
        )
        centroid = _normalized_centroid([vectors[index] for index in indexes])
        distances = {index: _cosine_distance(vectors[index], centroid) for index in indexes}
        representative_index = min(
            indexes,
            key=lambda index: (
                distances[index],
                -(observations[index].quality_score or 0.0),
                str(observations[index].id),
            ),
        )
        representative_id = observations[representative_index].id
        for index in indexes:
            observation = observations[index]
            observation.meta = {
                **(observation.meta or {}),
                "face_cluster": {
                    "id": str(cluster_id),
                    "member_count": len(indexes),
                    "representative_observation_id": str(representative_id),
                    "distance_to_centroid": round(distances[index], 8),
                    "model_id": model_id,
                    "model_version": model_version,
                    "threshold": threshold,
                    "algorithm": "cosine-connected-components-v1",
                    "generated_at": generated_at,
                },
            }
        summaries.append(
            {
                "id": str(cluster_id),
                "member_count": len(indexes),
                "representative_observation_id": str(representative_id),
            }
        )
    session.add(
        AuditEvent(
            actor=actor,
            action="unknown_photo_faces_clustered",
            entity_type="project",
            entity_id=str(project_id),
            details={
                "model_id": model_id,
                "model_version": model_version,
                "threshold": threshold,
                "observation_count": len(observations),
                "cluster_count": len(summaries),
            },
        )
    )
    await session.flush()
    return summaries
