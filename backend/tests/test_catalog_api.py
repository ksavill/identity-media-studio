import uuid

import httpx
import sqlalchemy as sa

from studio.db.models import (
    AuditEvent,
    Identity,
    IdentityStatus,
    Job,
    JobStatus,
    JobType,
    Lane,
    MediaFile,
    MediaKind,
    MediaStatus,
)
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


async def _logged_in_client():
    application = make_test_app()
    lifespan = application.router.lifespan_context(application)
    await lifespan.__aenter__()
    transport = httpx.ASGITransport(app=application)
    client = httpx.AsyncClient(transport=transport, base_url="http://test")
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@studio.test", "password": "test-admin-password"},
    )
    assert login.status_code == 200, login.text
    return lifespan, client


async def test_cursor_pages_are_stable_signed_and_bound_to_filters(session_factory):
    lifespan, client = await _logged_in_client()
    try:
        project_ids = []
        for name in ("Charlie Archive", "Alpha Archive", "Bravo Archive"):
            response = await client.post("/api/v1/projects", json={"name": name})
            assert response.status_code == 201, response.text
            project_ids.append(uuid.UUID(response.json()["id"]))

        first = await client.get(
            "/api/v1/projects/page",
            params={"sort": "name", "direction": "asc", "limit": 2},
        )
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert [row["name"] for row in first_body["items"]] == [
            "Alpha Archive",
            "Bravo Archive",
        ]
        assert first_body["count"] == 2
        assert first_body["next_cursor"]

        second = await client.get(
            "/api/v1/projects/page",
            params={
                "sort": "name",
                "direction": "asc",
                "limit": 2,
                "cursor": first_body["next_cursor"],
            },
        )
        assert second.status_code == 200, second.text
        assert [row["name"] for row in second.json()["items"]] == ["Charlie Archive"]
        assert second.json()["next_cursor"] is None

        changed_filter = await client.get(
            "/api/v1/projects/page",
            params={
                "q": "Alpha",
                "sort": "name",
                "direction": "asc",
                "cursor": first_body["next_cursor"],
            },
        )
        assert changed_filter.status_code == 400
        assert "filtered query" in changed_filter.text

        cursor = first_body["next_cursor"]
        replacement = "A" if cursor[-1] != "A" else "B"
        tampered = await client.get(
            "/api/v1/projects/page",
            params={
                "sort": "name",
                "direction": "asc",
                "cursor": f"{cursor[:-1]}{replacement}",
            },
        )
        assert tampered.status_code == 400

        async with session_factory() as session:
            media = [
                MediaFile(
                    project_id=project_ids[0],
                    display_name="Portrait.jpg",
                    original_filename="Portrait.jpg",
                    kind=MediaKind.IMAGE,
                    sha256="1" * 64,
                    size_bytes=200,
                    status=MediaStatus.READY,
                    tags=["portrait"],
                    favorite=True,
                ),
                MediaFile(
                    project_id=project_ids[0],
                    display_name="Interview.mp4",
                    original_filename="Interview.mp4",
                    kind=MediaKind.VIDEO,
                    sha256="2" * 64,
                    size_bytes=100,
                    status=MediaStatus.READY,
                    tags=["interview"],
                    favorite=False,
                ),
            ]
            session.add_all(media)
            await session.commit()

        filtered = await client.get(
            "/api/v1/media/page",
            params={
                "project_id": str(project_ids[0]),
                "kind": "image",
                "tag": "portrait",
                "favorite": "true",
                "sort": "size_bytes",
                "direction": "asc",
            },
        )
        assert filtered.status_code == 200, filtered.text
        assert [row["display_name"] for row in filtered.json()["items"]] == ["Portrait.jpg"]
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)


