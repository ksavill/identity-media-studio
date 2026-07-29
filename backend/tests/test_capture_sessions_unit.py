import uuid
from unittest.mock import AsyncMock

import pytest

from studio.db.models import (
    CaptureKind,
    CaptureSession,
    CaptureStatus,
    MediaFile,
)
from studio.services import capture_sessions


class FakeSession:
    def __init__(self):
        self.added = []

    def add(self, value):
        self.added.append(value)

    async def flush(self):
        return None


def capture() -> CaptureSession:
    return CaptureSession(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        title="Test podcast",
        kind=CaptureKind.PODCAST,
        status=CaptureStatus.DRAFT,
        participants=[
            {
                "display_name": "Guest",
                "role": "guest",
            }
        ],
        sources={
            "microphone": True,
            "camera": False,
            "display": False,
            "system_audio": False,
        },
        capture_settings={},
        client_info={},
        stats={},
        created_by="operator@example.test",
        version=1,
    )


@pytest.mark.asyncio
async def test_capture_lifecycle_is_optimistic_and_stats_are_monotonic(monkeypatch):
    monkeypatch.setattr(capture_sessions.events, "emit", AsyncMock())
    session = FakeSession()
    row = capture()

    await capture_sessions.apply_event(
        session,
        row,
        event="start",
        expected_version=1,
        actor="operator@example.test",
        values={"mime_type": "audio/webm"},
    )
    assert row.status == CaptureStatus.RECORDING
    assert row.version == 2
    assert row.started_at is not None

    await capture_sessions.apply_event(
        session,
        row,
        event="heartbeat",
        expected_version=2,
        actor="operator@example.test",
        values={"chunk_count": 3, "recorded_bytes": 900, "duration_ms": 15_000},
    )
    assert row.stats["recorded_bytes"] == 900
    assert row.version == 3

    with pytest.raises(capture_sessions.CaptureSessionError, match="cannot decrease"):
        await capture_sessions.apply_event(
            session,
            row,
            event="heartbeat",
            expected_version=3,
            actor="operator@example.test",
            values={"recorded_bytes": 899},
        )
    with pytest.raises(capture_sessions.CaptureSessionError, match="version is 3"):
        await capture_sessions.apply_event(
            session,
            row,
            event="pause",
            expected_version=2,
            actor="operator@example.test",
        )
@pytest.mark.asyncio
async def test_completed_media_is_linked_once(monkeypatch):
    emit = AsyncMock()
    monkeypatch.setattr(capture_sessions.events, "emit", emit)
    session = FakeSession()
    row = capture()
    row.status = CaptureStatus.UPLOADING
    row.version = 5
    media = MediaFile(
        id=uuid.uuid4(),
        project_id=row.project_id,
        display_name="capture.webm",
        original_filename="capture.webm",
        sha256="a" * 64,
        size_bytes=1234,
    )

    await capture_sessions.link_completed_media(
        session,
        row,
        media,
        actor="operator@example.test",
        upload_id=row.id,
    )
    assert row.status == CaptureStatus.COMPLETED
    assert row.media_file_id == media.id
    assert row.stats["sha256"] == "a" * 64
    assert row.version == 6
    emit.assert_awaited_once()
