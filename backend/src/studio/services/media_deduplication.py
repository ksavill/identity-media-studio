"""Visibility for workspace-wide exact-content deduplication."""

from __future__ import annotations

import uuid
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import (
    MediaFile,
    Project,
    UserRole,
)

DedupDisclosure = Literal["project", "administrators", "workspace"]
DedupSetting = Literal["project_only", "administrators", "workspace"]


def project_setting(project: Project) -> DedupSetting:
    raw = (project.settings or {}).get("deduplication")
    visibility = raw.get("visibility") if isinstance(raw, dict) else None
    if visibility in {"administrators", "workspace"}:
        return visibility
    return "project_only"


def disclosure_for(
    project: Project,
    *,
    source_project_id: uuid.UUID,
    actor_role: UserRole,
) -> DedupDisclosure | None:
    if project.id == source_project_id:
        return "project"
    visibility = project_setting(project)
    if visibility == "workspace":
        return "workspace"
    if visibility == "administrators" and actor_role == UserRole.ADMIN:
        return "administrators"
    return None


async def visible_exact_duplicates(
    session: AsyncSession,
    media: MediaFile,
    *,
    actor: str,
    actor_role: UserRole,
    scope: Literal["project", "workspace"],
) -> tuple[list[dict], int]:
    """Return exact matches only when the owning project permits their disclosure."""
    candidates = (
        await session.execute(
            sa.select(MediaFile, Project)
            .join(Project, Project.id == MediaFile.project_id)
            .where(
                MediaFile.sha256 == media.sha256,
                MediaFile.id != media.id,
            )
            .order_by(MediaFile.created_at.desc(), MediaFile.id.desc())
        )
    ).all()
    visible: list[dict] = []
    filtered_count = 0
    for candidate, project in candidates:
        if scope == "project" and candidate.project_id != media.project_id:
            filtered_count += 1
            continue
        disclosure = disclosure_for(
            project,
            source_project_id=media.project_id,
            actor_role=actor_role,
        )
        if disclosure is None:
            filtered_count += 1
            continue
        visible.append(
            {
                "media": candidate,
                "visibility": disclosure,
            }
        )
    return visible, filtered_count
