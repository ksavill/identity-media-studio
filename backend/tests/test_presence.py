from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import sqlalchemy as sa

from studio.db.models import PresenceLease
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


async def test_editor_and_reviewer_presence_is_scoped_ephemeral_and_private(
    session_factory,
):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with (
            httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as admin,
            httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as reviewer,
        ):
            login = await admin.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            created_user = await admin.post(
                "/api/v1/auth/users",
                json={
                    "email": "presence-reviewer@example.test",
                    "password": "presence-reviewer-password",
                    "role": "member",
                    "must_change_password": False,
                },
            )
            assert created_user.status_code == 201, created_user.text
            project = await admin.post(
                "/api/v1/projects",
                json={"name": f"presence-{uuid4().hex}"},
            )
            project_id = project.json()["id"]
            edit_project = await admin.post(
                "/api/v1/edit-projects",
                json={
                    "project_id": project_id,
                    "name": "Presence edit",
                    "sequence_name": "Main",
                },
            )
            assert edit_project.status_code == 201, edit_project.text
            sequence_id = edit_project.json()["sequences"][0]["id"]
            review = await admin.post(
                "/api/v1/reviews",
                json={
                    "project_id": project_id,
                    "title": "Presence review",
                    "state": "needs_review",
                    "assigned_to": "presence-reviewer@example.test",
                },
            )
            assert review.status_code == 201, review.text
            review_id = review.json()["id"]

            admin_client_id = uuid4()
            admin_heartbeat = await admin.put(
                f"/api/v1/projects/{project_id}/presence/{admin_client_id}",
                json={
                    "surface": "editor",
                    "context_id": sequence_id,
                    "state": "editing",
                },
            )
            assert admin_heartbeat.status_code == 204, admin_heartbeat.text

            reviewer_login = await reviewer.post(
                "/api/v1/auth/login",
                json={
                    "email": "presence-reviewer@example.test",
                    "password": "presence-reviewer-password",
                },
            )
            assert reviewer_login.status_code == 200, reviewer_login.text
            reviewer_client_id = uuid4()
            reviewer_heartbeat = await reviewer.put(
                f"/api/v1/projects/{project_id}/presence/{reviewer_client_id}",
                json={
                    "surface": "review",
                    "context_id": review_id,
                    "state": "reviewing",
                },
            )
            assert reviewer_heartbeat.status_code == 204, reviewer_heartbeat.text

            active = await reviewer.get(
                f"/api/v1/projects/{project_id}/presence"
            )
            assert active.status_code == 200, active.text
            assert len(active.json()["items"]) == 2
            assert {
                (item["email"], item["surface"], item["state"])
                for item in active.json()["items"]
            } == {
                ("admin@studio.test", "editor", "editing"),
                (
                    "presence-reviewer@example.test",
                    "review",
                    "reviewing",
                ),
            }
            assert "session_id" not in active.text
            assert "client_id" not in active.text
            assert next(
                item
                for item in active.json()["items"]
                if item["email"] == "presence-reviewer@example.test"
            )["current"] is True

            editor_only = await reviewer.get(
                f"/api/v1/projects/{project_id}/presence",
                params={"surface": "editor"},
            )
            assert [item["email"] for item in editor_only.json()["items"]] == [
                "admin@studio.test"
            ]

            invalid_state = await reviewer.put(
                f"/api/v1/projects/{project_id}/presence/{reviewer_client_id}",
                json={
                    "surface": "review",
                    "context_id": review_id,
                    "state": "editing",
                },
            )
            assert invalid_state.status_code == 422
            invalid_context = await reviewer.put(
                f"/api/v1/projects/{project_id}/presence/{reviewer_client_id}",
                json={
                    "surface": "editor",
                    "context_id": review_id,
                    "state": "viewing",
                },
            )
            assert invalid_context.status_code == 422

            cannot_remove_other = await reviewer.delete(
                f"/api/v1/projects/{project_id}/presence/{admin_client_id}"
            )
            assert cannot_remove_other.status_code == 204
            still_active = await reviewer.get(
                f"/api/v1/projects/{project_id}/presence",
                params={"surface": "editor"},
            )
            assert len(still_active.json()["items"]) == 1

            left = await reviewer.delete(
                f"/api/v1/projects/{project_id}/presence/{reviewer_client_id}"
            )
            assert left.status_code == 204
            remaining = await admin.get(
                f"/api/v1/projects/{project_id}/presence"
            )
            assert [item["email"] for item in remaining.json()["items"]] == [
                "admin@studio.test"
            ]

    async with session_factory() as session:
        await session.execute(
            sa.update(PresenceLease).values(
                last_seen_at=datetime.now(UTC) - timedelta(minutes=2),
                expires_at=datetime.now(UTC) - timedelta(minutes=1),
            )
        )
        await session.commit()

    application = make_test_app()
    async with (
        application.router.lifespan_context(application),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application),
            base_url="http://test",
        ) as client,
    ):
        login = await client.post(
            "/api/v1/auth/login",
            json={
                "email": "admin@studio.test",
                "password": "test-admin-password",
            },
        )
        assert login.status_code == 200, login.text
        expired = await client.get(
            f"/api/v1/projects/{project_id}/presence"
        )
        assert expired.status_code == 200, expired.text
        assert expired.json()["items"] == []

    async with session_factory() as session:
        assert (
            await session.scalar(sa.select(sa.func.count(PresenceLease.id)))
            == 0
        )
