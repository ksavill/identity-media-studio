"""Attributed project review threads, comments, assignments, and state history."""

import uuid
from datetime import datetime

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_session, require_user
from studio.db.models import (
    AuditEvent,
    EditProject,
    EditSequence,
    Identity,
    MediaFile,
    Project,
    ReviewActivity,
    ReviewComment,
    ReviewState,
    ReviewThread,
    User,
)

router = APIRouter(tags=["reviews"], dependencies=[Depends(require_user)])

_TRANSITIONS = {
    ReviewState.DRAFT: {ReviewState.NEEDS_REVIEW},
    ReviewState.NEEDS_REVIEW: {
        ReviewState.DRAFT,
        ReviewState.REVIEWED,
        ReviewState.REJECTED,
    },
    ReviewState.REVIEWED: {ReviewState.NEEDS_REVIEW, ReviewState.PUBLISHED},
    ReviewState.REJECTED: {ReviewState.DRAFT, ReviewState.NEEDS_REVIEW},
    ReviewState.PUBLISHED: {ReviewState.NEEDS_REVIEW},
}


async def _active_user(session: AsyncSession, email: str | None) -> str | None:
    if not email:
        return None
    normalized = email.strip().casefold()
    user = (
        await session.execute(
            sa.select(User).where(
                sa.func.lower(User.email) == normalized,
                User.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(422, f"active user {normalized!r} was not found")
    return user.email


async def _thread_out(
    session: AsyncSession,
    thread: ReviewThread,
) -> schemas.ReviewThreadOut:
    comment_count, activity_count = (
        await session.execute(
            sa.select(
                sa.select(sa.func.count(ReviewComment.id))
                .where(ReviewComment.thread_id == thread.id)
                .scalar_subquery(),
                sa.select(sa.func.count(ReviewActivity.id))
                .where(ReviewActivity.thread_id == thread.id)
                .scalar_subquery(),
            )
        )
    ).one()
    return schemas.ReviewThreadOut(
        **schemas.ReviewThreadOut.model_validate(thread).model_dump(
            exclude={"comment_count", "activity_count"}
        ),
        comment_count=int(comment_count),
        activity_count=int(activity_count),
    )


async def _thread_or_404(
    session: AsyncSession,
    thread_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> ReviewThread:
    statement = sa.select(ReviewThread).where(ReviewThread.id == thread_id)
    if for_update:
        statement = statement.with_for_update()
    thread = (await session.execute(statement)).scalar_one_or_none()
    if thread is None:
        raise HTTPException(404, "review thread not found")
    return thread


@router.post("/reviews", response_model=schemas.ReviewThreadOut, status_code=201)
async def create_review(
    body: schemas.ReviewThreadCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    if await session.get(Project, body.project_id) is None:
        raise HTTPException(404, "project not found")
    media = None
    if body.media_file_id is not None:
        media = await session.get(MediaFile, body.media_file_id)
        if media is None or media.project_id != body.project_id:
            raise HTTPException(422, "review media must belong to the project")
        if (
            body.start_ms is not None
            and media.duration_ms is not None
            and (
                body.start_ms > media.duration_ms
                or (body.end_ms is not None and body.end_ms > media.duration_ms)
            )
        ):
            raise HTTPException(422, "review range exceeds media duration")
    if body.sequence_id is not None:
        sequence_project_id = (
            await session.execute(
                sa.select(EditProject.project_id)
                .join(EditSequence, EditSequence.edit_project_id == EditProject.id)
                .where(EditSequence.id == body.sequence_id)
            )
        ).scalar_one_or_none()
        if sequence_project_id != body.project_id:
            raise HTTPException(422, "review sequence must belong to the project")
    if body.identity_id is not None and await session.get(Identity, body.identity_id) is None:
        raise HTTPException(404, "identity not found")
    assigned_to = await _active_user(session, body.assigned_to)
    thread = ReviewThread(
        project_id=body.project_id,
        media_file_id=body.media_file_id,
        sequence_id=body.sequence_id,
        identity_id=body.identity_id,
        subject_type=body.subject_type.strip(),
        subject_id=body.subject_id,
        title=body.title.strip(),
        description=body.description.strip(),
        state=ReviewState(body.state),
        assigned_to=assigned_to,
        due_at=body.due_at,
        start_ms=body.start_ms,
        end_ms=body.end_ms,
        region=body.region.model_dump() if body.region is not None else None,
        created_by=actor.email,
        meta=body.meta,
    )
    session.add(thread)
    await session.flush()
    session.add(
        ReviewActivity(
            thread_id=thread.id,
            actor=actor.email,
            action="created",
            to_state=thread.state,
            details={
                "assigned_to": assigned_to,
                "start_ms": body.start_ms,
                "end_ms": body.end_ms,
                "region": (body.region.model_dump() if body.region is not None else None),
            },
        )
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="review_created",
            entity_type="review_thread",
            entity_id=str(thread.id),
            details={
                "project_id": str(thread.project_id),
                "state": thread.state.value,
                "assigned_to": assigned_to,
                "media_file_id": (str(thread.media_file_id) if thread.media_file_id else None),
                "sequence_id": str(thread.sequence_id) if thread.sequence_id else None,
                "start_ms": thread.start_ms,
                "end_ms": thread.end_ms,
                "region": thread.region,
            },
        )
    )
    await events.emit(
        session,
        "review",
        thread_id=str(thread.id),
        action="created",
        state=thread.state.value,
        assigned_to=assigned_to,
        actor=actor.email,
    )
    await session.commit()
    await session.refresh(thread)
    return await _thread_out(session, thread)


@router.get("/reviews", response_model=list[schemas.ReviewThreadOut])
async def list_reviews(
    project_id: uuid.UUID | None = None,
    media_file_id: uuid.UUID | None = None,
    sequence_id: uuid.UUID | None = None,
    identity_id: uuid.UUID | None = None,
    state: ReviewState | None = None,
    assigned_to: str | None = None,
    due_before: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
):
    statement = sa.select(ReviewThread)
    for column, value in (
        (ReviewThread.project_id, project_id),
        (ReviewThread.media_file_id, media_file_id),
        (ReviewThread.sequence_id, sequence_id),
        (ReviewThread.identity_id, identity_id),
        (ReviewThread.state, state),
    ):
        if value is not None:
            statement = statement.where(column == value)
    if assigned_to is not None:
        statement = statement.where(
            sa.func.lower(ReviewThread.assigned_to) == assigned_to.casefold()
        )
    if due_before is not None:
        statement = statement.where(ReviewThread.due_at <= due_before)
    threads = list(
        (
            await session.execute(
                statement.order_by(
                    ReviewThread.due_at.asc().nullslast(),
                    ReviewThread.updated_at.desc(),
                    ReviewThread.id.desc(),
                ).limit(limit)
            )
        ).scalars()
    )
    return [await _thread_out(session, thread) for thread in threads]


@router.get("/reviews/{thread_id}", response_model=schemas.ReviewThreadOut)
async def get_review(
    thread_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    return await _thread_out(session, await _thread_or_404(session, thread_id))


@router.patch("/reviews/{thread_id}", response_model=schemas.ReviewThreadOut)
async def patch_review(
    thread_id: uuid.UUID,
    body: schemas.ReviewThreadPatch,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    thread = await _thread_or_404(session, thread_id, for_update=True)
    if thread.version != body.expected_version:
        raise HTTPException(
            409,
            {
                "code": "review_version_conflict",
                "expected_version": body.expected_version,
                "current_version": thread.version,
            },
        )
    previous_state = thread.state
    next_state = ReviewState(body.state) if body.state is not None else previous_state
    if next_state != previous_state and next_state not in _TRANSITIONS[previous_state]:
        raise HTTPException(
            422,
            f"review cannot transition from {previous_state.value} to {next_state.value}",
        )
    previous_assignment = thread.assigned_to
    previous_region = thread.region
    if body.title is not None:
        thread.title = body.title.strip()
    if body.description is not None:
        thread.description = body.description.strip()
    if body.state is not None:
        thread.state = next_state
    if body.clear_assignment:
        thread.assigned_to = None
    elif body.assigned_to is not None:
        thread.assigned_to = await _active_user(session, body.assigned_to)
    if body.clear_due_at:
        thread.due_at = None
    elif body.due_at is not None:
        thread.due_at = body.due_at
    if body.clear_region:
        thread.region = None
    elif body.region is not None:
        if thread.media_file_id is None:
            raise HTTPException(422, "a normalized region requires review media")
        thread.region = body.region.model_dump()
    if body.meta is not None:
        thread.meta = body.meta
    thread.version += 1
    details = {
        "note": body.note.strip(),
        "previous_assignment": previous_assignment,
        "assigned_to": thread.assigned_to,
        "previous_region": previous_region,
        "region": thread.region,
        "version": thread.version,
    }
    session.add(
        ReviewActivity(
            thread_id=thread.id,
            actor=actor.email,
            action="state_changed" if next_state != previous_state else "updated",
            from_state=previous_state if next_state != previous_state else None,
            to_state=next_state if next_state != previous_state else None,
            details=details,
        )
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="review_updated",
            entity_type="review_thread",
            entity_id=str(thread.id),
            details={
                **details,
                "from_state": previous_state.value,
                "to_state": next_state.value,
            },
        )
    )
    await events.emit(
        session,
        "review",
        thread_id=str(thread.id),
        action="updated",
        state=next_state.value,
        assigned_to=thread.assigned_to,
        assignment_changed=previous_assignment != thread.assigned_to,
        state_changed=next_state != previous_state,
        actor=actor.email,
        version=thread.version,
    )
    await session.commit()
    await session.refresh(thread)
    return await _thread_out(session, thread)


@router.get(
    "/reviews/{thread_id}/comments",
    response_model=list[schemas.ReviewCommentOut],
)
async def list_review_comments(
    thread_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    await _thread_or_404(session, thread_id)
    return list(
        (
            await session.execute(
                sa.select(ReviewComment)
                .where(ReviewComment.thread_id == thread_id)
                .order_by(ReviewComment.created_at, ReviewComment.id)
            )
        ).scalars()
    )


@router.post(
    "/reviews/{thread_id}/comments",
    response_model=schemas.ReviewCommentOut,
    status_code=201,
)
async def create_review_comment(
    thread_id: uuid.UUID,
    body: schemas.ReviewCommentCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    thread = await _thread_or_404(session, thread_id, for_update=True)
    mentions = []
    for email in body.mentions:
        active_email = await _active_user(session, email)
        if active_email and active_email not in mentions:
            mentions.append(active_email)
    comment = ReviewComment(
        thread_id=thread.id,
        author=actor.email,
        body=body.body.strip(),
        mentions=mentions,
    )
    session.add(comment)
    thread.version += 1
    await session.flush()
    session.add(
        ReviewActivity(
            thread_id=thread.id,
            actor=actor.email,
            action="commented",
            details={
                "comment_id": str(comment.id),
                "mentions": mentions,
                "version": thread.version,
            },
        )
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="review_commented",
            entity_type="review_thread",
            entity_id=str(thread.id),
            details={"comment_id": str(comment.id), "mentions": mentions},
        )
    )
    await events.emit(
        session,
        "review",
        thread_id=str(thread.id),
        action="commented",
        comment_id=str(comment.id),
        mentions=mentions,
        assigned_to=thread.assigned_to,
        actor=actor.email,
    )
    await session.commit()
    return comment


@router.get(
    "/reviews/{thread_id}/activity",
    response_model=list[schemas.ReviewActivityOut],
)
async def list_review_activity(
    thread_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    await _thread_or_404(session, thread_id)
    return list(
        (
            await session.execute(
                sa.select(ReviewActivity)
                .where(ReviewActivity.thread_id == thread_id)
                .order_by(ReviewActivity.created_at, ReviewActivity.id)
            )
        ).scalars()
    )
