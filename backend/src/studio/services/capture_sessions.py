"""Lifecycle for browser recording and meeting/podcast capture."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.db.models import (
    AuditEvent,
    CaptureSession,
    CaptureStatus,
    MediaFile,
)


class CaptureSessionError(ValueError):
    pass


def _merge_stats(capture: CaptureSession, values: dict[str, Any]) -> None:
    stats = dict(capture.stats or {})
    for key in ("chunk_count", "recorded_bytes", "duration_ms"):
        value = values.get(key)
        if value is None:
            continue
        current = int(stats.get(key) or 0)
        if int(value) < current:
            raise CaptureSessionError(f"{key} cannot decrease")
        stats[key] = int(value)
    if values.get("mime_type"):
        stats["mime_type"] = str(values["mime_type"])
    if values.get("reason"):
        stats["reason"] = str(values["reason"])
    capture.stats = stats


_TRANSITIONS: dict[tuple[CaptureStatus, str], CaptureStatus] = {
    (CaptureStatus.DRAFT, "start"): CaptureStatus.RECORDING,
    (CaptureStatus.RECORDING, "pause"): CaptureStatus.PAUSED,
    (CaptureStatus.PAUSED, "resume"): CaptureStatus.RECORDING,
    (CaptureStatus.RECORDING, "stop"): CaptureStatus.STOPPED,
    (CaptureStatus.PAUSED, "stop"): CaptureStatus.STOPPED,
    (CaptureStatus.RECORDING, "fail"): CaptureStatus.FAILED,
    (CaptureStatus.PAUSED, "fail"): CaptureStatus.FAILED,
    (CaptureStatus.UPLOADING, "fail"): CaptureStatus.FAILED,
    (CaptureStatus.DRAFT, "abandon"): CaptureStatus.ABANDONED,
    (CaptureStatus.RECORDING, "abandon"): CaptureStatus.ABANDONED,
    (CaptureStatus.PAUSED, "abandon"): CaptureStatus.ABANDONED,
    (CaptureStatus.STOPPED, "abandon"): CaptureStatus.ABANDONED,
    (CaptureStatus.FAILED, "abandon"): CaptureStatus.ABANDONED,
    (CaptureStatus.UPLOADING, "abandon"): CaptureStatus.ABANDONED,
    (CaptureStatus.STOPPED, "upload_started"): CaptureStatus.UPLOADING,
    (CaptureStatus.FAILED, "upload_started"): CaptureStatus.UPLOADING,
    (CaptureStatus.UPLOADING, "upload_canceled"): CaptureStatus.STOPPED,
}


async def apply_event(
    session: AsyncSession,
    capture: CaptureSession,
    *,
    event: str,
    expected_version: int,
    actor: str,
    values: dict[str, Any] | None = None,
) -> CaptureSession:
    if capture.version != expected_version:
        raise CaptureSessionError(
            f"capture session version is {capture.version}, not {expected_version}"
        )
    values = dict(values or {})
    if event == "heartbeat":
        if capture.status not in {
            CaptureStatus.RECORDING,
            CaptureStatus.PAUSED,
            CaptureStatus.UPLOADING,
        }:
            raise CaptureSessionError(
                f"heartbeat is not valid while capture is {capture.status.value}"
            )
        target = capture.status
    else:
        target = _TRANSITIONS.get((capture.status, event))
        if target is None:
            raise CaptureSessionError(
                f"{event} is not valid while capture is {capture.status.value}"
            )
    previous = capture.status
    now = datetime.now(UTC)
    _merge_stats(capture, values)
    capture.status = target
    capture.version += 1
    if event == "start":
        capture.started_at = now
    elif event == "stop":
        capture.stopped_at = now
    session.add(
        AuditEvent(
            actor=actor,
            action=f"capture_session_{event}",
            entity_type="capture_session",
            entity_id=str(capture.id),
            details={
                "project_id": str(capture.project_id),
                "from_status": previous.value,
                "to_status": target.value,
                "version": capture.version,
                "chunk_count": (capture.stats or {}).get("chunk_count"),
                "recorded_bytes": (capture.stats or {}).get("recorded_bytes"),
                "duration_ms": (capture.stats or {}).get("duration_ms"),
                "participant_count": len(capture.participants),
            },
        )
    )
    await events.emit(
        session,
        "capture",
        capture_session_id=str(capture.id),
        project_id=str(capture.project_id),
        status=capture.status.value,
        version=capture.version,
    )
    await session.flush()
    return capture


async def link_completed_media(
    session: AsyncSession,
    capture: CaptureSession,
    media: MediaFile,
    *,
    actor: str,
    upload_id: uuid.UUID,
) -> None:
    if capture.project_id != media.project_id:
        raise CaptureSessionError("capture and media must belong to the same project")
    if capture.status != CaptureStatus.UPLOADING:
        raise CaptureSessionError(
            f"capture cannot complete while it is {capture.status.value}"
        )
    if capture.media_file_id is not None:
        raise CaptureSessionError("capture already has linked media")
    now = datetime.now(UTC)
    capture.media_file_id = media.id
    capture.status = CaptureStatus.COMPLETED
    capture.completed_at = now
    capture.version += 1
    capture.stats = {
        **(capture.stats or {}),
        "upload_id": str(upload_id),
        "media_file_id": str(media.id),
        "sha256": media.sha256,
        "size_bytes": media.size_bytes,
    }
    session.add(
        AuditEvent(
            actor=actor,
            action="capture_session_completed",
            entity_type="capture_session",
            entity_id=str(capture.id),
            details={
                "project_id": str(capture.project_id),
                "media_file_id": str(media.id),
                "sha256": media.sha256,
                "size_bytes": media.size_bytes,
                "version": capture.version,
            },
        )
    )
    await events.emit(
        session,
        "capture",
        capture_session_id=str(capture.id),
        project_id=str(capture.project_id),
        media_file_id=str(media.id),
        status=capture.status.value,
        version=capture.version,
    )
