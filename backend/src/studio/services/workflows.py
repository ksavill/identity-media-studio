"""Durable, allow-listed workflow recipes and timezone-aware cron scheduling."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from studio import events
from studio.core.logging import get_logger
from studio.db.models import (
    AssetKind,
    AuditEvent,
    Job,
    JobStatus,
    JobType,
    Lane,
    MediaFile,
    MediaKind,
    MediaStatus,
    Project,
    SegmentRevision,
    WorkflowRecipe,
    WorkflowRun,
    WorkflowRunStep,
    WorkflowSchedule,
)
from studio.jobs import queue
from studio.services import (
    assets as assets_svc,
)
from studio.services.transcription import job_includes_transcription

log = get_logger("studio.workflows")

RESTORATION_PRESETS = {
    "denoise_audio": "denoise",
    "dereverb_audio": "dereverb",
    "declip_audio": "declip",
    "remove_audio_hum": "remove_hum",
    "cleanup_dialogue": "dialogue_cleanup",
    "restore_audio": "full_restoration",
}
LOUDNESS_PRESETS = {
    "normalize_podcast": "podcast",
    "normalize_streaming": "streaming",
    "normalize_broadcast": "broadcast",
    "normalize_dialogue": "dialogue",
}
MEDIA_PRESETS: dict[str, tuple[JobType, Lane]] = {
    "isolate": (JobType.SEPARATE, Lane.GPU),
    "diarize": (JobType.DIARIZE, Lane.GPU),
    "transcribe": (JobType.TRANSCRIBE, Lane.GPU),
    "diarize_transcribe": (JobType.DIARIZE_TRANSCRIBE, Lane.GPU),
    **{
        preset: (JobType.RESTORE_AUDIO, Lane.CPU)
        for preset in RESTORATION_PRESETS
    },
    **{
        preset: (JobType.NORMALIZE_AUDIO, Lane.CPU)
        for preset in LOUDNESS_PRESETS
    },
    "analyze_audio_events": (JobType.ANALYZE_AUDIO_EVENTS, Lane.GPU),
    "analyze_transcript_safety": (
        JobType.ANALYZE_TRANSCRIPT_SAFETY,
        Lane.CPU,
    ),
    "translate_transcript": (JobType.TRANSLATE_TRANSCRIPT, Lane.GPU),
    "export_speakers": (JobType.EXPORT_SPEAKERS, Lane.CPU),
    "analyze_faces": (JobType.ANALYZE_PHOTO, Lane.GPU),
    "analyze_video_faces": (JobType.ANALYZE_VIDEO, Lane.GPU),
}
PROJECT_PRESETS: dict[str, tuple[JobType, Lane]] = {
    "match_speakers": (JobType.MATCH_SPEAKERS, Lane.GPU),
}
TERMINAL_RUN_STATUSES = {
    "succeeded",
    "completed_with_errors",
    "failed",
    "canceled",
}
TERMINAL_JOB_STATUSES = {
    JobStatus.SUCCEEDED,
    JobStatus.FAILED,
    JobStatus.CANCELED,
}


class WorkflowValidationError(ValueError):
    """A recipe, target, or schedule cannot safely be executed."""


def _field_values(
    expression: str,
    *,
    minimum: int,
    maximum: int,
    sunday_alias: bool = False,
) -> tuple[set[int], bool]:
    if not expression:
        raise WorkflowValidationError("cron field cannot be empty")
    wildcard = expression == "*"
    values: set[int] = set()
    for item in expression.split(","):
        if not item:
            raise WorkflowValidationError("cron list contains an empty item")
        base, separator, step_text = item.partition("/")
        step = 1
        if separator:
            try:
                step = int(step_text)
            except ValueError:
                raise WorkflowValidationError("cron step must be an integer") from None
            if step <= 0:
                raise WorkflowValidationError("cron step must be positive")
        if base == "*":
            start, end = minimum, maximum
        elif "-" in base:
            start_text, end_text = base.split("-", 1)
            try:
                start, end = int(start_text), int(end_text)
            except ValueError:
                raise WorkflowValidationError("cron range must contain integers") from None
        else:
            try:
                start = end = int(base)
            except ValueError:
                raise WorkflowValidationError("cron field must contain integers") from None
        allowed_maximum = 7 if sunday_alias else maximum
        if start < minimum or end > allowed_maximum or end < start:
            raise WorkflowValidationError(
                f"cron value must be between {minimum} and {allowed_maximum}"
            )
        values.update(range(start, end + 1, step))
    if sunday_alias and 7 in values:
        values.remove(7)
        values.add(0)
    return values, wildcard


def parse_cron(expression: str) -> tuple[tuple[set[int], bool], ...]:
    """Parse a five-field cron expression with lists, ranges, and step values."""
    parts = expression.strip().split()
    if len(parts) != 5:
        raise WorkflowValidationError(
            "cron expression must contain minute hour day-of-month month day-of-week"
        )
    minute = _field_values(parts[0], minimum=0, maximum=59)
    hour = _field_values(parts[1], minimum=0, maximum=23)
    day = _field_values(parts[2], minimum=1, maximum=31)
    month = _field_values(parts[3], minimum=1, maximum=12)
    weekday = _field_values(parts[4], minimum=0, maximum=6, sunday_alias=True)
    return minute, hour, day, month, weekday


def validate_timezone(name: str) -> str:
    normalized = name.strip()
    try:
        ZoneInfo(normalized)
    except (ZoneInfoNotFoundError, ValueError):
        raise WorkflowValidationError(f"unknown IANA timezone {normalized!r}") from None
    return normalized


def next_cron_after(
    expression: str,
    timezone: str,
    after: datetime,
) -> datetime:
    """Return the next UTC occurrence, preserving cron behavior across DST."""
    minute, hour, day, month, weekday = parse_cron(expression)
    zone = ZoneInfo(validate_timezone(timezone))
    if after.tzinfo is None:
        after = after.replace(tzinfo=UTC)
    candidate = after.astimezone(UTC).replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(2 * 366 * 24 * 60):
        local = candidate.astimezone(zone)
        cron_weekday = (local.weekday() + 1) % 7
        day_matches = local.day in day[0]
        weekday_matches = cron_weekday in weekday[0]
        if day[1] or weekday[1]:
            calendar_day_matches = day_matches and weekday_matches
        else:
            calendar_day_matches = day_matches or weekday_matches
        if (
            local.minute in minute[0]
            and local.hour in hour[0]
            and local.month in month[0]
            and calendar_day_matches
        ):
            return candidate
        candidate += timedelta(minutes=1)
    raise WorkflowValidationError("cron expression has no occurrence in the next two years")


def validate_recipe_steps(steps: list[dict]) -> None:
    if not 1 <= len(steps) <= 20:
        raise WorkflowValidationError("workflow recipes require between 1 and 20 steps")
    keys: set[str] = set()
    for step in steps:
        key = str(step.get("key") or "")
        action = step.get("action")
        preset = step.get("preset")
        if not key or key in keys:
            raise WorkflowValidationError("workflow step keys must be present and unique")
        keys.add(key)
        allowed = MEDIA_PRESETS if action == "process_media" else PROJECT_PRESETS
        if action not in {"process_media", "process_project"} or preset not in allowed:
            raise WorkflowValidationError(
                f"workflow step {key!r} uses an unsupported action or preset"
            )


async def validate_target(
    session: AsyncSession,
    recipe: WorkflowRecipe,
    media_file_id: uuid.UUID | None,
) -> MediaFile | None:
    project = await session.get(Project, recipe.project_id)
    if project is None:
        raise WorkflowValidationError("workflow project is unavailable")
    requires_media = any(step.get("action") == "process_media" for step in recipe.steps)
    media = await session.get(MediaFile, media_file_id) if media_file_id else None
    if requires_media and media is None:
        raise WorkflowValidationError("this workflow requires a target media file")
    if media is not None and media.project_id != recipe.project_id:
        raise WorkflowValidationError("target media does not belong to the recipe project")
    return media


async def create_run(
    session: AsyncSession,
    recipe: WorkflowRecipe,
    *,
    media_file_id: uuid.UUID | None,
    trigger: str,
    actor: str,
    schedule_id: uuid.UUID | None = None,
    scheduled_for: datetime | None = None,
    snapshot: dict | None = None,
) -> WorkflowRun:
    validate_recipe_steps(recipe.steps)
    await validate_target(session, recipe, media_file_id)
    recipe_snapshot = snapshot or {
        "schema": "identity-media-studio.workflow-recipe.v1",
        "recipe_id": str(recipe.id),
        "project_id": str(recipe.project_id),
        "name": recipe.name,
        "description": recipe.description,
        "version": recipe.version,
        "steps": recipe.steps,
    }
    run = WorkflowRun(
        recipe_id=recipe.id,
        schedule_id=schedule_id,
        project_id=recipe.project_id,
        media_file_id=media_file_id,
        trigger=trigger,
        status="queued",
        recipe_snapshot=recipe_snapshot,
        created_by=actor,
        scheduled_for=scheduled_for,
    )
    session.add(run)
    await session.flush()
    for order, definition in enumerate(recipe_snapshot["steps"]):
        session.add(
            WorkflowRunStep(
                run_id=run.id,
                step_order=order,
                step_key=definition["key"],
                name=definition["name"],
                action=definition["action"],
                preset=definition["preset"],
                parameters=dict(definition.get("params") or {}),
                continue_on_error=bool(definition.get("continue_on_error")),
                status="pending",
            )
        )
    session.add(
        AuditEvent(
            actor=actor,
            action="workflow_run_created",
            entity_type="workflow_run",
            entity_id=str(run.id),
            details={
                "recipe_id": str(recipe.id),
                "recipe_version": recipe.version,
                "schedule_id": str(schedule_id) if schedule_id else None,
                "media_file_id": str(media_file_id) if media_file_id else None,
                "trigger": trigger,
            },
        )
    )
    await events.emit(
        session,
        "workflow",
        run_id=str(run.id),
        recipe_id=str(recipe.id),
        schedule_id=str(schedule_id) if schedule_id else None,
        status=run.status,
        trigger=trigger,
    )
    return run


async def retry_run(
    session: AsyncSession,
    prior: WorkflowRun,
    *,
    actor: str,
) -> WorkflowRun:
    if prior.status not in TERMINAL_RUN_STATUSES:
        raise WorkflowValidationError("only a terminal workflow run can be retried")
    recipe = await session.get(WorkflowRecipe, prior.recipe_id) if prior.recipe_id else None
    if recipe is None:
        raise WorkflowValidationError("the workflow recipe is no longer available")
    return await create_run(
        session,
        recipe,
        media_file_id=prior.media_file_id,
        trigger="retry",
        actor=actor,
        snapshot=prior.recipe_snapshot,
    )


async def trigger_due_schedules(
    session: AsyncSession,
    *,
    now: datetime | None = None,
    limit: int = 25,
) -> int:
    now = now or datetime.now(UTC)
    schedules = list(
        (
            await session.execute(
                sa.select(WorkflowSchedule)
                .where(
                    WorkflowSchedule.is_active.is_(True),
                    WorkflowSchedule.next_run_at.is_not(None),
                    WorkflowSchedule.next_run_at <= now,
                )
                .order_by(WorkflowSchedule.next_run_at.asc())
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    created = 0
    for schedule in schedules:
        recipe = await session.get(WorkflowRecipe, schedule.recipe_id)
        occurrence = schedule.next_run_at
        if recipe is None or not recipe.is_active:
            schedule.is_active = False
            schedule.next_run_at = None
            schedule.last_status = "disabled"
            schedule.last_error = "recipe is unavailable or inactive"
            continue
        try:
            await create_run(
                session,
                recipe,
                media_file_id=schedule.target_media_id,
                trigger="scheduled",
                actor=f"schedule:{schedule.id}",
                schedule_id=schedule.id,
                scheduled_for=occurrence,
            )
            schedule.last_run_at = now
            schedule.last_status = "queued"
            schedule.last_error = ""
            created += 1
        except WorkflowValidationError as exc:
            schedule.last_run_at = now
            schedule.last_status = "failed"
            schedule.last_error = str(exc)[:2000]
            schedule.consecutive_failures += 1
        schedule.next_run_at = next_cron_after(
            schedule.cron_expression,
            schedule.timezone,
            max(now, occurrence or now),
        )
    return created


async def _enqueue_step(
    session: AsyncSession,
    run: WorkflowRun,
    step: WorkflowRunStep,
) -> Job:
    params = dict(step.parameters or {})
    if step.action == "process_media":
        if step.preset not in MEDIA_PRESETS:
            raise WorkflowValidationError(f"unsupported media preset {step.preset!r}")
        media = await session.get(MediaFile, run.media_file_id)
        if media is None:
            raise WorkflowValidationError("workflow target media is unavailable")
        if media.project_id != run.project_id:
            raise WorkflowValidationError("workflow target media changed projects")
        if media.status != MediaStatus.READY:
            raise WorkflowValidationError(
                f"workflow target media is {media.status.value}, not ready"
            )
        job_type, lane = MEDIA_PRESETS[step.preset]
        if step.preset == "export_speakers":
            revision = (
                await session.get(SegmentRevision, media.current_revision_id)
                if media.current_revision_id
                else None
            )
            if revision is None or not revision.has_diarization:
                raise WorkflowValidationError(
                    "diarization must complete before automated speaker export"
                )
        if job_type == JobType.RESTORE_AUDIO:
            if media.kind not in {
                MediaKind.AUDIO,
                MediaKind.VIDEO,
                MediaKind.COMPOUND,
            }:
                raise WorkflowValidationError(
                    "audio restoration requires media with audio"
                )
            master = await assets_svc.latest_of_kind(
                session,
                media.id,
                AssetKind.MASTER_WAV,
            )
            if master is None:
                raise WorkflowValidationError(
                    "audio restoration requires an ingested audio master"
                )
            params["preset"] = RESTORATION_PRESETS[step.preset]
        if job_type == JobType.ANALYZE_AUDIO_EVENTS:
            if media.kind not in {
                MediaKind.AUDIO,
                MediaKind.VIDEO,
                MediaKind.COMPOUND,
            }:
                raise WorkflowValidationError(
                    "audio event analysis requires media with audio"
                )
            proxy = await assets_svc.latest_of_kind(
                session,
                media.id,
                AssetKind.PROXY_WAV,
            )
            if proxy is None:
                raise WorkflowValidationError(
                    "audio event analysis requires an ingested proxy"
                )
        if job_type == JobType.ANALYZE_TRANSCRIPT_SAFETY:
            revision = (
                await session.get(SegmentRevision, media.current_revision_id)
                if media.current_revision_id
                else None
            )
            if revision is None or not revision.has_transcription:
                raise WorkflowValidationError(
                    "transcript safety analysis requires a current transcript"
                )
        if job_type == JobType.TRANSLATE_TRANSCRIPT:
            revision = (
                await session.get(SegmentRevision, media.current_revision_id)
                if media.current_revision_id
                else None
            )
            if revision is None or not revision.has_transcription:
                raise WorkflowValidationError(
                    "translation requires a current transcript"
                )
        if job_type == JobType.NORMALIZE_AUDIO:
            if media.kind not in {
                MediaKind.AUDIO,
                MediaKind.VIDEO,
                MediaKind.COMPOUND,
            }:
                raise WorkflowValidationError(
                    "loudness normalization requires media with audio"
                )
            master = await assets_svc.latest_of_kind(
                session,
                media.id,
                AssetKind.MASTER_WAV,
            )
            if master is None:
                raise WorkflowValidationError(
                    "loudness normalization requires an ingested audio master"
                )
            params["preset"] = LOUDNESS_PRESETS[step.preset]
        active = list(
            (
                await session.execute(
                    sa.select(Job).where(
                        Job.media_file_id == media.id,
                        Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                    )
                )
            ).scalars()
        )
        if job_type in {
            JobType.TRANSCRIBE,
            JobType.DIARIZE_TRANSCRIBE,
        } and any(job_includes_transcription(job) for job in active):
            raise WorkflowValidationError("transcription is already queued for target media")
        if any(job.type == job_type for job in active):
            raise WorkflowValidationError(f"{step.preset} is already queued for target media")
        return await queue.enqueue(
            session,
            type=job_type,
            lane=lane,
            payload={
                "media_file_id": str(media.id),
                "params": params,
                **(
                    {"loudness_preset": LOUDNESS_PRESETS[step.preset]}
                    if job_type == JobType.NORMALIZE_AUDIO
                    else {}
                ),
            },
            project_id=run.project_id,
            media_file_id=media.id,
        )
    if step.action == "process_project":
        if step.preset not in PROJECT_PRESETS:
            raise WorkflowValidationError(f"unsupported project preset {step.preset!r}")
        if await session.get(Project, run.project_id) is None:
            raise WorkflowValidationError("workflow project is unavailable")
        job_type, lane = PROJECT_PRESETS[step.preset]
        return await queue.enqueue(
            session,
            type=job_type,
            lane=lane,
            payload={"project_id": str(run.project_id), "params": params},
            project_id=run.project_id,
        )
    raise WorkflowValidationError(f"unsupported workflow action {step.action!r}")


async def _finish_run(
    session: AsyncSession,
    run: WorkflowRun,
    status: str,
    *,
    error: str = "",
) -> None:
    now = datetime.now(UTC)
    run.status = status
    run.finished_at = now
    run.error = error[:2000]
    if run.schedule_id:
        schedule = await session.get(WorkflowSchedule, run.schedule_id)
        if schedule is not None:
            schedule.last_run_at = now
            schedule.last_status = status
            schedule.last_error = run.error
            if status == "succeeded":
                schedule.consecutive_failures = 0
            elif status in {"failed", "completed_with_errors"}:
                schedule.consecutive_failures += 1
    session.add(
        AuditEvent(
            actor="workflow-dispatcher",
            action="workflow_run_finished",
            entity_type="workflow_run",
            entity_id=str(run.id),
            details={"status": status, "error": run.error},
        )
    )
    await events.emit(
        session,
        "workflow",
        run_id=str(run.id),
        recipe_id=str(run.recipe_id) if run.recipe_id else None,
        schedule_id=str(run.schedule_id) if run.schedule_id else None,
        status=status,
        error=run.error,
    )


async def advance_runs(
    session: AsyncSession,
    *,
    limit: int = 50,
) -> int:
    runs = list(
        (
            await session.execute(
                sa.select(WorkflowRun)
                .where(WorkflowRun.status.in_(("queued", "running")))
                .order_by(WorkflowRun.created_at.asc())
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    changed = 0
    for run in runs:
        steps = list(
            (
                await session.execute(
                    sa.select(WorkflowRunStep)
                    .where(WorkflowRunStep.run_id == run.id)
                    .order_by(WorkflowRunStep.step_order.asc())
                )
            ).scalars()
        )
        if not steps:
            await _finish_run(session, run, "failed", error="workflow has no steps")
            changed += 1
            continue
        while True:
            current = next(
                (step for step in steps if step.status in {"pending", "running"}),
                None,
            )
            if current is None:
                status = (
                    "completed_with_errors"
                    if any(step.status == "failed" for step in steps)
                    else "succeeded"
                )
                await _finish_run(session, run, status)
                changed += 1
                break
            if current.status == "running":
                job = await session.get(Job, current.job_id) if current.job_id else None
                if job is None:
                    current.status = "failed"
                    current.finished_at = datetime.now(UTC)
                    current.error = "workflow child job is unavailable"
                    changed += 1
                elif job.status not in TERMINAL_JOB_STATUSES:
                    break
                elif job.status == JobStatus.SUCCEEDED:
                    current.status = "succeeded"
                    current.finished_at = job.finished_at or datetime.now(UTC)
                    current.error = ""
                    changed += 1
                    continue
                else:
                    current.status = "canceled" if job.status == JobStatus.CANCELED else "failed"
                    current.finished_at = job.finished_at or datetime.now(UTC)
                    current.error = (job.error or f"child job {job.status.value}")[:2000]
                    changed += 1
                if current.continue_on_error:
                    continue
                await _finish_run(session, run, "failed", error=current.error)
                break
            try:
                job = await _enqueue_step(session, run, current)
            except Exception as exc:
                current.status = "failed"
                current.finished_at = datetime.now(UTC)
                current.error = str(exc)[:2000]
                changed += 1
                if current.continue_on_error:
                    continue
                await _finish_run(session, run, "failed", error=current.error)
                break
            now = datetime.now(UTC)
            current.status = "running"
            current.job_id = job.id
            current.started_at = now
            run.status = "running"
            run.started_at = run.started_at or now
            session.add(
                AuditEvent(
                    actor=run.created_by,
                    action="workflow_step_queued",
                    entity_type="workflow_run_step",
                    entity_id=str(current.id),
                    details={
                        "run_id": str(run.id),
                        "step_key": current.step_key,
                        "job_id": str(job.id),
                        "preset": current.preset,
                    },
                )
            )
            await events.emit(
                session,
                "workflow",
                run_id=str(run.id),
                step_id=str(current.id),
                step_key=current.step_key,
                job_id=str(job.id),
                status="running",
            )
            changed += 1
            break
    return changed


async def cancel_run(
    session: AsyncSession,
    run: WorkflowRun,
    *,
    actor: str,
) -> WorkflowRun:
    if run.status in TERMINAL_RUN_STATUSES:
        raise WorkflowValidationError("workflow run is already terminal")
    current = await session.scalar(
        sa.select(WorkflowRunStep).where(
            WorkflowRunStep.run_id == run.id,
            WorkflowRunStep.status == "running",
        )
    )
    if current and current.job_id:
        await queue.cancel(session, current.job_id)
        current.status = "canceled"
        current.finished_at = datetime.now(UTC)
        current.error = f"canceled by {actor}"
    pending = list(
        (
            await session.execute(
                sa.select(WorkflowRunStep).where(
                    WorkflowRunStep.run_id == run.id,
                    WorkflowRunStep.status == "pending",
                )
            )
        ).scalars()
    )
    for step in pending:
        step.status = "canceled"
        step.finished_at = datetime.now(UTC)
        step.error = f"canceled by {actor}"
    await _finish_run(session, run, "canceled", error=f"canceled by {actor}")
    return run


class WorkflowDispatcher:
    """Worker-side scheduler and sequential workflow state machine."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        poll_seconds: float = 2.0,
    ):
        self.session_factory = session_factory
        self.poll_seconds = max(0.25, poll_seconds)

    async def dispatch_once(self, *, now: datetime | None = None) -> bool:
        async with self.session_factory() as session:
            scheduled = await trigger_due_schedules(session, now=now)
            advanced = await advance_runs(session)
            await session.commit()
        return bool(scheduled or advanced)

    async def run(self) -> None:
        while True:
            try:
                await self.dispatch_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("workflow dispatcher iteration failed")
            await asyncio.sleep(self.poll_seconds)
