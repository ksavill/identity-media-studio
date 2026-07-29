"""Attributed production review threads, mentions, and optimistic state changes."""

import io
import uuid

import httpx
import pytest
from PIL import Image

from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


def _png() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (160, 100), (30, 60, 90)).save(output, "PNG")
    return output.getvalue()


@pytest.fixture
async def api():
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text
            yield client


async def test_review_assignment_mentions_transitions_and_conflicts(api):
    project = await api.post(
        "/api/v1/projects",
        json={"name": f"review-production-{uuid.uuid4().hex}"},
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]
    created = await api.post(
        "/api/v1/reviews",
        json={
            "project_id": project_id,
            "title": "Review opening sequence",
            "description": "Check identity continuity and the final disclosure.",
            "assigned_to": "admin@studio.test",
            "state": "draft",
            "due_at": "2030-01-02T12:00:00Z",
        },
    )
    assert created.status_code == 201, created.text
    thread = created.json()
    assert thread["version"] == 1
    assert thread["assigned_to"] == "admin@studio.test"
    assert thread["activity_count"] == 1

    needs_review = await api.patch(
        f"/api/v1/reviews/{thread['id']}",
        json={
            "expected_version": 1,
            "state": "needs_review",
            "note": "Ready for review",
        },
    )
    assert needs_review.status_code == 200, needs_review.text
    assert needs_review.json()["version"] == 2

    stale = await api.patch(
        f"/api/v1/reviews/{thread['id']}",
        json={"expected_version": 1, "state": "reviewed"},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "review_version_conflict"

    comment = await api.post(
        f"/api/v1/reviews/{thread['id']}/comments",
        json={
            "body": "Identity evidence and disclosure look correct.",
            "mentions": ["admin@studio.test"],
        },
    )
    assert comment.status_code == 201, comment.text
    assert comment.json()["mentions"] == ["admin@studio.test"]

    current = await api.get(f"/api/v1/reviews/{thread['id']}")
    assert current.json()["version"] == 3
    assert current.json()["comment_count"] == 1
    reviewed = await api.patch(
        f"/api/v1/reviews/{thread['id']}",
        json={
            "expected_version": 3,
            "state": "reviewed",
            "note": "Evidence reviewed",
        },
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["state"] == "reviewed"

    assigned = await api.get(
        "/api/v1/reviews",
        params={
            "project_id": project_id,
            "assigned_to": "ADMIN@STUDIO.TEST",
            "state": "reviewed",
        },
    )
    assert [item["id"] for item in assigned.json()] == [thread["id"]]
    activity = await api.get(f"/api/v1/reviews/{thread['id']}/activity")
    assert [item["action"] for item in activity.json()] == [
        "created",
        "state_changed",
        "commented",
        "state_changed",
    ]


async def test_photo_regions_and_timeline_ranges_share_attributed_review_workflow(api):
    project = await api.post(
        "/api/v1/projects",
        json={"name": f"annotation-project-{uuid.uuid4().hex}"},
    )
    project_id = project.json()["id"]
    uploaded = await api.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": ("frame.png", _png(), "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    media_id = uploaded.json()["id"]

    region = {
        "shape": "rectangle",
        "x": 0.1,
        "y": 0.2,
        "width": 0.3,
        "height": 0.4,
        "label": "Wardrobe continuity",
    }
    annotation = await api.post(
        "/api/v1/reviews",
        json={
            "project_id": project_id,
            "media_file_id": media_id,
            "subject_type": "photo_annotation",
            "title": "Check wardrobe detail",
            "description": "The marked region changes between burst frames.",
            "state": "needs_review",
            "assigned_to": "admin@studio.test",
            "region": region,
        },
    )
    assert annotation.status_code == 201, annotation.text
    assert annotation.json()["region"] == region
    assert annotation.json()["version"] == 1

    invalid = await api.post(
        "/api/v1/reviews",
        json={
            "project_id": project_id,
            "media_file_id": media_id,
            "title": "Outside frame",
            "region": {"x": 0.9, "y": 0.9, "width": 0.2, "height": 0.2},
        },
    )
    assert invalid.status_code == 422

    comment = await api.post(
        f"/api/v1/reviews/{annotation.json()['id']}/comments",
        json={"body": "Confirmed against the adjacent burst frame."},
    )
    assert comment.status_code == 201, comment.text

    edit_project = await api.post(
        "/api/v1/edit-projects",
        json={
            "project_id": project_id,
            "name": "Annotation timeline",
            "sequence_name": "Main",
        },
    )
    assert edit_project.status_code == 201, edit_project.text
    sequence_id = edit_project.json()["sequences"][0]["id"]
    timeline_range = await api.post(
        "/api/v1/reviews",
        json={
            "project_id": project_id,
            "sequence_id": sequence_id,
            "subject_type": "timeline_range",
            "title": "Review opening range",
            "state": "needs_review",
            "assigned_to": "admin@studio.test",
            "start_ms": 1250,
            "end_ms": 4800,
        },
    )
    assert timeline_range.status_code == 201, timeline_range.text
    assert timeline_range.json()["start_ms"] == 1250
    assert timeline_range.json()["end_ms"] == 4800

    photo_rows = await api.get("/api/v1/reviews", params={"media_file_id": media_id})
    assert [row["id"] for row in photo_rows.json()] == [annotation.json()["id"]]
    timeline_rows = await api.get("/api/v1/reviews", params={"sequence_id": sequence_id})
    assert [row["id"] for row in timeline_rows.json()] == [timeline_range.json()["id"]]
    activity = await api.get(f"/api/v1/reviews/{annotation.json()['id']}/activity")
    assert activity.json()[0]["details"]["region"] == region