async def test_bulk_operations_are_dry_runnable_atomic_confirmed_and_audited(session_factory):
    lifespan, client = await _logged_in_client()
    try:
        project = await client.post("/api/v1/projects", json={"name": "Bulk Operations"})
        assert project.status_code == 201, project.text
        project_id = uuid.UUID(project.json()["id"])

        async with session_factory() as session:
            media = MediaFile(
                project_id=project_id,
                display_name="Bulk portrait.jpg",
                original_filename="Bulk portrait.jpg",
                kind=MediaKind.IMAGE,
                sha256="3" * 64,
                size_bytes=300,
                status=MediaStatus.READY,
            )
            identity = Identity(display_name="Bulk Person")
            job = Job(
                type=JobType.ANALYZE_PHOTO,
                lane=Lane.CPU,
                project_id=project_id,
                status=JobStatus.QUEUED,
            )
            session.add_all([media, identity, job])
            await session.commit()
            media_id = media.id
            identity_id = identity.id
            job_id = job.id

        missing_id = uuid.uuid4()
        dry_run = await client.post(
            "/api/v1/media/bulk",
            json={
                "ids": [str(media_id), str(missing_id)],
                "action": "add_tags",
                "tags": ["selected"],
                "dry_run": True,
            },
        )
        assert dry_run.status_code == 200, dry_run.text
        assert dry_run.json() == {
            "action": "add_tags",
            "requested": 2,
            "matched": 1,
            "changed": 1,
            "missing_ids": [str(missing_id)],
            "dry_run": True,
        }
        async with session_factory() as session:
            assert (await session.get(MediaFile, media_id)).tags == []

        atomic_failure = await client.post(
            "/api/v1/media/bulk",
            json={
                "ids": [str(media_id), str(missing_id)],
                "action": "add_tags",
                "tags": ["selected"],
            },
        )
        assert atomic_failure.status_code == 409
        async with session_factory() as session:
            assert (await session.get(MediaFile, media_id)).tags == []

        applied = await client.post(
            "/api/v1/media/bulk",
            json={
                "ids": [str(media_id)],
                "action": "add_tags",
                "tags": ["selected", "selected"],
            },
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["changed"] == 1

        no_identity_confirmation = await client.post(
            "/api/v1/identities/bulk",
            json={"ids": [str(identity_id)], "action": "archive"},
        )
        assert no_identity_confirmation.status_code == 422
        archived = await client.post(
            "/api/v1/identities/bulk",
            json={
                "ids": [str(identity_id)],
                "action": "archive",
                "confirmation": "archive-identities",
            },
        )
        assert archived.status_code == 200, archived.text
        assert archived.json()["changed"] == 1

        no_job_confirmation = await client.post(
            "/api/v1/jobs/bulk",
            json={"ids": [str(job_id)], "action": "cancel"},
        )
        assert no_job_confirmation.status_code == 422
        job_dry_run = await client.post(
            "/api/v1/jobs/bulk",
            json={
                "ids": [str(job_id)],
                "action": "cancel",
                "confirmation": "cancel-jobs",
                "dry_run": True,
            },
        )
        assert job_dry_run.status_code == 200, job_dry_run.text
        assert job_dry_run.json()["changed"] == 1
        async with session_factory() as session:
            assert (await session.get(Job, job_id)).status == JobStatus.QUEUED

        canceled = await client.post(
            "/api/v1/jobs/bulk",
            json={
                "ids": [str(job_id)],
                "action": "cancel",
                "confirmation": "cancel-jobs",
            },
        )
        assert canceled.status_code == 200, canceled.text
        assert canceled.json()["changed"] == 1

        async with session_factory() as session:
            assert (await session.get(MediaFile, media_id)).tags == ["selected"]
            assert (await session.get(Identity, identity_id)).status == IdentityStatus.ARCHIVED
            assert (await session.get(Job, job_id)).status == JobStatus.CANCELED
            actions = set((await session.execute(sa.select(AuditEvent.action))).scalars())
            assert {
                "media_bulk_updated",
                "identities_bulk_updated",
                "jobs_bulk_canceled",
            }.issubset(actions)
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)


