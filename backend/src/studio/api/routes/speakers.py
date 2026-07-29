import asyncio
import re
import tempfile
import uuid
from pathlib import Path

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask
from starlette.responses import FileResponse

from studio import events
from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_session, get_storage, require_user
from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    GlobalSpeaker,
    JobType,
    Lane,
    MediaFile,
    Project,
    Speaker,
)
from studio.jobs import queue
from studio.media import dsp
from studio.services import assets as assets_svc
from studio.services import identities as identities_svc
from studio.services import segments as segments_svc
from studio.services import similarity_search, speaker_hub
from studio.storage import Storage

router = APIRouter(tags=["speakers"], dependencies=[Depends(require_user)])


class MergeIn(BaseModel):
    absorb_id: uuid.UUID


class SplitIn(BaseModel):
    speaker_id: uuid.UUID


@router.get("/projects/{project_id}/speakers", response_model=list[schemas.SpeakerOut])
async def project_speakers(project_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    rows = (
        await session.execute(
            sa.select(Speaker, MediaFile.display_name.label("media_name"))
            .outerjoin(MediaFile, MediaFile.id == Speaker.media_file_id)
            .where(Speaker.project_id == project_id)
            .order_by(Speaker.label, MediaFile.display_name)
        )
    ).all()
    return [
        {
            "id": speaker.id,
            "project_id": speaker.project_id,
            "media_file_id": speaker.media_file_id,
            "media_name": media_name,
            "label": speaker.label,
            "color": speaker.color,
            "notes": speaker.notes,
            "global_speaker_id": speaker.global_speaker_id,
        }
        for speaker, media_name in rows
    ]


@router.post(
    "/projects/{project_id}/speakers",
    response_model=schemas.SpeakerOut,
    status_code=201,
)
async def create_project_speaker(
    project_id: uuid.UUID,
    body: schemas.SpeakerCreate,
    session: AsyncSession = Depends(get_session),
):
    """Create an empty speaker rail before any diarization segments exist."""
    if await session.get(Project, project_id) is None:
        raise HTTPException(404, "project not found")
    media = None
    if body.media_file_id is not None:
        media = await session.get(MediaFile, body.media_file_id)
        if media is None or media.project_id != project_id:
            raise HTTPException(404, "media file not found in this project")
    label = body.label.strip()
    if not label:
        raise HTTPException(422, "speaker label cannot be blank")
    existing = (
        await session.execute(
            sa.select(Speaker).where(
                Speaker.project_id == project_id,
                Speaker.media_file_id == body.media_file_id,
                Speaker.label == label,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(409, f"speaker {label!r} already exists in this project")

    try:
        speaker = (
            await segments_svc.get_or_create_speaker(session, media, label)
            if media is not None
            else await segments_svc.get_or_create_manual_speaker(session, project_id, label)
        )
        speaker.notes = body.notes
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(409, f"speaker {label!r} already exists in this project") from None
    return speaker


@router.patch("/speakers/{speaker_id}", response_model=schemas.SpeakerOut)
async def patch_speaker(
    speaker_id: uuid.UUID,
    body: schemas.SpeakerPatch,
    session: AsyncSession = Depends(get_session),
):
    speaker = await session.get(Speaker, speaker_id)
    if speaker is None:
        raise HTTPException(404, "speaker not found")
    if body.label is not None:
        speaker.label = body.label.strip()
    if body.notes is not None:
        speaker.notes = body.notes
    try:
        await events.emit(
            session,
            "speakers",
            project_id=str(speaker.project_id),
            speaker_id=str(speaker.id),
        )
        await session.commit()
    except IntegrityError:
        raise HTTPException(409, f"speaker {body.label!r} already exists in this project") from None
    return speaker


@router.get("/projects/{project_id}/speakers/stats", response_model=list[schemas.SpeakerStatsOut])
async def project_speaker_stats(
    project_id: uuid.UUID, session: AsyncSession = Depends(get_session)
):
    return await speaker_hub.project_speaker_stats(session, project_id)


@router.get("/speakers/{speaker_id}/segments", response_model=list[schemas.SpeakerSegmentOut])
async def project_speaker_segments(
    speaker_id: uuid.UUID, session: AsyncSession = Depends(get_session)
):
    if await session.get(Speaker, speaker_id) is None:
        raise HTTPException(404, "speaker not found")
    return await speaker_hub.speaker_segments(session, speaker_id)


def _safe_audio_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", value).strip("_") or "speaker"


async def _speaker_audio_download(
    speaker_id: uuid.UUID,
    segment_id: uuid.UUID | None,
    session: AsyncSession,
    storage: Storage,
) -> FileResponse:
    speaker = await session.get(Speaker, speaker_id)
    if speaker is None:
        raise HTTPException(404, "speaker not found")
    evidence = await speaker_hub.speaker_segments(session, speaker_id)
    if segment_id is not None:
        evidence = [row for row in evidence if row["id"] == segment_id]
        if not evidence:
            raise HTTPException(404, "segment not found in this speaker's current revisions")
    elif not evidence:
        raise HTTPException(404, "no current-revision segments for this speaker")

    masters: dict[uuid.UUID, Path] = {}
    slices: list[tuple[Path, int, int]] = []
    for row in evidence:
        media_id = row["media_file_id"]
        source_path = masters.get(media_id)
        if source_path is None:
            source = await assets_svc.latest_of_kind(session, media_id, AssetKind.MASTER_WAV)
            if source is None:
                raise HTTPException(409, f"master audio is unavailable for {row['media_name']}")
            source_path = storage.path_for(source.uri)
            masters[media_id] = source_path
        slices.append((source_path, row["start_ms"], row["end_ms"]))

    stem = _safe_audio_name(speaker.label)
    with tempfile.NamedTemporaryFile(
        prefix="speaker-export-", suffix=".wav", dir=storage.tmp, delete=False
    ) as temp:
        output = Path(temp.name)
    try:
        await asyncio.to_thread(dsp.concatenate_wav_slices, slices, output)
    except Exception:
        output.unlink(missing_ok=True)
        raise
    finally:
        await session.rollback()

    if segment_id is not None:
        row = evidence[0]
        media_stem = _safe_audio_name(Path(row["media_name"]).stem)
        filename = f"{stem}-{media_stem}-{row['start_ms']}-{row['end_ms']}.wav"
    else:
        filename = f"{stem}-all-segments.wav"
    return FileResponse(
        output,
        media_type="audio/wav",
        filename=filename,
        background=BackgroundTask(output.unlink, missing_ok=True),
    )


@router.get("/speakers/{speaker_id}/audio")
async def export_project_speaker_audio(
    speaker_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
):
    """Download every current segment for this file-local speaker as one WAV."""
    return await _speaker_audio_download(speaker_id, None, session, storage)


@router.get("/speakers/{speaker_id}/segments/{segment_id}/audio")
async def export_project_speaker_segment_audio(
    speaker_id: uuid.UUID,
    segment_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
):
    """Download one current-revision speaker segment as a WAV."""
    return await _speaker_audio_download(speaker_id, segment_id, session, storage)


@router.get("/speakers/{speaker_id}/sample", response_model=schemas.SpeakerSampleOut)
async def speaker_sample(
    speaker_id: uuid.UUID,
    media_file_id: uuid.UUID | None = None,
    session: AsyncSession = Depends(get_session),
):
    if await session.get(Speaker, speaker_id) is None:
        raise HTTPException(404, "speaker not found")
    sample = await speaker_hub.best_sample_for_speaker(session, speaker_id, media_file_id)
    if sample is None:
        detail = (
            "no current-revision segments for this speaker in this media file"
            if media_file_id is not None
            else "no current-revision segments for this speaker"
        )
        raise HTTPException(404, detail)
    return sample


@router.get("/speakers/{speaker_id}/candidates", response_model=list[schemas.SpeakerCandidateOut])
async def speaker_candidates(speaker_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    if await session.get(Speaker, speaker_id) is None:
        raise HTTPException(404, "speaker not found")
    return await speaker_hub.speaker_candidates(session, speaker_id)


@router.get(
    "/speakers/{speaker_id}/similar-appearances",
    response_model=list[schemas.VoiceAppearanceSimilarityOut],
)
async def similar_voice_appearances(
    speaker_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    max_distance: float = Query(default=0.6, ge=0, le=2),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    speaker = await session.get(Speaker, speaker_id)
    if speaker is None:
        raise HTTPException(404, "speaker not found")
    try:
        rows, visibility_filtered = (
            await similarity_search.similar_voice_appearances(
                session,
                speaker,
                actor=actor.email,
                actor_role=actor.role,
                limit=limit,
                max_distance=max_distance,
            )
        )
    except similarity_search.SimilarityEvidenceUnavailable as exc:
        raise HTTPException(404, str(exc)) from None
    session.add(
        AuditEvent(
            actor=actor.email,
            action="identity_voice_similarity_viewed",
            entity_type="speaker",
            entity_id=str(speaker.id),
            details={
                "project_id": str(speaker.project_id),
                "result_count": len(rows),
                "visibility_filtered_count": visibility_filtered,
                "max_distance": max_distance,
                "provider_ids": sorted(
                    {
                        str(provider_id)
                        for row in rows
                        for provider_id in (
                            row["provider_id"],
                            row["candidate_provider_id"],
                        )
                    }
                ),
                "evaluation_run_ids": sorted(
                    {
                        str(evaluation_id)
                        for row in rows
                        for evaluation_id in (
                            row["evaluation_run_id"],
                            row["candidate_evaluation_run_id"],
                        )
                    }
                ),
                "route_decision_ids": sorted(
                    {
                        str(route_id)
                        for row in rows
                        for route_id in (
                            row["source_route_decision_id"],
                            row["candidate_route_decision_id"],
                        )
                    }
                ),
            },
        )
    )
    await session.commit()
    return rows


@router.post("/speakers/{speaker_id}/link", response_model=schemas.SpeakerOut)
async def link_speaker(
    speaker_id: uuid.UUID,
    body: schemas.SpeakerLinkIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    """Manually set (or clear, with null) this speaker's global identity."""
    try:
        speaker = await speaker_hub.link_speaker(
            session,
            speaker_id,
            body.global_speaker_id,
            actor=actor.email,
        )
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from None
    await session.commit()
    return speaker


@router.post(
    "/speakers/{speaker_id}/promote-global",
    response_model=schemas.GlobalSpeakerOut,
    status_code=201,
)
async def promote_speaker_to_global(
    speaker_id: uuid.UUID,
    body: schemas.PromoteGlobalIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    """Create a new global identity from this file-local speaker."""
    try:
        fresh = await speaker_hub.promote_speaker_to_global(
            session,
            speaker_id,
            body.name,
            actor=actor.email,
        )
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from None
    await session.commit()
    return fresh


@router.get("/global-speakers", response_model=list[schemas.GlobalSpeakerSummaryOut])
async def global_speakers(session: AsyncSession = Depends(get_session)):
    return await speaker_hub.registry_summary(session)


@router.get("/global-speakers/{global_id}/sample", response_model=schemas.SpeakerSampleOut)
async def global_speaker_sample(global_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    if await session.get(GlobalSpeaker, global_id) is None:
        raise HTTPException(404, "global speaker not found")
    sample = await speaker_hub.best_sample_for_global(session, global_id)
    if sample is None:
        raise HTTPException(404, "no current-revision segments for this speaker")
    return sample


@router.get("/global-speakers/{global_id}/similar", response_model=list[schemas.SimilarSpeakerOut])
async def similar_global_speakers(
    global_id: uuid.UUID, session: AsyncSession = Depends(get_session)
):
    try:
        return await speaker_hub.similar_global_speakers(session, global_id)
    except KeyError:
        raise HTTPException(404, "global speaker not found") from None


@router.patch("/global-speakers/{global_id}", response_model=schemas.GlobalSpeakerOut)
async def patch_global_speaker(
    global_id: uuid.UUID,
    body: schemas.GlobalSpeakerPatch,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    g = await session.get(GlobalSpeaker, global_id)
    if g is None:
        raise HTTPException(404, "global speaker not found")
    if body.name is not None:
        g.name = body.name.strip()
    if body.notes is not None:
        g.notes = body.notes
    await identities_svc.sync_global_identity_text(session, g)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="global_speaker_updated",
            entity_type="global_speaker",
            entity_id=str(g.id),
            details={"fields": sorted(body.model_dump(exclude_unset=True))},
        )
    )
    await events.emit(session, "speakers", global_speaker_id=str(g.id))
    await session.commit()
    return g


@router.get("/global-speakers/{global_id}/appearances")
async def global_speaker_appearances(
    global_id: uuid.UUID, session: AsyncSession = Depends(get_session)
):
    g = await session.get(GlobalSpeaker, global_id)
    if g is None:
        raise HTTPException(404, "global speaker not found")
    return await speaker_hub.appearances(session, global_id)


@router.post("/global-speakers/{global_id}/export", response_model=schemas.JobOut, status_code=201)
async def export_global_speaker(global_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    """V2 parity: this speaker's audio concatenated across every file they appear in."""
    g = await session.get(GlobalSpeaker, global_id)
    if g is None:
        raise HTTPException(404, "global speaker not found")
    job = await queue.enqueue(
        session,
        type=JobType.EXPORT_SPEAKERS,
        lane=Lane.CPU,
        payload={"global_speaker_id": str(global_id)},
    )
    await session.commit()
    return job


@router.get("/global-speakers/{global_id}/exports")
async def global_speaker_exports(
    global_id: uuid.UUID, session: AsyncSession = Depends(get_session)
):
    rows = (
        await session.execute(
            sa.select(Asset)
            .where(
                Asset.kind == AssetKind.EXPORT_BUNDLE,
                Asset.meta["global_speaker_id"].as_string() == str(global_id),
            )
            .order_by(Asset.created_at.desc())
            .limit(10)
        )
    ).scalars()
    return [schemas.AssetOut.model_validate(a) for a in rows]


@router.post("/global-speakers/{global_id}/merge", response_model=schemas.GlobalSpeakerOut)
async def merge_global_speakers(
    global_id: uuid.UUID,
    body: MergeIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        kept = await speaker_hub.merge(
            session,
            global_id,
            body.absorb_id,
            actor=actor.email,
        )
    except KeyError:
        raise HTTPException(404, "global speaker not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    await session.commit()
    return kept


@router.post("/global-speakers/{global_id}/split", response_model=schemas.GlobalSpeakerOut)
async def split_global_speaker(
    global_id: uuid.UUID,
    body: SplitIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        fresh = await speaker_hub.split(
            session,
            global_id,
            body.speaker_id,
            actor=actor.email,
        )
    except KeyError:
        raise HTTPException(404, "not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    await session.commit()
    return fresh
