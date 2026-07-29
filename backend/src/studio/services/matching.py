"""Global speaker matching — V2's algorithm, DB-backed (PLAN.md §5.3).

1. Embed each (media, speaker) from its current-revision spans (only new/stale).
2. Match against existing global-speaker centroids (pgvector cosine distance).
3. Average-linkage cluster the unmatched into new global speakers.
4. Recompute affected centroids.

Staleness is revision-based (create_revision marks embeddings stale), not mtime-based.
"""

import asyncio
import uuid
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import (
    GlobalSpeaker,
    MatchSource,
    MediaFile,
    RouteDecision,
    SegmentRevision,
    Speaker,
    SpeakerEmbedding,
)
from studio.engines.base import EmbeddingEngine, Secrets
from studio.services import identities as identities_svc
from studio.services import overlap_diarization
from studio.services import segments as segments_svc

DEFAULT_DISTANCE_THRESHOLD = 0.35  # cosine distance; recalibrate per embedding model


@dataclass
class _PendingEmbedding:
    media_file_id: uuid.UUID
    speaker_id: uuid.UUID
    proxy_path: Path
    spans_ms: list[tuple[int, int]]
    speech_seconds: float
    vector: np.ndarray | None = None


def _cosine_distance(a: np.ndarray, b: np.ndarray) -> float:
    return float(1.0 - np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))


