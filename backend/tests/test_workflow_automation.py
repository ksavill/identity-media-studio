from datetime import UTC, datetime, timedelta

import httpx
import sqlalchemy as sa

from studio.db.models import AuditEvent, WorkflowSchedule
from studio.services import project_templates, workflows
from tests.conftest import drain_jobs, make_test_app, requires_db

pytestmark = requires_db


def test_timezone_aware_cron_parser():
    after = datetime(2026, 7, 24, 12, 7, tzinfo=UTC)
    assert workflows.next_cron_after("*/15 * * * *", "UTC", after) == datetime(
        2026,
        7,
        24,
        12,
        15,
        tzinfo=UTC,
    )
    # Friday at 09:00 Chicago time is 14:00 UTC during daylight saving time.
    assert workflows.next_cron_after(
        "0 9 * * 5",
        "America/Chicago",
        datetime(2026, 7, 24, 13, 59, tzinfo=UTC),
    ) == datetime(2026, 7, 24, 14, 0, tzinfo=UTC)
    for invalid in ("* * *", "61 * * * *", "* * * * nope"):
        try:
            workflows.next_cron_after(invalid, "UTC", after)
        except workflows.WorkflowValidationError:
            pass
        else:
            raise AssertionError(f"invalid cron expression was accepted: {invalid}")


def test_builtin_project_template_recipes_are_allow_listed_and_versioned():
    templates = project_templates.list_templates()
    assert [template["id"] for template in templates] == [
        "general_media",
        "interview",
        "podcast",
        "archive",
        "casting",
        "localization",
        "brand_talent",
    ]
    assert {template["version"] for template in templates} == {1}
    for template in templates:
        if template["workflow_steps"]:
            workflows.validate_recipe_steps(template["workflow_steps"])


async def test_project_template_applies_pipeline_recipe_and_audit(
    session_factory,
):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as admin:
            login = await admin.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            catalog = await admin.get("/api/v1/project-templates")
            assert catalog.status_code == 200, catalog.text
            assert {row["id"] for row in catalog.json()} == {
                "general_media",
                "interview",
                "podcast",
                "archive",
                "casting",
                "localization",
                "brand_talent",
            }
            created = await admin.post(
                "/api/v1/projects",
                json={
                    "name": "Templated interview",
                    "description": "An oral-history interview.",
                    "template_id": "interview",
                },
            )
            assert created.status_code == 201, created.text
            project = created.json()
            assert project["settings"]["template"]["id"] == "interview"
            assert project["settings"]["template"]["version"] == 1
            assert project["settings"]["review_focus"] == [
                "transcript",
                "speaker_identity",
                "quote_clearance",
            ]
            pipeline = await admin.get(f"/api/v1/projects/{project['id']}/pipeline")
            assert pipeline.json() == {
                "isolate_vocals": False,
                "detect_overlaps": True,
                "channel_mode": "auto",
                "transcribe": True,
                "force_alignment": False,
                "speaker_count": 2,
                "language": None,
            }
            recipes = await admin.get(
                "/api/v1/automation/recipes",
                params={"project_id": project["id"]},
            )
            assert recipes.status_code == 200, recipes.text
            assert len(recipes.json()) == 1
            recipe = recipes.json()[0]
            assert recipe["name"] == "Interview understanding"
            assert [step["preset"] for step in recipe["steps"]] == [
                "diarize_transcribe",
                "match_speakers",
            ]
            assert recipe["created_by"] == "admin@studio.test"

            blank = await admin.post(
                "/api/v1/projects",
                json={"name": "Intentionally blank project"},
            )
            assert blank.status_code == 201, blank.text
            assert blank.json()["settings"] == {}
            blank_recipes = await admin.get(
                "/api/v1/automation/recipes",
                params={"project_id": blank.json()["id"]},
            )
            assert blank_recipes.json() == []
            invalid = await admin.post(
                "/api/v1/projects",
                json={
                    "name": "Invalid template project",
                    "template_id": "unknown",
                },
            )
            assert invalid.status_code == 422

    async with session_factory() as session:
        audit = await session.scalar(
            sa.select(AuditEvent).where(
                AuditEvent.action == "project_created",
                AuditEvent.entity_id == project["id"],
            )
        )
        assert audit.details["template_id"] == "interview"
        assert audit.details["template_version"] == 1
        assert audit.details["workflow_recipe_id"] == recipe["id"]


