import csv
import io
import json
import re
import uuid
from pathlib import Path
from typing import Literal, TypedDict

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import get_session, require_user
from studio.db.models import MediaFile, SegmentRevision, SegmentSource
from studio.engines.base import SegmentDraft
from studio.services import segments as segments_svc

router = APIRouter(tags=["segments"], dependencies=[Depends(require_user)])

TranscriptFormat = Literal["json", "csv", "txt", "srt", "vtt"]


class TranscriptRow(TypedDict):
    start_ms: int
    end_ms: int
    speaker: str
    speaker_id: str | None
    global_speaker_id: str | None
    global_speaker_name: str | None
    text: str


def _subtitle_time(milliseconds: int, separator: str = ",") -> str:
    total = max(0, milliseconds)
    hours, remainder = divmod(total, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{millis:03}"


def _safe_stem(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", value).strip("_") or "transcript"


async def _media_or_404(session: AsyncSession, media_id: uuid.UUID) -> MediaFile:
    media = await session.get(MediaFile, media_id)
    if media is None:
        raise HTTPException(404, "media not found")
    return media


def _segment_out(seg) -> schemas.SegmentOut:
    out = schemas.SegmentOut.model_validate(seg)
    if seg.speaker is not None:
        out.speaker_label = seg.speaker.label
        out.speaker_color = seg.speaker.color
    return out


@router.get("/media/{media_id}/segments", response_model=schemas.SegmentsOut)
async def get_segments(media_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    media = await _media_or_404(session, media_id)
    revision = None
    if media.current_revision_id is not None:
        revision = await session.get(SegmentRevision, media.current_revision_id)
    segments = await segments_svc.current_segments(session, media)
    return schemas.SegmentsOut(
        revision=schemas.RevisionOut.model_validate(revision) if revision else None,
        segments=[_segment_out(s) for s in segments],
    )


@router.get("/media/{media_id}/transcript")
async def export_current_transcript(
    media_id: uuid.UUID,
    format_: TranscriptFormat = Query(default="json", alias="format"),
    session: AsyncSession = Depends(get_session),
):
    """Render the canonical transcript from the current revision and live speaker names."""
    media = await _media_or_404(session, media_id)
    revision = (
        await session.get(SegmentRevision, media.current_revision_id)
        if media.current_revision_id is not None
        else None
    )
    segments = await segments_svc.current_segments(session, media)
    transcript_segments = [segment for segment in segments if (segment.text or "").strip()]
    if revision is None or not transcript_segments:
        raise HTTPException(404, "no transcript is available in the current revision")

    rows: list[TranscriptRow] = []
    for segment in transcript_segments:
        speaker = segment.speaker
        text = (segment.text or "").strip()
        rows.append(
            {
                "start_ms": segment.start_ms,
                "end_ms": segment.end_ms,
                "speaker": speaker.label if speaker else "SPEAKER_00",
                "speaker_id": str(speaker.id) if speaker else None,
                "global_speaker_id": (
                    str(speaker.global_speaker_id)
                    if speaker and speaker.global_speaker_id
                    else None
                ),
                "global_speaker_name": (
                    speaker.global_speaker.name
                    if speaker and speaker.global_speaker is not None
                    else None
                ),
                "text": text,
            }
        )

    if format_ == "json":
        content = json.dumps(
            {
                "media_file_id": str(media.id),
                "media_name": media.display_name,
                "revision_id": str(revision.id),
                "revision": revision.rev,
                "mode": revision.transcription_mode,
                "segments": rows,
            },
            ensure_ascii=False,
            indent=2,
        )
        media_type = "application/json"
    elif format_ == "csv":
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        content = output.getvalue()
        media_type = "text/csv"
    elif format_ == "txt":
        content = "\n".join(
            f"[{_subtitle_time(row['start_ms'], '.')}] {row['speaker']}: {row['text']}"
            for row in rows
        )
        media_type = "text/plain"
    else:
        blocks = []
        for index, row in enumerate(rows, 1):
            timing = (
                f"{_subtitle_time(row['start_ms'])} --> {_subtitle_time(row['end_ms'])}"
                if format_ == "srt"
                else f"{_subtitle_time(row['start_ms'], '.')} --> "
                f"{_subtitle_time(row['end_ms'], '.')}"
            )
            body = f"{row['speaker']}: {row['text']}"
            blocks.append(f"{index}\n{timing}\n{body}" if format_ == "srt" else f"{timing}\n{body}")
        prefix = "WEBVTT\n\n" if format_ == "vtt" else ""
        content = prefix + "\n\n".join(blocks) + "\n"
        media_type = "text/vtt" if format_ == "vtt" else "application/x-subrip"

    filename = f"{_safe_stem(Path(media.display_name).stem)}-transcript.{format_}"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/media/{media_id}/segments", response_model=schemas.SegmentsOut, status_code=201)
async def save_segments(
    media_id: uuid.UUID,
    body: schemas.SegmentsSave,
    session: AsyncSession = Depends(get_session),
):
    media = await _media_or_404(session, media_id)
    for seg in body.segments:
        if seg.end_ms <= seg.start_ms:
            raise HTTPException(400, f"segment end must be after start ({seg.start_ms}..{seg.end_ms})")
    drafts = [
        SegmentDraft(s.start_ms, s.end_ms, s.speaker_label.strip(), confidence=s.confidence, text=s.text)
        for s in body.segments
    ]
    revision = await segments_svc.create_revision(
        session, media, drafts, author="local", note=body.note, source=SegmentSource.HUMAN
    )
    await session.commit()
    segments = await segments_svc.current_segments(session, media)
    return schemas.SegmentsOut(
        revision=schemas.RevisionOut.model_validate(revision),
        segments=[_segment_out(s) for s in segments],
    )


@router.get("/media/{media_id}/revisions", response_model=list[schemas.RevisionOut])
async def revisions(media_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    await _media_or_404(session, media_id)
    return list(await segments_svc.list_revisions(session, media_id))


@router.post("/media/{media_id}/revisions/{rev}/restore", response_model=schemas.RevisionOut)
async def restore(
    media_id: uuid.UUID, rev: int, session: AsyncSession = Depends(get_session)
):
    media = await _media_or_404(session, media_id)
    try:
        revision = await segments_svc.restore_revision(session, media, rev)
    except Exception:
        raise HTTPException(404, f"revision {rev} not found") from None
    await session.commit()
    return revision
