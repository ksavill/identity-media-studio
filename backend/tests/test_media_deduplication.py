"""PostgreSQL lifecycle for workspace exact-content deduplication."""

import uuid

import sqlalchemy as sa

from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    MediaFile,
    MediaKind,
)
from tests.conftest import requires_db

pytestmark = requires_db


async def test_cross_project_duplicate_requires_workspace_opt_in(
    api,
    session_factory,
):
    client, _application = api
    source_project = await client.post(
        "/api/v1/projects",
        json={"name": f"dedup-source-{uuid.uuid4().hex}"},
    )
    target_project = await client.post(
        "/api/v1/projects",
        json={"name": f"dedup-target-{uuid.uuid4().hex}"},
    )
    assert source_project.status_code == 201, source_project.text
    assert target_project.status_code == 201, target_project.text
    source_project_id = uuid.UUID(source_project.json()["id"])
    target_project_id = uuid.UUID(target_project.json()["id"])

    async with session_factory() as session:
        source = MediaFile(
            project_id=source_project_id,
            display_name="source.mov",
            original_filename="source.mov",
            kind=MediaKind.VIDEO,
            mime_type="video/quicktime",
            sha256="9" * 64,
            size_bytes=42,
        )
        target = MediaFile(
            project_id=target_project_id,
            display_name="duplicate-copy.mov",
            original_filename="duplicate-copy.mov",
            kind=MediaKind.VIDEO,
            mime_type="video/quicktime",
            sha256="9" * 64,
            size_bytes=42,
        )
        session.add_all([source, target])
        await session.flush()
        source_asset = Asset(
            project_id=target_project_id,
            media_file_id=target.id,
            kind=AssetKind.SOURCE,
            uri="local://99/copy.mov",
            sha256="9" * 64,
            size_bytes=42,
            meta={},
        )
        session.add(source_asset)
        await session.commit()
        source_id = source.id
        target_id = target.id

    hidden_by_default = await client.get(f"/api/v1/media/{source_id}/duplicates")
    assert hidden_by_default.status_code == 200, hidden_by_default.text
    assert hidden_by_default.json() == []

    configured = await client.put(
        f"/api/v1/projects/{target_project_id}/deduplication",
        json={"visibility": "workspace"},
    )
    assert configured.status_code == 200, configured.text
    visible = await client.get(f"/api/v1/media/{source_id}/duplicates")
    assert visible.status_code == 200, visible.text
    assert visible.json()[0]["media"]["id"] == str(target_id)
    assert visible.json()[0]["visibility"] == "workspace"

    async with session_factory() as session:
        audits = list(
            (
                await session.execute(
                    sa.select(AuditEvent)
                    .where(
                        AuditEvent.action == "media_duplicates_viewed",
                        AuditEvent.entity_id == str(source_id),
                    )
                    .order_by(AuditEvent.created_at, AuditEvent.id)
                )
            ).scalars()
        )
    assert audits[-2].details["visible_count"] == 0
    assert audits[-2].details["filtered_count"] == 1
    assert audits[-1].details["visible_count"] == 1