async def test_recipe_manual_and_scheduled_execution_history(
    session_factory,
    settings,
):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as admin:
            login = await admin.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            project = await admin.post(
                "/api/v1/projects",
                json={"name": "Workflow automation"},
            )
            assert project.status_code == 201, project.text
            recipe = await admin.post(
                "/api/v1/automation/recipes",
                json={
                    "project_id": project.json()["id"],
                    "name": "Refresh identity matches",
                    "description": "Evaluate cross-recording speaker candidates.",
                    "steps": [
                        {
                            "key": "match",
                            "name": "Match speakers",
                            "action": "process_project",
                            "preset": "match_speakers",
                            "params": {"engine": "stub-embedding"},
                        }
                    ],
                },
            )
            assert recipe.status_code == 201, recipe.text
            assert recipe.json()["version"] == 1
            recipe_id = recipe.json()["id"]

            manual = await admin.post(
                f"/api/v1/automation/recipes/{recipe_id}/runs",
                json={},
            )
            assert manual.status_code == 201, manual.text
            manual_id = manual.json()["id"]
            assert manual.json()["status"] == "queued"
            assert manual.json()["steps"][0]["status"] == "pending"

            dispatcher = workflows.WorkflowDispatcher(
                session_factory,
                poll_seconds=0.25,
            )
            assert await dispatcher.dispatch_once() is True
            assert (
                await drain_jobs(
                    session_factory,
                    application.state.storage,
                    application.state.engines,
                    settings,
                )
                == 1
            )
            assert await dispatcher.dispatch_once() is True
            completed = await admin.get(f"/api/v1/automation/runs/{manual_id}")
            assert completed.status_code == 200, completed.text
            assert completed.json()["status"] == "succeeded"
            assert completed.json()["steps"][0]["status"] == "succeeded"
            assert completed.json()["steps"][0]["job_id"]
            assert completed.json()["recipe_snapshot"]["version"] == 1

            updated = await admin.patch(
                f"/api/v1/automation/recipes/{recipe_id}",
                json={"description": "Updated without mutating prior run history."},
            )
            assert updated.status_code == 200, updated.text
            assert updated.json()["version"] == 2
            unchanged = await admin.get(f"/api/v1/automation/runs/{manual_id}")
            assert unchanged.json()["recipe_snapshot"]["version"] == 1

            schedule = await admin.post(
                "/api/v1/automation/schedules",
                json={
                    "recipe_id": recipe_id,
                    "name": "Every minute",
                    "cron_expression": "* * * * *",
                    "timezone": "UTC",
                },
            )
            assert schedule.status_code == 201, schedule.text
            schedule_id = schedule.json()["id"]
            assert schedule.json()["next_run_at"]
            async with session_factory() as session:
                row = await session.get(WorkflowSchedule, schedule_id)
                row.next_run_at = datetime.now(UTC) - timedelta(minutes=1)
                await session.commit()
            assert await dispatcher.dispatch_once(now=datetime.now(UTC)) is True
            scheduled_runs = await admin.get(
                "/api/v1/automation/runs",
                params={"schedule_id": schedule_id},
            )
            assert scheduled_runs.status_code == 200, scheduled_runs.text
            scheduled = scheduled_runs.json()[0]
            assert scheduled["trigger"] == "scheduled"
            assert scheduled["scheduled_for"]
            assert (
                await drain_jobs(
                    session_factory,
                    application.state.storage,
                    application.state.engines,
                    settings,
                )
                == 1
            )
            assert await dispatcher.dispatch_once() is True
            scheduled_done = await admin.get(f"/api/v1/automation/runs/{scheduled['id']}")
            assert scheduled_done.json()["status"] == "succeeded"

            disabled = await admin.patch(
                f"/api/v1/automation/schedules/{schedule_id}",
                json={"is_active": False},
            )
            assert disabled.status_code == 200, disabled.text
            assert disabled.json()["is_active"] is False
            assert disabled.json()["next_run_at"] is None

            token = await admin.post(
                "/api/v1/developer/tokens",
                json={
                    "name": "workflow observer",
                    "scopes": ["automation:read"],
                },
            )
            assert token.status_code == 201, token.text
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
                headers={"Authorization": f"Bearer {token.json()['token']}"},
            ) as observer:
                assert (await observer.get("/api/v1/automation/recipes")).status_code == 200
                denied = await observer.post(
                    f"/api/v1/automation/recipes/{recipe_id}/runs",
                    json={},
                )
                assert denied.status_code == 403
                assert "automation:write" in denied.text