def _proxy_duration_ms(path: Path) -> int:
    """Return the conservative whole-millisecond duration from actual WAV frames."""
    info = sf.info(str(path))
    if info.samplerate <= 0:
        raise ValueError(f"invalid sample rate for proxy audio {path}")
    # Floor rather than round so an end boundary can never extend past the file.
    return max(0, int(info.frames) * 1000 // int(info.samplerate))


def _clamp_spans(spans_ms: list[tuple[int, int]], duration_ms: int) -> list[tuple[int, int]]:
    """Clamp database segment times to the decoded proxy's real frame bounds."""
    clamped: list[tuple[int, int]] = []
    for start_ms, end_ms in spans_ms:
        start = min(max(0, start_ms), duration_ms)
        end = min(max(0, end_ms), duration_ms)
        if end > start:
            clamped.append((start, end))
    return clamped


def cluster_average_linkage(vectors: list[np.ndarray], threshold: float) -> list[int]:
    """Small-n average-linkage agglomerative clustering by cosine distance."""
    n = len(vectors)
    clusters: list[list[int]] = [[i] for i in range(n)]
    while len(clusters) > 1:
        best: tuple[float, int, int] | None = None
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                dist = float(
                    np.mean(
                        [
                            _cosine_distance(vectors[a], vectors[b])
                            for a in clusters[i]
                            for b in clusters[j]
                        ]
                    )
                )
                if best is None or dist < best[0]:
                    best = (dist, i, j)
        if best is None or best[0] > threshold:
            break
        _, i, j = best
        clusters[i].extend(clusters[j])
        del clusters[j]
    labels = [0] * n
    for ci, members in enumerate(clusters):
        for m in members:
            labels[m] = ci
    return labels


async def collect_pending(
    session: AsyncSession,
    project_id: uuid.UUID,
    model_id: str,
    model_version: str,
    evaluation_run_id: uuid.UUID | None,
    proxy_path_for: dict[uuid.UUID | tuple[uuid.UUID, int], Path],
) -> list[_PendingEmbedding]:
    """(media, speaker) pairs from current revisions that need (re)embedding."""
    media_files = (
        (await session.execute(sa.select(MediaFile).where(MediaFile.project_id == project_id)))
        .scalars()
        .all()
    )
    fresh: set[tuple[uuid.UUID, uuid.UUID]] = set()
    if evaluation_run_id is None:
        fresh_query = sa.select(SpeakerEmbedding).where(
            SpeakerEmbedding.media_file_id.in_([m.id for m in media_files]),
            SpeakerEmbedding.model_id == model_id,
            SpeakerEmbedding.model_version == model_version,
            SpeakerEmbedding.stale.is_(False),
        )
    else:
        fresh_query = (
            sa.select(SpeakerEmbedding)
            .join(
                RouteDecision,
                RouteDecision.id == SpeakerEmbedding.route_decision_id,
            )
            .where(
                SpeakerEmbedding.media_file_id.in_([m.id for m in media_files]),
                SpeakerEmbedding.model_id == model_id,
                SpeakerEmbedding.model_version == model_version,
                SpeakerEmbedding.producer_job_id.is_not(None),
                SpeakerEmbedding.stale.is_(False),
                RouteDecision.project_id == project_id,
                RouteDecision.capability == "embedding",
                RouteDecision.evaluation_run_id == evaluation_run_id,
            )
        )
    rows = (await session.execute(fresh_query)).scalars()
    for row in rows:
        fresh.add((row.media_file_id, row.speaker_id))

    pending: list[_PendingEmbedding] = []
    for media in media_files:
        if media.current_revision_id is None or media.id not in proxy_path_for:
            continue
        revision = await session.get(SegmentRevision, media.current_revision_id)
        if revision is None or not revision.has_diarization:
            continue
        segs = await segments_svc.current_segments(session, media)
        unsafe = overlap_diarization.unsafe_speaker_audio_indexes(segs)
        by_speaker: dict[
            uuid.UUID,
            tuple[int | None, list[tuple[int, int]]],
        ] = {}
        for index, seg in enumerate(segs):
            if seg.speaker_id is not None and index not in unsafe:
                channel_index, spans = by_speaker.setdefault(
                    seg.speaker_id,
                    (seg.channel_index, []),
                )
                if channel_index != seg.channel_index:
                    channel_index = None
                    by_speaker[seg.speaker_id] = (channel_index, spans)
                spans.append((seg.start_ms, seg.end_ms))
        for speaker_id, (channel_index, spans) in by_speaker.items():
            if (media.id, speaker_id) in fresh:
                continue
            proxy_path = (
                proxy_path_for.get((media.id, channel_index))
                if channel_index is not None
                else None
            ) or proxy_path_for.get(media.id)
            if proxy_path is None:
                continue
            proxy_duration_ms = _proxy_duration_ms(proxy_path)
            spans = _clamp_spans(spans, proxy_duration_ms)
            if not spans:
                continue
            pending.append(
                _PendingEmbedding(
                    media_file_id=media.id,
                    speaker_id=speaker_id,
                    proxy_path=proxy_path,
                    spans_ms=spans,
                    speech_seconds=sum(e - s for s, e in spans) / 1000.0,
                )
            )
    return pending


async def run_matching(
    session: AsyncSession,
    project_id: uuid.UUID,
    engine: EmbeddingEngine,
    secrets: Secrets,
    proxy_path_for: dict[uuid.UUID | tuple[uuid.UUID, int], Path],
    params: dict,
    *,
    producer_job_id: uuid.UUID | None = None,
    route_decision_id: uuid.UUID | None = None,
    evaluation_run_id: uuid.UUID | None = None,
    progress=None,
) -> dict:
    threshold = float(params.get("distance_threshold", DEFAULT_DISTANCE_THRESHOLD))
    model_id = engine.id

    pending = await collect_pending(
        session,
        project_id,
        model_id,
        engine.version,
        evaluation_run_id,
        proxy_path_for,
    )
    if not pending:
        return {"embedded": 0, "matched": 0, "new_global_speakers": 0}

    for i, item in enumerate(pending):
        if progress:
            await progress(0.1 + 0.6 * i / len(pending), f"embedding {i + 1}/{len(pending)}")
        item.vector = await asyncio.to_thread(
            engine.embed_spans, item.proxy_path, item.spans_ms, params, secrets
        )
    pending = [p for p in pending if p.vector is not None]

    # Replace stale/old rows for these pairs.
    for item in pending:
        await session.execute(
            sa.delete(SpeakerEmbedding).where(
                SpeakerEmbedding.media_file_id == item.media_file_id,
                SpeakerEmbedding.speaker_id == item.speaker_id,
                SpeakerEmbedding.model_id == model_id,
            )
        )

    globals_ = (
        (
            await session.execute(
                sa.select(GlobalSpeaker).where(GlobalSpeaker.embedding_model_id == model_id)
            )
        )
        .scalars()
        .all()
    )

    matched = 0
    unassigned: list[_PendingEmbedding] = []
    assignments: dict[int, uuid.UUID] = {}
    for idx, item in enumerate(pending):
        best_id, best_dist = None, threshold
        for g in globals_:
            if g.centroid is None:
                continue
            assert item.vector is not None
            dist = _cosine_distance(item.vector, np.asarray(g.centroid, dtype=np.float32))
            if dist <= best_dist:
                best_id, best_dist = g.id, dist
        if best_id is not None:
            assignments[idx] = best_id
            matched += 1
        else:
            unassigned.append(item)

    new_globals = 0
    if unassigned:
        vectors = []
        for item in unassigned:
            assert item.vector is not None
            vectors.append(item.vector)
        labels = cluster_average_linkage(vectors, threshold)
        existing_count = (
            await session.execute(sa.select(sa.func.count()).select_from(GlobalSpeaker))
        ).scalar_one()
        cluster_to_global: dict[int, uuid.UUID] = {}
        for label in sorted(set(labels)):
            members = [p for p, cl in zip(unassigned, labels, strict=False) if cl == label]
            member_vectors = []
            for member in members:
                assert member.vector is not None
                member_vectors.append(member.vector)
            centroid = np.mean(np.stack(member_vectors), axis=0)
            norm = np.linalg.norm(centroid)
            centroid = centroid / norm if norm > 0 else centroid
            g = GlobalSpeaker(
                name=f"speaker_{existing_count + new_globals + 1}",
                centroid=centroid.tolist(),
                embedding_model_id=model_id,
            )
            session.add(g)
            await session.flush()
            await identities_svc.ensure_global_identity(session, g)
            cluster_to_global[label] = g.id
            new_globals += 1
        for p, label in zip(unassigned, labels, strict=False):
            assignments[pending.index(p)] = cluster_to_global[label]

    touched_globals: set[uuid.UUID] = set()
    for idx, item in enumerate(pending):
        global_id = assignments.get(idx)
        assert item.vector is not None
        session.add(
            SpeakerEmbedding(
                speaker_id=item.speaker_id,
                media_file_id=item.media_file_id,
                global_speaker_id=global_id,
                vector=item.vector.tolist(),
                model_id=model_id,
                model_version=engine.version,
                producer_job_id=producer_job_id,
                route_decision_id=route_decision_id,
                speech_seconds=item.speech_seconds,
                stale=False,
            )
        )
        if global_id is not None:
            touched_globals.add(global_id)
            speaker = await session.get(Speaker, item.speaker_id)
            if speaker is not None:
                global_speaker = await session.get(GlobalSpeaker, global_id)
                if global_speaker is not None:
                    await identities_svc.assign_speaker_identity(
                        session,
                        speaker,
                        global_speaker,
                        actor=f"engine:{model_id}",
                        source=MatchSource.AUTOMATIC,
                        threshold=threshold,
                        model_id=model_id,
                        reason="Automatic speaker embedding match",
                    )
                speaker.global_speaker_id = global_id
    await session.flush()

    # Recompute centroids of affected global speakers from all member embeddings.
    for gid in touched_globals:
        rows = (
            (
                await session.execute(
                    sa.select(SpeakerEmbedding).where(
                        SpeakerEmbedding.global_speaker_id == gid,
                        SpeakerEmbedding.model_id == model_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            continue
        centroid = np.mean(np.stack([np.asarray(r.vector, dtype=np.float32) for r in rows]), axis=0)
        norm = np.linalg.norm(centroid)
        global_speaker = await session.get(GlobalSpeaker, gid)
        if global_speaker is None:
            continue
        global_speaker.centroid = (centroid / norm if norm > 0 else centroid).tolist()
        global_speaker.sample_seconds = float(sum(r.speech_seconds for r in rows))

    await session.flush()
    return {"embedded": len(pending), "matched": matched, "new_global_speakers": new_globals}
