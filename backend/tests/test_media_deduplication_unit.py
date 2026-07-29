"""Pure visibility policy tests for exact-content workspace deduplication."""

import uuid

from studio.db.models import Project, UserRole
from studio.services import media_deduplication


def _project(visibility: str | None = None) -> Project:
    settings = (
        {"deduplication": {"visibility": visibility}}
        if visibility is not None
        else {}
    )
    return Project(id=uuid.uuid4(), name=uuid.uuid4().hex, settings=settings)


def test_deduplication_defaults_fail_closed_across_projects():
    source_id = uuid.uuid4()
    target = _project()
    assert media_deduplication.project_setting(target) == "project_only"
    assert (
        media_deduplication.disclosure_for(
            target,
            source_project_id=source_id,
            actor_role=UserRole.ADMIN,
        )
        is None
    )
    target.settings = {"deduplication": {"visibility": "invalid"}}
    assert media_deduplication.project_setting(target) == "project_only"


def test_deduplication_same_project_is_visible_without_cross_project_opt_in():
    target = _project()
    assert (
        media_deduplication.disclosure_for(
            target,
            source_project_id=target.id,
            actor_role=UserRole.MEMBER,
        )
        == "project"
    )


def test_deduplication_cross_project_visibility_respects_role_and_project_choice():
    source_id = uuid.uuid4()
    administrators = _project("administrators")
    assert (
        media_deduplication.disclosure_for(
            administrators,
            source_project_id=source_id,
            actor_role=UserRole.MEMBER,
        )
        is None
    )
    assert (
        media_deduplication.disclosure_for(
            administrators,
            source_project_id=source_id,
            actor_role=UserRole.ADMIN,
        )
        == "administrators"
    )
    workspace = _project("workspace")
    assert (
        media_deduplication.disclosure_for(
            workspace,
            source_project_id=source_id,
            actor_role=UserRole.MEMBER,
        )
        == "workspace"
    )
