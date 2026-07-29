"""Segments & revisions: every save is a new revision; restore = copy (PLAN.md §4)."""

import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from studio import events
from studio.db.models import (
    MediaFile,
    Segment,
    SegmentRevision,
    SegmentSource,
    Speaker,
    SpeakerEmbedding,
)
from studio.engines.base import SegmentDraft
from studio.services.channel_audio import validate_channel_evidence
from studio.services.overlap_diarization import validate_overlap_evidence
from studio.services.word_alignment import validated_word_timings, word_drafts_from_json

# V2 editor's palette — familiar colors, assigned round-robin per project.
PALETTE = [
    "#FF5252",
    "#4CAF50",
    "#2196F3",
    "#FFC107",
    "#9C27B0",
    "#00BCD4",
    "#FF9800",
    "#3F51B5",
    "#8BC34A",
    "#E91E63",
    "#009688",
    "#673AB7",
    "#FFEB3B",
    "#03A9F4",
    "#FF5722",
    "#607D8B",
]


async def get_or_create_speaker(session: AsyncSession, media: MediaFile, label: str) -> Speaker:
    """Return the file-local speaker represented by a diarizer label."""
    stmt = sa.select(Speaker).where(
        Speaker.media_file_id == media.id,
        Speaker.label == label,
    )
    speaker = (await session.execute(stmt)).scalar_one_or_none()
    if speaker is None:
        count = (
            await session.execute(
                sa.select(sa.func.count())
                .select_from(Speaker)
                .where(Speaker.project_id == media.project_id)
            )
        ).scalar_one()
        speaker = Speaker(
            project_id=media.project_id,
            media_file_id=media.id,
            label=label,
            color=PALETTE[count % len(PALETTE)],
        )
        session.add(speaker)
        await session.flush()
    return speaker


async def get_or_create_manual_speaker(
    session: AsyncSession, project_id: uuid.UUID, label: str
) -> Speaker:
    """Create an empty project rail that is not yet attached to media."""
    stmt = sa.select(Speaker).where(
        Speaker.project_id == project_id,
        Speaker.media_file_id.is_(None),
        Speaker.label == label,
    )
    speaker = (await session.execute(stmt)).scalar_one_or_none()
    if speaker is None:
        count = (
            await session.execute(
                sa.select(sa.func.count())
                .select_from(Speaker)
                .where(Speaker.project_id == project_id)
            )
        ).scalar_one()
        speaker = Speaker(
            project_id=project_id,
            media_file_id=None,
            label=label,
            color=PALETTE[count % len(PALETTE)],
        )
        session.add(speaker)
        await session.flush()
    return speaker


async def create_revision(
    session: AsyncSession,
    media: MediaFile,
    drafts: list[SegmentDraft],
    *,
    author: str = "system",
    note: str = "",
    source: SegmentSource = SegmentSource.AUTO,
    has_diarization: bool | None = None,
    has_transcription: bool | None = None,
    transcription_mode: str | None = None,
) -> SegmentRevision:
    previous = (
        await session.get(SegmentRevision, media.current_revision_id)
        if media.current_revision_id is not None
        else None
    )
    diarized = (
        (previous.has_diarization if previous is not None else bool(drafts))
        if has_diarization is None
        else has_diarization
    )
    transcribed = (
        any(bool((draft.text or "").strip()) for draft in drafts)
        if has_transcription is None
        else has_transcription
    )
    mode = transcription_mode if transcribed else None
    if transcribed and mode is None:
        mode = "speaker_aligned" if diarized else "single_blob"

    max_rev = (
        await session.execute(
            sa.select(sa.func.coalesce(sa.func.max(SegmentRevision.rev), 0)).where(
                SegmentRevision.media_file_id == media.id
            )
        )
    ).scalar_one()
    revision = SegmentRevision(
        media_file_id=media.id,
        rev=max_rev + 1,
        author=author,
        note=note,
        has_diarization=diarized,
        has_transcription=transcribed,
        transcription_mode=mode,
    )
    session.add(revision)
    await session.flush()

    for draft in sorted(drafts, key=lambda d: d.start_ms):
        speaker = await get_or_create_speaker(session, media, draft.speaker_label)
        overlap_status, overlap_confidence = validate_overlap_evidence(
            draft.overlap_status,
            draft.overlap_confidence,
        )
        channel_index, channel_label = validate_channel_evidence(
            draft.channel_index,
            draft.channel_label,
        )
        words = validated_word_timings(
            draft.words,
            segment_start_ms=draft.start_ms,
            segment_end_ms=draft.end_ms,
        )
        session.add(
            Segment(
                revision_id=revision.id,
                start_ms=draft.start_ms,
                end_ms=draft.end_ms,
                speaker_id=speaker.id,
                confidence=draft.confidence,
                transcription_confidence=draft.transcription_confidence,
                overlap_status=overlap_status,
                overlap_confidence=overlap_confidence,
                channel_index=channel_index,
                channel_label=channel_label,
                source=source,
                text=draft.text,
                words=words,
            )
        )
    media.current_revision_id = revision.id
    # Segment edits invalidate this file's speaker embeddings (revision-based staleness).
    await session.execute(
        sa.update(SpeakerEmbedding)
        .where(SpeakerEmbedding.media_file_id == media.id)
        .values(stale=True)
    )
    await events.emit(
        session,
        "revision",
        media_file_id=str(media.id),
        project_id=str(media.project_id),
        rev=revision.rev,
    )
    await session.flush()
    return revision


async def current_segments(session: AsyncSession, media: MediaFile) -> list[Segment]:
    if media.current_revision_id is None:
        return []
    stmt = (
        sa.select(Segment)
        .where(Segment.revision_id == media.current_revision_id)
        .options(selectinload(Segment.speaker).selectinload(Speaker.global_speaker))
        .order_by(Segment.start_ms)
    )
    return list((await session.execute(stmt)).scalars())


async def list_revisions(session: AsyncSession, media_file_id: uuid.UUID) -> list[SegmentRevision]:
    stmt = (
        sa.select(SegmentRevision)
        .where(SegmentRevision.media_file_id == media_file_id)
        .order_by(SegmentRevision.rev.desc())
    )
    return list((await session.execute(stmt)).scalars())


async def restore_revision(
    session: AsyncSession, media: MediaFile, rev: int, author: str = "local"
) -> SegmentRevision:
    stmt = (
        sa.select(SegmentRevision)
        .where(SegmentRevision.media_file_id == media.id, SegmentRevision.rev == rev)
        .options(selectinload(SegmentRevision.segments).selectinload(Segment.speaker))
    )
    old = (await session.execute(stmt)).scalar_one()
    drafts = [
        SegmentDraft(
            s.start_ms,
            s.end_ms,
            s.speaker.label if s.speaker else "SPEAKER_00",
            confidence=s.confidence,
            text=s.text,
            transcription_confidence=s.transcription_confidence,
            words=word_drafts_from_json(s.words),
            overlap_status=s.overlap_status,
            overlap_confidence=s.overlap_confidence,
            channel_index=s.channel_index,
            channel_label=s.channel_label,
        )
        for s in old.segments
    ]
    return await create_revision(
        session,
        media,
        drafts,
        author=author,
        note=f"restore of rev {rev}",
        source=SegmentSource.HUMAN,
        has_diarization=old.has_diarization,
        has_transcription=old.has_transcription,
        transcription_mode=old.transcription_mode,
    )
