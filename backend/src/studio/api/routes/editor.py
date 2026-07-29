"""Non-destructive edit projects, immutable revisions, and render requests."""

import hashlib
import json
import re
import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_session, require_user
from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    EditProject,
    EditSequence,
    JobType,
    Lane,
    MediaFile,
    MediaKind,
    Project,
    TimelineRevision,
)
from studio.jobs import queue
from studio.services import assets as assets_svc
from studio.services import caption_qa, render_presets
from studio.services import interchange as interchange_svc
from studio.services import timeline as timeline_svc

router = APIRouter(tags=["editor"], dependencies=[Depends(require_user)])


@router.get("/edit-render-presets", response_model=list[schemas.SequenceRenderPresetOut])
async def list_edit_render_presets():
    return render_presets.list_presets()


def _snapshot_payload(snapshot: schemas.TimelineSnapshot) -> dict:
    return snapshot.model_dump(mode="json", exclude_none=True)


def _snapshot_hash(snapshot: schemas.TimelineSnapshot) -> str:
    encoded = json.dumps(
        _snapshot_payload(snapshot),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


async def _current_revision(
    session: AsyncSession,
    sequence: EditSequence,
) -> TimelineRevision | None:
    return (
        await session.get(TimelineRevision, sequence.current_revision_id)
        if sequence.current_revision_id
        else None
    )


@router.post("/edit-projects", response_model=schemas.EditProjectDetailOut, status_code=201)
async def create_edit_project(
    body: schemas.EditProjectCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    if await session.get(Project, body.project_id) is None:
        raise HTTPException(404, "project not found")
    edit_project = EditProject(
        project_id=body.project_id,
        name=body.name.strip(),
        created_by=actor.email,
    )
    sequence = EditSequence(
        edit_project=edit_project,
        name=body.sequence_name.strip(),
        width=body.width,
        height=body.height,
        frame_rate_num=body.frame_rate_num,
        frame_rate_den=body.frame_rate_den,
        audio_sample_rate=body.audio_sample_rate,
    )
    session.add(edit_project)
    await session.flush()
    snapshot = schemas.TimelineSnapshot(
        schema_version=2,
        frame_rate_num=sequence.frame_rate_num,
        frame_rate_den=sequence.frame_rate_den,
        tracks=[
            schemas.TimelineTrack(kind="video", name="Video 1", order=0),
            schemas.TimelineTrack(kind="audio", name="Audio 1", order=1),
        ],
    )
    revision = TimelineRevision(
        sequence=sequence,
        revision=1,
        author=actor.email,
        note="Initial sequence",
        input_hash=_snapshot_hash(snapshot),
        snapshot=_snapshot_payload(snapshot),
    )
    session.add_all([sequence, revision])
    await session.flush()
    sequence.current_revision_id = revision.id
    session.add(
        AuditEvent(
            actor=actor.email,
            action="edit_project_created",
            entity_type="edit_project",
            entity_id=str(edit_project.id),
            details={
                "project_id": str(body.project_id),
                "sequence_id": str(sequence.id),
                "revision_id": str(revision.id),
            },
        )
    )
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(409, "an edit project with this name already exists") from None
    await session.refresh(edit_project)
    await session.refresh(sequence)
    await session.refresh(revision)
    return schemas.EditProjectDetailOut(
        edit_project=schemas.EditProjectOut.model_validate(edit_project),
        sequences=[schemas.EditSequenceOut.model_validate(sequence)],
        current_revisions={sequence.id: schemas.TimelineRevisionOut.model_validate(revision)},
        latest_render_assets={sequence.id: None},
    )


@router.get(
    "/projects/{project_id}/edit-projects",
    response_model=list[schemas.EditProjectOut],
)
async def list_edit_projects(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    return list(
        (
            await session.execute(
                sa.select(EditProject)
                .where(EditProject.project_id == project_id)
                .order_by(EditProject.updated_at.desc(), EditProject.id)
            )
        ).scalars()
    )


@router.get(
    "/edit-projects/{edit_project_id}",
    response_model=schemas.EditProjectDetailOut,
)
async def get_edit_project(
    edit_project_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    edit_project = await session.get(EditProject, edit_project_id)
    if edit_project is None:
        raise HTTPException(404, "edit project not found")
    sequences = list(
        (
            await session.execute(
                sa.select(EditSequence)
                .where(EditSequence.edit_project_id == edit_project.id)
                .order_by(EditSequence.created_at, EditSequence.id)
            )
        ).scalars()
    )
    revisions = {sequence.id: await _current_revision(session, sequence) for sequence in sequences}
    render_assets = list(
        (
            await session.execute(
                sa.select(Asset)
                .where(
                    Asset.project_id == edit_project.project_id,
                    Asset.kind == AssetKind.SEQUENCE_RENDER,
                )
                .order_by(Asset.created_at.desc(), Asset.id.desc())
            )
        ).scalars()
    )
    latest_by_sequence: dict[uuid.UUID, Asset | None] = {
        sequence.id: None for sequence in sequences
    }
    for asset in render_assets:
        sequence_value = (asset.meta or {}).get("sequence_id")
        if not sequence_value:
            continue
        render_scope = (asset.meta or {}).get("render_scope")
        if isinstance(render_scope, dict) and render_scope.get("type") not in {
            None,
            "full",
        }:
            continue
        sequence_id = uuid.UUID(str(sequence_value))
        if sequence_id in latest_by_sequence and latest_by_sequence[sequence_id] is None:
            latest_by_sequence[sequence_id] = asset
    return schemas.EditProjectDetailOut(
        edit_project=schemas.EditProjectOut.model_validate(edit_project),
        sequences=[schemas.EditSequenceOut.model_validate(sequence) for sequence in sequences],
        current_revisions={
            key: (schemas.TimelineRevisionOut.model_validate(value) if value is not None else None)
            for key, value in revisions.items()
        },
        latest_render_assets={
            key: (schemas.AssetOut.model_validate(value) if value is not None else None)
            for key, value in latest_by_sequence.items()
        },
    )


@router.get(
    "/edit-sequences/{sequence_id}/renders",
    response_model=list[schemas.AssetOut],
)
async def list_sequence_renders(
    sequence_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
):
    sequence = await session.get(EditSequence, sequence_id)
    if sequence is None:
        raise HTTPException(404, "sequence not found")
    edit_project = await session.get(EditProject, sequence.edit_project_id)
    if edit_project is None:
        raise HTTPException(404, "edit project not found")
    return list(
        (
            await session.execute(
                sa.select(Asset)
                .where(
                    Asset.project_id == edit_project.project_id,
                    Asset.kind == AssetKind.SEQUENCE_RENDER,
                    Asset.meta["sequence_id"].astext == str(sequence.id),
                )
                .order_by(Asset.created_at.desc(), Asset.id.desc())
                .limit(limit)
            )
        ).scalars()
    )


@router.get(
    "/edit-sequences/{sequence_id}/revisions",
    response_model=list[schemas.TimelineRevisionOut],
)
async def list_timeline_revisions(
    sequence_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=1000),
    session: AsyncSession = Depends(get_session),
):
    return list(
        (
            await session.execute(
                sa.select(TimelineRevision)
                .where(TimelineRevision.sequence_id == sequence_id)
                .order_by(TimelineRevision.revision.desc())
                .limit(limit)
            )
        ).scalars()
    )


@router.get(
    "/edit-sequences/{sequence_id}/revision-comparison",
    response_model=schemas.TimelineRevisionComparisonOut,
)
async def compare_timeline_revisions(
    sequence_id: uuid.UUID,
    base_revision: int = Query(ge=1),
    target_revision: int = Query(ge=1),
    session: AsyncSession = Depends(get_session),
):
    sequence = await session.get(EditSequence, sequence_id)
    if sequence is None:
        raise HTTPException(404, "sequence not found")
    revisions = list(
        (
            await session.execute(
                sa.select(TimelineRevision).where(
                    TimelineRevision.sequence_id == sequence.id,
                    TimelineRevision.revision.in_(
                        {base_revision, target_revision}
                    ),
                )
            )
        ).scalars()
    )
    by_number = {revision.revision: revision for revision in revisions}
    if base_revision not in by_number or target_revision not in by_number:
        raise HTTPException(404, "one or both timeline revisions were not found")
    base = by_number[base_revision]
    target = by_number[target_revision]
    try:
        base_snapshot = timeline_svc.normalize_snapshot(
            dict(base.snapshot),
            frame_rate_num=sequence.frame_rate_num,
            frame_rate_den=sequence.frame_rate_den,
        )
        target_snapshot = timeline_svc.normalize_snapshot(
            dict(target.snapshot),
            frame_rate_num=sequence.frame_rate_num,
            frame_rate_den=sequence.frame_rate_den,
        )
    except timeline_svc.TimelineValidationError as exc:
        raise HTTPException(409, f"stored timeline revision is invalid: {exc}") from exc
    comparison = timeline_svc.compare_snapshots(base_snapshot, target_snapshot)

    def summary(revision: TimelineRevision) -> schemas.TimelineRevisionSummaryOut:
        return schemas.TimelineRevisionSummaryOut(
            id=revision.id,
            revision=revision.revision,
            author=revision.author,
            note=revision.note,
            input_hash=revision.input_hash,
            created_at=revision.created_at,
        )

    return schemas.TimelineRevisionComparisonOut(
        sequence_id=sequence.id,
        base=summary(base),
        target=summary(target),
        **comparison,
    )


async def _create_revision(
    session: AsyncSession,
    sequence: EditSequence,
    *,
    snapshot: schemas.TimelineSnapshot,
    author: str,
    note: str,
) -> TimelineRevision:
    try:
        snapshot = schemas.TimelineSnapshot.model_validate(
            timeline_svc.normalize_snapshot(
                _snapshot_payload(snapshot),
                frame_rate_num=sequence.frame_rate_num,
                frame_rate_den=sequence.frame_rate_den,
            )
        )
    except timeline_svc.TimelineValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    current = await _current_revision(session, sequence)
    revision = TimelineRevision(
        sequence_id=sequence.id,
        parent_id=current.id if current else None,
        revision=(current.revision + 1) if current else 1,
        author=author,
        note=note,
        input_hash=_snapshot_hash(snapshot),
        snapshot=_snapshot_payload(snapshot),
    )
    session.add(revision)
    await session.flush()
    sequence.current_revision_id = revision.id
    session.add(
        AuditEvent(
            actor=author,
            action="timeline_revision_created",
            entity_type="edit_sequence",
            entity_id=str(sequence.id),
            details={
                "revision": revision.revision,
                "revision_id": str(revision.id),
                "parent_id": str(revision.parent_id) if revision.parent_id else None,
                "input_hash": revision.input_hash,
            },
        )
    )
    await events.emit(
        session,
        "timeline",
        action="revision_created",
        sequence_id=str(sequence.id),
        revision_id=str(revision.id),
        revision=revision.revision,
        input_hash=revision.input_hash,
    )
    return revision


@router.post(
    "/edit-sequences/{sequence_id}/revisions",
    response_model=schemas.TimelineRevisionOut,
    status_code=201,
)
async def create_timeline_revision(
    sequence_id: uuid.UUID,
    body: schemas.TimelineRevisionCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    sequence = await session.get(EditSequence, sequence_id, with_for_update=True)
    if sequence is None:
        raise HTTPException(404, "sequence not found")
    current = await _current_revision(session, sequence)
    if current is None or current.revision != body.expected_revision:
        raise HTTPException(
            409,
            {
                "code": "timeline_conflict",
                "current_revision": current.revision if current else None,
            },
        )
    revision = await _create_revision(
        session,
        sequence,
        snapshot=body.snapshot,
        author=actor.email,
        note=body.note.strip(),
    )
    await session.commit()
    return revision


@router.post(
    "/edit-sequences/{sequence_id}/restore",
    response_model=schemas.TimelineRevisionOut,
    status_code=201,
)
async def restore_timeline_revision(
    sequence_id: uuid.UUID,
    body: schemas.TimelineRestoreIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    sequence = await session.get(EditSequence, sequence_id, with_for_update=True)
    if sequence is None:
        raise HTTPException(404, "sequence not found")
    source = await session.scalar(
        sa.select(TimelineRevision).where(
            TimelineRevision.sequence_id == sequence.id,
            TimelineRevision.revision == body.revision,
        )
    )
    if source is None:
        raise HTTPException(404, "timeline revision not found")
    revision = await _create_revision(
        session,
        sequence,
        snapshot=schemas.TimelineSnapshot.model_validate(source.snapshot),
        author=actor.email,
        note=body.note.strip(),
    )
    await session.commit()
    return revision


@router.get(
    "/edit-sequences/{sequence_id}/interchange/cmx3600",
    response_class=PlainTextResponse,
)
async def export_cmx3600(
    sequence_id: uuid.UUID,
    revision_id: uuid.UUID | None = Query(default=None),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    sequence = await session.get(EditSequence, sequence_id)
    if sequence is None:
        raise HTTPException(404, "sequence not found")
    revision = (
        await session.get(TimelineRevision, revision_id)
        if revision_id
        else await _current_revision(session, sequence)
    )
    if revision is None or revision.sequence_id != sequence.id:
        raise HTTPException(404, "timeline revision not found")
    try:
        snapshot = timeline_svc.normalize_snapshot(
            dict(revision.snapshot),
            frame_rate_num=sequence.frame_rate_num,
            frame_rate_den=sequence.frame_rate_den,
        )
        document = interchange_svc.export_cmx3600(
            snapshot,
            title=sequence.name,
            frame_rate_num=sequence.frame_rate_num,
            frame_rate_den=sequence.frame_rate_den,
        )
    except (timeline_svc.TimelineValidationError, interchange_svc.InterchangeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    session.add(
        AuditEvent(
            actor=actor.email,
            action="timeline_edl_exported",
            entity_type="edit_sequence",
            entity_id=str(sequence.id),
            details={"revision_id": str(revision.id), "revision": revision.revision},
        )
    )
    await session.commit()
    filename = re.sub(r"[^A-Za-z0-9._-]+", "-", sequence.name).strip("-") or "sequence"
    return PlainTextResponse(
        document,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}.edl"'},
    )


@router.post(
    "/edit-sequences/{sequence_id}/interchange/cmx3600",
    response_model=schemas.TimelineRevisionOut,
    status_code=201,
)
async def import_cmx3600(
    sequence_id: uuid.UUID,
    body: schemas.EdlImportIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    sequence = await session.get(EditSequence, sequence_id, with_for_update=True)
    if sequence is None:
        raise HTTPException(404, "sequence not found")
    current = await _current_revision(session, sequence)
    if current is None or current.revision != body.expected_revision:
        raise HTTPException(
            409,
            {
                "code": "timeline_conflict",
                "current_revision": current.revision if current else None,
            },
        )
    try:
        clips = interchange_svc.import_cmx3600(
            body.edl,
            frame_rate_num=sequence.frame_rate_num,
            frame_rate_den=sequence.frame_rate_den,
        )
        snapshot_data = timeline_svc.normalize_snapshot(
            dict(current.snapshot),
            frame_rate_num=sequence.frame_rate_num,
            frame_rate_den=sequence.frame_rate_den,
        )
    except (timeline_svc.TimelineValidationError, interchange_svc.InterchangeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    edit_project = await session.get(EditProject, sequence.edit_project_id)
    media_ids = {uuid.UUID(clip["media_file_id"]) for clip in clips}
    media_rows = {
        row.id: row
        for row in (
            await session.execute(sa.select(MediaFile).where(MediaFile.id.in_(media_ids)))
        ).scalars()
    }
    if set(media_rows) != media_ids or any(
        row.project_id != edit_project.project_id
        or row.kind not in {MediaKind.VIDEO, MediaKind.COMPOUND}
        for row in media_rows.values()
    ):
        raise HTTPException(422, "every EDL source must be video in the edit project")
    video_tracks = [track for track in snapshot_data["tracks"] if track.get("kind") == "video"]
    if not video_tracks:
        snapshot_data["tracks"].insert(
            0,
            {
                "id": str(uuid.uuid4()),
                "kind": "video",
                "name": "Video 1",
                "order": 0,
                "muted": False,
                "locked": False,
                "clips": clips,
                "automation": [],
            },
        )
    else:
        video_tracks[0]["clips"] = clips
    revision = await _create_revision(
        session,
        sequence,
        snapshot=schemas.TimelineSnapshot.model_validate(snapshot_data),
        author=actor.email,
        note=body.note.strip(),
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="timeline_edl_imported",
            entity_type="edit_sequence",
            entity_id=str(sequence.id),
            details={"revision_id": str(revision.id), "events": len(clips)},
        )
    )
    await session.commit()
    return revision


@router.get(
    "/edit-sequences/{sequence_id}/interchange/fcpxml",
    response_class=PlainTextResponse,
)
async def export_fcpxml(
    sequence_id: uuid.UUID,
    revision_id: uuid.UUID | None = Query(default=None),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    sequence = await session.get(EditSequence, sequence_id)
    if sequence is None:
        raise HTTPException(404, "sequence not found")
    revision = (
        await session.get(TimelineRevision, revision_id)
        if revision_id
        else await _current_revision(session, sequence)
    )
    if revision is None or revision.sequence_id != sequence.id:
        raise HTTPException(404, "timeline revision not found")
    try:
        snapshot = timeline_svc.normalize_snapshot(
            dict(revision.snapshot),
            frame_rate_num=sequence.frame_rate_num,
            frame_rate_den=sequence.frame_rate_den,
        )
        media_ids = {
            uuid.UUID(str(clip["media_file_id"]))
            for track in snapshot["tracks"]
            if track["kind"] == "video"
            for clip in track["clips"]
            if clip.get("enabled", True)
        }
        media_rows = {
            row.id: row
            for row in (
                await session.execute(sa.select(MediaFile).where(MediaFile.id.in_(media_ids)))
            ).scalars()
        }
        edit_project = await session.get(EditProject, sequence.edit_project_id)
        if set(media_rows) != media_ids or any(
            row.project_id != edit_project.project_id
            or row.kind not in {MediaKind.VIDEO, MediaKind.COMPOUND}
            for row in media_rows.values()
        ):
            raise interchange_svc.InterchangeError(
                "every FCPXML source must be video in the edit project"
            )
        document = interchange_svc.export_fcpxml(
            snapshot,
            title=sequence.name,
            frame_rate_num=sequence.frame_rate_num,
            frame_rate_den=sequence.frame_rate_den,
            width=sequence.width,
            height=sequence.height,
            media_names={
                str(row.id): row.original_filename or row.display_name
                for row in media_rows.values()
            },
        )
    except (timeline_svc.TimelineValidationError, interchange_svc.InterchangeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    session.add(
        AuditEvent(
            actor=actor.email,
            action="timeline_fcpxml_exported",
            entity_type="edit_sequence",
            entity_id=str(sequence.id),
            details={
                "revision_id": str(revision.id),
                "revision": revision.revision,
                "media_count": len(media_ids),
                "media_locations": "offline_relink_placeholders",
            },
        )
    )
    await session.commit()
    filename = re.sub(r"[^A-Za-z0-9._-]+", "-", sequence.name).strip("-") or "sequence"
    return PlainTextResponse(
        document,
        media_type="application/xml",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}.fcpxml"',
            "X-Studio-Interchange": "fcpxml-1.10-offline-relink",
        },
    )


@router.post(
    "/edit-sequences/{sequence_id}/interchange/fcpxml",
    response_model=schemas.TimelineRevisionOut,
    status_code=201,
)
async def import_fcpxml(
    sequence_id: uuid.UUID,
    body: schemas.FcpxmlImportIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    sequence = await session.get(EditSequence, sequence_id, with_for_update=True)
    if sequence is None:
        raise HTTPException(404, "sequence not found")
    current = await _current_revision(session, sequence)
    if current is None or current.revision != body.expected_revision:
        raise HTTPException(
            409,
            {
                "code": "timeline_conflict",
                "current_revision": current.revision if current else None,
            },
        )
    try:
        clips = interchange_svc.import_fcpxml(
            body.fcpxml,
            frame_rate_num=sequence.frame_rate_num,
            frame_rate_den=sequence.frame_rate_den,
            source_map={key: str(value) for key, value in body.source_map.items()},
        )
        snapshot_data = timeline_svc.normalize_snapshot(
            dict(current.snapshot),
            frame_rate_num=sequence.frame_rate_num,
            frame_rate_den=sequence.frame_rate_den,
        )
    except (timeline_svc.TimelineValidationError, interchange_svc.InterchangeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    edit_project = await session.get(EditProject, sequence.edit_project_id)
    media_ids = {uuid.UUID(clip["media_file_id"]) for clip in clips}
    media_rows = {
        row.id: row
        for row in (
            await session.execute(sa.select(MediaFile).where(MediaFile.id.in_(media_ids)))
        ).scalars()
    }
    if set(media_rows) != media_ids or any(
        row.project_id != edit_project.project_id
        or row.kind not in {MediaKind.VIDEO, MediaKind.COMPOUND}
        for row in media_rows.values()
    ):
        raise HTTPException(422, "every FCPXML source must be video in the edit project")
    video_tracks = [track for track in snapshot_data["tracks"] if track.get("kind") == "video"]
    if not video_tracks:
        snapshot_data["tracks"].insert(
            0,
            {
                "id": str(uuid.uuid4()),
                "kind": "video",
                "name": "Video 1",
                "order": 0,
                "muted": False,
                "locked": False,
                "clips": clips,
                "automation": [],
            },
        )
    else:
        video_tracks[0]["clips"] = clips
    revision = await _create_revision(
        session,
        sequence,
        snapshot=schemas.TimelineSnapshot.model_validate(snapshot_data),
        author=actor.email,
        note=body.note.strip(),
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="timeline_fcpxml_imported",
            entity_type="edit_sequence",
            entity_id=str(sequence.id),
            details={
                "revision_id": str(revision.id),
                "events": len(clips),
                "source_map_count": len(body.source_map),
            },
        )
    )
    await session.commit()
    return revision


@router.post(
    "/edit-sequences/{sequence_id}/render",
    response_model=schemas.JobOut,
    status_code=201,
)
async def render_sequence(
    sequence_id: uuid.UUID,
    body: schemas.SequenceRenderIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    sequence = await session.get(EditSequence, sequence_id)
    if sequence is None:
        raise HTTPException(404, "sequence not found")
    edit_project = await session.get(EditProject, sequence.edit_project_id)
    revision = (
        await session.get(TimelineRevision, body.revision_id)
        if body.revision_id
        else await _current_revision(session, sequence)
    )
    if revision is None or revision.sequence_id != sequence.id:
        raise HTTPException(404, "timeline revision not found")
    source_snapshot = schemas.TimelineSnapshot.model_validate(revision.snapshot)
    try:
        normalized_snapshot = schemas.TimelineSnapshot.model_validate(
            timeline_svc.normalize_snapshot(
                _snapshot_payload(source_snapshot),
                frame_rate_num=sequence.frame_rate_num,
                frame_rate_den=sequence.frame_rate_den,
            )
        )
        scoped_payload, render_scope = timeline_svc.scope_snapshot(
            normalized_snapshot.model_dump(mode="json"),
            scope_type=body.scope_type,
            scope_id=str(body.scope_id) if body.scope_id is not None else None,
        )
        snapshot = schemas.TimelineSnapshot.model_validate(scoped_payload)
    except timeline_svc.TimelineValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    profile = render_presets.get_preset(body.preset)
    if body.caption_mode == "burn_in":
        if profile.output_kind != "video":
            raise HTTPException(422, "burned-in captions require a video delivery preset")
        if not snapshot.captions:
            raise HTTPException(422, "burned-in caption delivery requires at least one cue")
        caption_report = caption_qa.evaluate_timeline_captions(
            [caption.model_dump(mode="json") for caption in snapshot.captions],
            frame_rate_num=sequence.frame_rate_num,
            frame_rate_den=sequence.frame_rate_den,
        )
        if not caption_report["passed"]:
            raise HTTPException(
                422,
                {
                    "code": "caption_qa_failed",
                    "message": "burned-in captions must pass delivery QA",
                    "report": caption_report,
                },
            )
    video_tracks = [track for track in snapshot.tracks if track.kind == "video" and not track.muted]
    if not video_tracks:
        raise HTTPException(422, "sequence has no active video track")
    enabled_clips = [clip for clip in video_tracks[0].clips if clip.enabled]
    if not enabled_clips:
        raise HTTPException(422, "sequence has no enabled video clips")
    if any(
        clip.transition_in.type != "cut" or clip.transition_out.type != "cut"
        for clip in enabled_clips
    ):
        raise HTTPException(
            422,
            "this render preset currently supports cut transitions only",
        )
    try:
        for clip in enabled_clips:
            timeline_svc.renderable_clip_effects(
                [effect.model_dump(mode="json") for effect in clip.effects]
            )
    except timeline_svc.TimelineValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    media_ids = {clip.media_file_id for clip in enabled_clips}
    media_rows = {
        row.id: row
        for row in (
            await session.execute(sa.select(MediaFile).where(MediaFile.id.in_(media_ids)))
        ).scalars()
    }
    if set(media_rows) != media_ids or any(
        row.project_id != edit_project.project_id
        or row.kind not in {MediaKind.VIDEO, MediaKind.COMPOUND}
        for row in media_rows.values()
    ):
        raise HTTPException(422, "every video clip must belong to the edit project")
    resolved_assets: dict[str, str] = {}
    for clip in enabled_clips:
        media = media_rows[clip.media_file_id]
        source_duration_frames = timeline_svc.milliseconds_to_frames(
            media.duration_ms or 0,
            sequence.frame_rate_num,
            sequence.frame_rate_den,
        )
        if clip.source_end_frame > source_duration_frames:
            raise HTTPException(422, f"clip {clip.id} exceeds its source duration")
        asset = await session.get(Asset, clip.asset_id) if clip.asset_id else None
        if asset is None:
            asset = await assets_svc.latest_of_kind(
                session,
                media.id,
                AssetKind.VIDEO_PROXY,
            ) or await assets_svc.latest_of_kind(session, media.id, AssetKind.SOURCE)
        if asset is None or asset.media_file_id != media.id:
            raise HTTPException(422, f"clip {clip.id} has no available source asset")
        resolved_assets[str(clip.id)] = str(asset.id)

    job = await queue.enqueue(
        session,
        type=JobType.RENDER_SEQUENCE,
        lane=Lane.CPU,
        payload={
            "sequence_id": str(sequence.id),
            "revision_id": str(revision.id),
            # Preserve the immutable source payload for worker-side hash validation.
            # The worker independently normalizes v1 revisions onto the frame grid.
            "snapshot": dict(revision.snapshot),
            "resolved_assets": resolved_assets,
            "preset": body.preset,
            "caption_mode": body.caption_mode,
            "reason": body.reason.strip(),
            "render_scope": render_scope,
        },
        project_id=edit_project.project_id,
    )
    await session.commit()
    return job
