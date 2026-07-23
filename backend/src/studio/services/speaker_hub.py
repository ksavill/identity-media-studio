"""Speaker Hub operations (PLAN.md §6.2): appearances, merge, split, and
promote-to-voice-profile — the V2 manage_embeddings workflows, DB-backed."""

import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    ConsentType,
    GlobalSpeaker,
    MediaFile,
    Project,
    Segment,
    Speaker,
    SpeakerEmbedding,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.media import dsp, ffmpeg
from studio.services import assets as assets_svc
from studio.storage import Storage

REFERENCE_TARGET_SECONDS = 30.0
REFERENCE_MAX_SECONDS = 60.0
REFERENCE_MIN_SECONDS = 6.0
MIN_SEGMENT_SECONDS = 1.5


async def appearances(session: AsyncSession, global_id: uuid.UUID) -> list[dict]:
    """Where does this global speaker appear? Per (project, media): segment count +
    speech time, computed from each media file's CURRENT revision."""
    stmt = (
        sa.select(
            MediaFile.id.label("media_file_id"),
            MediaFile.display_name,
            Project.id.label("project_id"),
            Project.name.label("project_name"),
            Speaker.id.label("speaker_id"),
            Speaker.label,
            sa.func.count(Segment.id).label("segments"),
            sa.func.sum(Segment.end_ms - Segment.start_ms).label("speech_ms"),
        )
        .join(Project, Project.id == Speaker.project_id)
        .join(MediaFile, MediaFile.id == Speaker.media_file_id)
        .join(
            Segment,
            sa.and_(
                Segment.revision_id == MediaFile.current_revision_id,
                Segment.speaker_id == Speaker.id,
            ),
        )
        .where(Speaker.global_speaker_id == global_id)
        .group_by(
            MediaFile.id, MediaFile.display_name, Project.id, Project.name, Speaker.id, Speaker.label
        )
        .order_by(sa.desc("speech_ms"))
    )
    rows = (await session.execute(stmt)).all()
    return [
        {
            "media_file_id": str(r.media_file_id),
            "media_name": r.display_name,
            "project_id": str(r.project_id),
            "project_name": r.project_name,
            "speaker_id": str(r.speaker_id),
            "speaker_label": r.label,
            "segments": int(r.segments),
            "speech_ms": int(r.speech_ms or 0),
        }
        for r in rows
    ]


MAX_SAMPLE_MS = 12_000


async def registry_summary(session: AsyncSession) -> list[dict]:
    """Every global speaker with evidence stats, a display color and linked profiles."""
    speakers = (
        (await session.execute(sa.select(GlobalSpeaker).order_by(GlobalSpeaker.name)))
        .scalars()
        .all()
    )

    stats_rows = (
        await session.execute(
            sa.select(
                Speaker.global_speaker_id.label("gid"),
                sa.func.count(sa.distinct(MediaFile.id)).label("file_count"),
                sa.func.count(sa.distinct(Speaker.project_id)).label("project_count"),
                sa.func.count(Segment.id).label("segment_count"),
                sa.func.sum(Segment.end_ms - Segment.start_ms).label("speech_ms"),
            )
            .join(MediaFile, MediaFile.id == Speaker.media_file_id)
            .join(
                Segment,
                sa.and_(
                    Segment.revision_id == MediaFile.current_revision_id,
                    Segment.speaker_id == Speaker.id,
                ),
            )
            .where(Speaker.global_speaker_id.is_not(None))
            .group_by(Speaker.global_speaker_id)
        )
    ).all()
    stats = {r.gid: r for r in stats_rows}

    color_rows = (
        await session.execute(
            sa.select(Speaker.global_speaker_id, sa.func.min(Speaker.color))
            .where(Speaker.global_speaker_id.is_not(None), Speaker.color.is_not(None))
            .group_by(Speaker.global_speaker_id)
        )
    ).all()
    colors = dict(color_rows)

    profiles_by_gid: dict[uuid.UUID, list[VoiceProfile]] = {}
    profile_rows = (
        (
            await session.execute(
                sa.select(VoiceProfile)
                .where(VoiceProfile.global_speaker_id.is_not(None))
                .order_by(VoiceProfile.created_at)
            )
        )
        .scalars()
        .all()
    )
    for p in profile_rows:
        profiles_by_gid.setdefault(p.global_speaker_id, []).append(p)

    out: list[dict] = []
    for g in speakers:
        s = stats.get(g.id)
        out.append(
            {
                "id": g.id,
                "name": g.name,
                "notes": g.notes,
                "embedding_model_id": g.embedding_model_id,
                "sample_seconds": g.sample_seconds,
                "color": colors.get(g.id),
                "file_count": int(s.file_count) if s else 0,
                "project_count": int(s.project_count) if s else 0,
                "segment_count": int(s.segment_count) if s else 0,
                "speech_ms": int(s.speech_ms or 0) if s else 0,
                "voice_profiles": [
                    {"id": p.id, "name": p.name, "status": p.status, "engine_id": p.engine_id}
                    for p in profiles_by_gid.get(g.id, [])
                ],
            }
        )
    return out


