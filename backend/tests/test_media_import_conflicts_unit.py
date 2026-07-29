"""Pure boundary tests for media import conflict review."""

import uuid

import pytest

from studio.db.models import (
    ImportConflictResolution,
    ImportConflictStatus,
    ImportConflictType,
    MediaImportConflict,
)
from studio.services import media_import


def test_source_path_digest_is_stable_without_exposing_the_path(tmp_path):
    source = tmp_path / "Private Client Name.wav"
    source.write_bytes(b"content")
    digest = media_import.source_path_digest(source)
    assert len(digest) == 64
    assert digest == media_import.source_path_digest(source.resolve())
    assert "Private" not in digest


@pytest.mark.asyncio
async def test_resolution_matrix_rejects_unsafe_actions_before_touching_source():
    exact = MediaImportConflict(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        existing_media_id=uuid.uuid4(),
        type=ImportConflictType.EXACT_DUPLICATE,
        status=ImportConflictStatus.PENDING,
        source_path="missing",
        source_name="same.wav",
        source_path_digest="a" * 64,
        incoming_sha256="b" * 64,
        incoming_size_bytes=1,
        detected_by="test",
    )
    with pytest.raises(ValueError, match="exact duplicate"):
        await media_import.resolve_import_conflict(
            None,
            None,
            conflict=exact,
            resolution=ImportConflictResolution.IMPORT_NEW,
            actor="reviewer",
            note="Unsafe duplicate row",
            settings=None,
        )

    collision = MediaImportConflict(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        existing_media_id=uuid.uuid4(),
        type=ImportConflictType.FILENAME_COLLISION,
        status=ImportConflictStatus.PENDING,
        source_path="missing",
        source_name="collision.wav",
        source_path_digest="c" * 64,
        incoming_sha256="d" * 64,
        incoming_size_bytes=1,
        detected_by="test",
    )
    with pytest.raises(ValueError, match="only be attached"):
        await media_import.resolve_import_conflict(
            None,
            None,
            conflict=collision,
            resolution=ImportConflictResolution.ATTACH_SIDECARS,
            actor="reviewer",
            note="Unsafe sidecar action",
            settings=None,
        )