async def test_identity_evidence_and_operation_pages_use_bound_keyset_cursors():
    lifespan, client = await _logged_in_client()
    try:
        keep = await client.post(
            "/api/v1/identities",
            json={"display_name": "Paged Identity"},
        )
        target = await client.post(
            "/api/v1/identities",
            json={"display_name": "Paged Merge Target"},
        )
        assert keep.status_code == 201 and target.status_code == 201
        keep_id = keep.json()["id"]
        target_id = target.json()["id"]
        observation_ids = []
        for index in range(3):
            observation = await client.post(
                "/api/v1/identity-observations",
                json={"modality": "manual", "quality_score": 0.7 + index * 0.1},
            )
            assert observation.status_code == 201, observation.text
            observation_id = observation.json()["id"]
            observation_ids.append(observation_id)
            assertion = await client.post(
                f"/api/v1/identity-observations/{observation_id}/assertions",
                json={
                    "candidate_identity_id": keep_id,
                    "decision": "confirmed",
                    "reason": "Pagination fixture confirmation",
                },
            )
            assert assertion.status_code == 201, assertion.text
            reference = await client.post(
                f"/api/v1/identities/{keep_id}/references",
                json={
                    "observation_id": observation_id,
                    "quality_score": 0.7 + index * 0.1,
                },
            )
            assert reference.status_code == 201, reference.text

        references = await client.get(
            "/api/v1/identity-references/page",
            params={"identity_id": keep_id, "direction": "asc", "limit": 2},
        )
        assert references.status_code == 200, references.text
        assert references.json()["count"] == 2
        assert references.json()["next_cursor"]
        references_next = await client.get(
            "/api/v1/identity-references/page",
            params={
                "identity_id": keep_id,
                "direction": "asc",
                "limit": 2,
                "cursor": references.json()["next_cursor"],
            },
        )
        assert references_next.status_code == 200, references_next.text
        assert references_next.json()["count"] == 1

        assertions = await client.get(
            "/api/v1/identity-match-assertions/page",
            params={
                "identity_id": keep_id,
                "decision": "confirmed",
                "source": "human",
                "limit": 2,
            },
        )
        assert assertions.status_code == 200, assertions.text
        assert assertions.json()["count"] == 2
        assert assertions.json()["next_cursor"]
        wrong_assertion_filter = await client.get(
            "/api/v1/identity-match-assertions/page",
            params={
                "identity_id": keep_id,
                "decision": "rejected",
                "source": "human",
                "cursor": assertions.json()["next_cursor"],
            },
        )
        assert wrong_assertion_filter.status_code == 400

        split = await client.post(
            f"/api/v1/identities/{keep_id}/split",
            json={
                "observation_ids": [observation_ids[0]],
                "display_name": "Paged Split",
            },
        )
        assert split.status_code == 201, split.text
        reversed_split = await client.post(
            f"/api/v1/identity-operations/{split.json()['operation']['id']}/reverse"
        )
        assert reversed_split.status_code == 200, reversed_split.text
        merged = await client.post(
            f"/api/v1/identities/{target_id}/merge",
            json={"absorb_identity_id": keep_id},
        )
        assert merged.status_code == 201, merged.text

        operations = await client.get(
            "/api/v1/identity-operations/page",
            params={"identity_id": keep_id, "direction": "asc", "limit": 1},
        )
        assert operations.status_code == 200, operations.text
        assert operations.json()["count"] == 1
        assert operations.json()["next_cursor"]
        operations_next = await client.get(
            "/api/v1/identity-operations/page",
            params={
                "identity_id": keep_id,
                "direction": "asc",
                "limit": 1,
                "cursor": operations.json()["next_cursor"],
            },
        )
        assert operations_next.status_code == 200, operations_next.text
        assert operations_next.json()["count"] == 1
        assert {
            operations.json()["items"][0]["type"],
            operations_next.json()["items"][0]["type"],
        } == {"split", "merge"}
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