def _sample_from_row(row) -> dict:
    media_id, media_name, start_ms, end_ms, label = row
    return {
        "media_file_id": media_id,
        "start_ms": start_ms,
        "end_ms": min(end_ms, start_ms + MAX_SAMPLE_MS),
        "speaker_label": label,
        "media_name": media_name,
    }


async def best_sample_for_global(session: AsyncSession, global_id: uuid.UUID) -> dict | None:
    """Longest current-revision segment for this identity — audition evidence."""
    row = (
        await session.execute(
            sa.select(
                MediaFile.id, MediaFile.display_name, Segment.start_ms, Segment.end_ms, Speaker.label
            )
            .join(Speaker, Speaker.id == Segment.speaker_id)
            .join(MediaFile, MediaFile.current_revision_id == Segment.revision_id)
            .where(Speaker.global_speaker_id == global_id)
            .order_by(sa.desc(Segment.end_ms - Segment.start_ms))
            .limit(1)
        )
    ).first()
    return _sample_from_row(row) if row else None


async def best_sample_for_speaker(
    session: AsyncSession,
    speaker_id: uuid.UUID,
    media_file_id: uuid.UUID | None = None,
) -> dict | None:
    """Longest current-revision segment for a file-local speaker.

    When ``media_file_id`` is supplied, keep the audition within that specific
    appearance instead of selecting evidence from another file in the project.
    """
    stmt = (
        sa.select(
            MediaFile.id, MediaFile.display_name, Segment.start_ms, Segment.end_ms, Speaker.label
        )
        .join(Speaker, Speaker.id == Segment.speaker_id)
        .join(MediaFile, MediaFile.current_revision_id == Segment.revision_id)
        .where(Segment.speaker_id == speaker_id)
    )
    if media_file_id is not None:
        stmt = stmt.where(MediaFile.id == media_file_id)
    row = (
        await session.execute(
            stmt.order_by(sa.desc(Segment.end_ms - Segment.start_ms)).limit(1)
        )
    ).first()
    return _sample_from_row(row) if row else None


async def similar_global_speakers(
    session: AsyncSession, global_id: uuid.UUID, limit: int = 5, max_distance: float = 0.6
) -> list[dict]:
    """Nearest identities by centroid cosine distance — merge candidates."""
    g = await session.get(GlobalSpeaker, global_id)
    if g is None:
        raise KeyError("global speaker not found")
    if g.centroid is None:
        return []
    rows = (
        await session.execute(
            sa.select(
                GlobalSpeaker.id,
                GlobalSpeaker.name,
                GlobalSpeaker.sample_seconds,
                GlobalSpeaker.centroid.cosine_distance(g.centroid).label("distance"),
            )
            .where(
                GlobalSpeaker.id != global_id,
                GlobalSpeaker.centroid.is_not(None),
                GlobalSpeaker.embedding_model_id == g.embedding_model_id,
            )
            .order_by(sa.asc("distance"))
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": r.id,
            "name": r.name,
            "sample_seconds": r.sample_seconds,
            "distance": float(r.distance),
        }
        for r in rows
        if float(r.distance) <= max_distance
    ]


async def _adopt_model_id(session: AsyncSession, global_speaker: GlobalSpeaker) -> None:
    if global_speaker.embedding_model_id is not None:
        return
    model_id = (
        await session.execute(
            sa.select(SpeakerEmbedding.model_id)
            .where(SpeakerEmbedding.global_speaker_id == global_speaker.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if model_id is not None:
        global_speaker.embedding_model_id = model_id


async def link_speaker(
    session: AsyncSession,
    speaker_id: uuid.UUID,
    global_id: uuid.UUID | None,
    actor: str = "local",
) -> Speaker:
    """Manually attach (or detach) a file-local speaker to a global identity,
    keeping embeddings and centroids consistent — no batch matcher required."""
    speaker = await session.get(Speaker, speaker_id)
    if speaker is None:
        raise KeyError("speaker not found")
    target = None
    if global_id is not None:
        target = await session.get(GlobalSpeaker, global_id)
        if target is None:
            raise KeyError("global speaker not found")

    previous_id = speaker.global_speaker_id
    if previous_id == global_id:
        return speaker

    speaker.global_speaker_id = global_id
    await session.execute(
        sa.update(SpeakerEmbedding)
        .where(SpeakerEmbedding.speaker_id == speaker_id)
        .values(global_speaker_id=global_id)
    )
    await session.flush()
    if target is not None:
        await _recompute_centroid(session, target)
        await _adopt_model_id(session, target)
    if previous_id is not None:
        previous = await session.get(GlobalSpeaker, previous_id)
        if previous is not None:
            await _recompute_centroid(session, previous)
    session.add(
        AuditEvent(
            actor=actor,
            action="speaker_linked" if global_id else "speaker_unlinked",
            entity_type="speaker",
            entity_id=str(speaker_id),
            details={"global_speaker_id": str(global_id) if global_id else None,
                     "previous_global_speaker_id": str(previous_id) if previous_id else None},
        )
    )
    await session.flush()
    return speaker


async def promote_speaker_to_global(
    session: AsyncSession,
    speaker_id: uuid.UUID,
    name: str | None = None,
    actor: str = "local",
) -> GlobalSpeaker:
    """Create a fresh global identity from a single file-local speaker."""
    speaker = await session.get(Speaker, speaker_id)
    if speaker is None:
        raise KeyError("speaker not found")
    fresh = GlobalSpeaker(name=(name or speaker.label).strip() or speaker.label)
    session.add(fresh)
    await session.flush()
    await link_speaker(session, speaker_id, fresh.id, actor=actor)
    session.add(
        AuditEvent(
            actor=actor,
            action="global_speaker_created_from_speaker",
            entity_type="global_speaker",
            entity_id=str(fresh.id),
            details={"speaker_id": str(speaker_id)},
        )
    )
    await session.flush()
    return fresh


async def project_speaker_stats(session: AsyncSession, project_id: uuid.UUID) -> list[dict]:
    """Per-speaker evidence within one project: segments, speech time, files."""
    rows = (
        await session.execute(
            sa.select(
                Speaker.id.label("speaker_id"),
                sa.func.count(Segment.id).label("segment_count"),
                sa.func.sum(Segment.end_ms - Segment.start_ms).label("speech_ms"),
                sa.func.count(sa.distinct(MediaFile.id)).label("file_count"),
            )
            .join(MediaFile, MediaFile.id == Speaker.media_file_id)
            .join(
                Segment,
                sa.and_(
                    Segment.revision_id == MediaFile.current_revision_id,
                    Segment.speaker_id == Speaker.id,
                ),
            )
            .where(Speaker.project_id == project_id)
            .group_by(Speaker.id)
        )
    ).all()
    return [
        {
            "speaker_id": r.speaker_id,
            "segment_count": int(r.segment_count),
            "speech_ms": int(r.speech_ms or 0),
            "file_count": int(r.file_count),
        }
        for r in rows
    ]


async def speaker_segments(session: AsyncSession, speaker_id: uuid.UUID) -> list[dict]:
    """List this file-local speaker's current-revision segments."""
    rows = (
        await session.execute(
            sa.select(
                Segment.id,
                MediaFile.id.label("media_file_id"),
                MediaFile.display_name.label("media_name"),
                Segment.start_ms,
                Segment.end_ms,
                Segment.text,
                Segment.confidence,
            )
            .join(MediaFile, MediaFile.current_revision_id == Segment.revision_id)
            .where(Segment.speaker_id == speaker_id)
            .order_by(MediaFile.display_name, Segment.start_ms, Segment.id)
        )
    ).all()
    return [
        {
            "id": row.id,
            "media_file_id": row.media_file_id,
            "media_name": row.media_name,
            "start_ms": row.start_ms,
            "end_ms": row.end_ms,
            "text": row.text,
            "confidence": row.confidence,
        }
        for row in rows
    ]


async def speaker_candidates(
    session: AsyncSession, speaker_id: uuid.UUID, limit: int = 3, max_distance: float = 0.6
) -> list[dict]:
    """Likely global identities for an unmatched file-local speaker, from its
    stored embeddings (available once any match run has embedded this pair)."""
    vectors = (
        (
            await session.execute(
                sa.select(SpeakerEmbedding.vector, SpeakerEmbedding.model_id).where(
                    SpeakerEmbedding.speaker_id == speaker_id,
                    SpeakerEmbedding.stale.is_(False),
                )
            )
        )
        .all()
    )
    if not vectors:
        return []
    model_id = vectors[0].model_id
    mean = np.mean(np.stack([np.asarray(v.vector, dtype=np.float32) for v in vectors]), axis=0)
    norm = float(np.linalg.norm(mean))
    if norm > 0:
        mean = mean / norm
    rows = (
        await session.execute(
            sa.select(
                GlobalSpeaker.id,
                GlobalSpeaker.name,
                GlobalSpeaker.sample_seconds,
                GlobalSpeaker.centroid.cosine_distance(mean.tolist()).label("distance"),
            )
            .where(
                GlobalSpeaker.centroid.is_not(None),
                GlobalSpeaker.embedding_model_id == model_id,
            )
            .order_by(sa.asc("distance"))
            .limit(limit)
        )
    ).all()
    return [
        {
            "global_speaker_id": r.id,
            "name": r.name,
            "sample_seconds": r.sample_seconds,
            "distance": float(r.distance),
        }
        for r in rows
        if float(r.distance) <= max_distance
    ]


async def _recompute_centroid(session: AsyncSession, global_speaker: GlobalSpeaker) -> None:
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
    centroid = np.mean(np.stack([np.asarray(r.vector, dtype=np.float32) for r in rows]), axis=0)
    norm = float(np.linalg.norm(centroid))
    global_speaker.centroid = (centroid / norm if norm > 0 else centroid).tolist()
    global_speaker.sample_seconds = float(sum(r.speech_seconds for r in rows))


async def merge(
    session: AsyncSession, keep_id: uuid.UUID, absorb_id: uuid.UUID, actor: str = "local"
) -> GlobalSpeaker:
    if keep_id == absorb_id:
        raise ValueError("cannot merge a global speaker into itself")
    keep = await session.get(GlobalSpeaker, keep_id)
    absorb = await session.get(GlobalSpeaker, absorb_id)
    if keep is None or absorb is None:
        raise KeyError("global speaker not found")

    await session.execute(
        sa.update(Speaker)
        .where(Speaker.global_speaker_id == absorb_id)
        .values(global_speaker_id=keep_id)
    )
    await session.execute(
        sa.update(SpeakerEmbedding)
        .where(SpeakerEmbedding.global_speaker_id == absorb_id)
        .values(global_speaker_id=keep_id)
    )
    await session.flush()
    await _recompute_centroid(session, keep)
    session.add(
        AuditEvent(
            actor=actor,
            action="global_speaker_merged",
            entity_type="global_speaker",
            entity_id=str(keep_id),
            details={"absorbed": str(absorb_id), "absorbed_name": absorb.name},
        )
    )
    await session.delete(absorb)
    await session.flush()
    return keep


async def split(
    session: AsyncSession, global_id: uuid.UUID, speaker_id: uuid.UUID, actor: str = "local"
) -> GlobalSpeaker:
    """Detach one project-speaker (and its embeddings) into a fresh global speaker."""
    old = await session.get(GlobalSpeaker, global_id)
    speaker = await session.get(Speaker, speaker_id)
    if old is None or speaker is None:
        raise KeyError("not found")
    if speaker.global_speaker_id != global_id:
        raise ValueError("speaker does not belong to this global speaker")

    fresh = GlobalSpeaker(
        name=f"{speaker.label} (split)",
        embedding_model_id=old.embedding_model_id,
    )
    session.add(fresh)
    await session.flush()
    speaker.global_speaker_id = fresh.id
    await session.execute(
        sa.update(SpeakerEmbedding)
        .where(SpeakerEmbedding.speaker_id == speaker_id)
        .values(global_speaker_id=fresh.id)
    )
    await session.flush()
    await _recompute_centroid(session, fresh)
    await _recompute_centroid(session, old)
    session.add(
        AuditEvent(
            actor=actor,
            action="global_speaker_split",
            entity_type="global_speaker",
            entity_id=str(global_id),
            details={"new_global_id": str(fresh.id), "speaker_id": str(speaker_id)},
        )
    )
    await session.flush()
    return fresh


async def collect_reference_slices(
    session: AsyncSession, global_id: uuid.UUID
) -> list[tuple[uuid.UUID, int, int]]:
    """Best segments for voice enrollment: longest first, per current revisions,
    until the target duration. Returns (media_file_id, start_ms, end_ms)."""
    stmt = (
        sa.select(MediaFile.id, Segment.start_ms, Segment.end_ms)
        .join(Speaker, Speaker.id == Segment.speaker_id)
        .join(MediaFile, MediaFile.current_revision_id == Segment.revision_id)
        .where(Speaker.global_speaker_id == global_id)
        .order_by(sa.desc(Segment.end_ms - Segment.start_ms))
        .limit(200)
    )
    rows = (await session.execute(stmt)).all()
    slices: list[tuple[uuid.UUID, int, int]] = []
    total = 0.0
    for media_id, start_ms, end_ms in rows:
        seconds = (end_ms - start_ms) / 1000
        if seconds < MIN_SEGMENT_SECONDS:
            continue
        remaining = REFERENCE_MAX_SECONDS - total
        if remaining <= 0:
            break
        take = min(seconds, remaining)
        slices.append((media_id, start_ms, start_ms + int(take * 1000)))
        total += take
        if total >= REFERENCE_TARGET_SECONDS:
            break
    if total < REFERENCE_MIN_SECONDS:
        raise ValueError(
            f"only {total:.1f}s of usable speech for this speaker "
            f"(need ≥{REFERENCE_MIN_SECONDS:.0f}s); diarize more material or upload a reference"
        )
    return slices


async def promote_to_voice_profile(
    session: AsyncSession,
    storage: Storage,
    *,
    global_id: uuid.UUID,
    name: str,
    description: str,
    consent_type: ConsentType,
    consent_reference: str,
    consent_attested_by: str,
    work_dir: Path,
    actor: str = "local",
) -> VoiceProfile:
    """One-click enrollment from a global speaker's best segments (PLAN.md §7.1)."""
    g = await session.get(GlobalSpeaker, global_id)
    if g is None:
        raise KeyError("global speaker not found")
    global_speaker_name = g.name
    slices = await collect_reference_slices(session, global_id)

    paths: dict[uuid.UUID, Path] = {}
    used_media: set[str] = set()
    for media_id, _start_ms, _end_ms in slices:
        if media_id not in paths:
            asset = await assets_svc.latest_of_kind(session, media_id, AssetKind.MASTER_WAV)
            if asset is not None:
                paths[media_id] = storage.path_for(asset.uri)
        if media_id in paths:
            used_media.add(str(media_id))
    slice_specs = [
        (paths[media_id], start_ms, end_ms)
        for media_id, start_ms, end_ms in slices
        if media_id in paths
    ]
    if not slice_specs:
        raise ValueError("no ingested master audio found for this speaker's segments")
    await session.rollback()

    concat_path = work_dir / "reference_concat.wav"
    sample_rate, reference_frames = await asyncio.to_thread(
        dsp.concatenate_wav_slices, slice_specs, concat_path
    )
    ref_path = work_dir / "reference_24k.wav"
    await ffmpeg.transcode_wav(concat_path, ref_path, 24_000, 1)

    ref_asset = await assets_svc.add_asset(
        session,
        storage,
        project_id=None,
        media_file_id=None,
        kind=AssetKind.VOICE_REFERENCE,
        src=ref_path,
        ext="wav",
        meta={
            "source": "global_speaker",
            "global_speaker_id": str(global_id),
            "media_files": sorted(used_media),
            "seconds": round(reference_frames / sample_rate, 2),
        },
    )
    profile = VoiceProfile(
        name=name.strip(),
        description=description,
        status=VoiceProfileStatus.READY,
        reference_asset_ids=[str(ref_asset.id)],
        global_speaker_id=global_id,
        consent_type=consent_type,
        consent_reference=consent_reference,
        consent_attested_by=consent_attested_by,
        consent_attested_at=datetime.now(UTC),
    )
    session.add(profile)
    session.add(
        AuditEvent(
            actor=actor,
            action="voice_profile_created_from_speaker",
            entity_type="voice_profile",
            entity_id=str(profile.id),
            details={
                "global_speaker_id": str(global_id),
                "global_speaker_name": global_speaker_name,
                "consent_type": consent_type.value,
                "reference_seconds": ref_asset.meta.get("seconds"),
            },
        )
    )
    await session.flush()
    return profile


async def find_reference_asset(session: AsyncSession, profile: VoiceProfile) -> Asset | None:
    if not profile.reference_asset_ids:
        return None
    return await session.get(Asset, uuid.UUID(str(profile.reference_asset_ids[0])))
