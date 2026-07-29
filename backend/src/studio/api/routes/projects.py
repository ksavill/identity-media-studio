import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_session, require_admin, require_user
from studio.core.config import get_settings
from studio.db.models import AuditEvent, Project, WorkflowRecipe
from studio.services import media_deduplication, processing_quotas, project_templates

router = APIRouter(tags=["projects"], dependencies=[Depends(require_user)])

PIPELINE_SETTINGS_KEY = "pipeline"
DEDUPLICATION_SETTINGS_KEY = "deduplication"


def _pipeline_settings(project: Project) -> schemas.ProjectPipelineSettings:
    raw = (project.settings or {}).get(PIPELINE_SETTINGS_KEY, {})
    return schemas.ProjectPipelineSettings.model_validate(raw)


@router.get("/projects", response_model=list[schemas.ProjectOut])
async def list_projects(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(sa.select(Project).order_by(Project.created_at.desc()))).scalars()
    return list(rows)


@router.get("/project-templates", response_model=list[schemas.ProjectTemplateOut])
async def list_project_templates():
    return project_templates.list_templates()


@router.post("/projects", response_model=schemas.ProjectOut, status_code=201)
async def create_project(
    body: schemas.ProjectCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    template = (
        project_templates.get_template(body.template_id)
        if body.template_id is not None
        else None
    )
    project = Project(
        name=body.name.strip(),
        description=body.description,
        settings=(
            project_templates.project_settings(template, actor=actor.email)
            if template is not None
            else {}
        ),
    )
    session.add(project)
    try:
        await session.flush()
        recipe = None
        if template is not None and template["workflow_steps"]:
            recipe = WorkflowRecipe(
                project_id=project.id,
                name=template["workflow_name"],
                description=template["workflow_description"],
                version=1,
                steps=template["workflow_steps"],
                is_active=True,
                created_by=actor.email,
            )
            session.add(recipe)
            await session.flush()
        session.add(
            AuditEvent(
                actor=actor.email,
                action="project_created",
                entity_type="project",
                entity_id=str(project.id),
                details={
                    "template_id": body.template_id,
                    "template_version": template["version"] if template else None,
                    "workflow_recipe_id": str(recipe.id) if recipe else None,
                },
            )
        )
        await session.commit()
    except IntegrityError:
        raise HTTPException(409, f"project {body.name!r} already exists") from None
    return project


@router.get("/projects/{project_id}", response_model=schemas.ProjectOut)
async def get_project(project_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    return project


@router.patch("/projects/{project_id}", response_model=schemas.ProjectOut)
async def patch_project(
    project_id: uuid.UUID,
    body: schemas.ProjectPatch,
    session: AsyncSession = Depends(get_session),
):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "project name cannot be blank")
        project.name = name
    if body.description is not None:
        project.description = body.description
    try:
        await session.commit()
    except IntegrityError:
        raise HTTPException(409, f"project {body.name!r} already exists") from None
    return project


@router.get(
    "/projects/{project_id}/deduplication",
    response_model=schemas.ProjectDeduplicationSettings,
)
async def get_project_deduplication(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    return schemas.ProjectDeduplicationSettings(
        visibility=media_deduplication.project_setting(project)
    )


@router.put(
    "/projects/{project_id}/deduplication",
    response_model=schemas.ProjectDeduplicationSettings,
)
async def put_project_deduplication(
    project_id: uuid.UUID,
    body: schemas.ProjectDeduplicationSettings,
    actor: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    settings = dict(project.settings or {})
    settings[DEDUPLICATION_SETTINGS_KEY] = body.model_dump()
    project.settings = settings
    session.add(
        AuditEvent(
            actor=actor.email,
            action="project_deduplication_visibility_updated",
            entity_type="project",
            entity_id=str(project.id),
            details={"visibility": body.visibility},
        )
    )
    await session.commit()
    return body


@router.get(
    "/projects/{project_id}/storage-quota",
    response_model=schemas.ProjectStorageQuota,
)
async def get_project_storage_quota(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    return schemas.ProjectStorageQuota(
        quota_bytes=(project.settings or {}).get("storage_quota_bytes")
    )


@router.put(
    "/projects/{project_id}/storage-quota",
    response_model=schemas.ProjectStorageQuota,
)
async def put_project_storage_quota(
    project_id: uuid.UUID,
    body: schemas.ProjectStorageQuota,
    session: AsyncSession = Depends(get_session),
    _actor: AuthenticatedUser = Depends(require_admin),
):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    settings = dict(project.settings or {})
    if body.quota_bytes is None:
        settings.pop("storage_quota_bytes", None)
    else:
        settings["storage_quota_bytes"] = body.quota_bytes
    project.settings = settings
    await session.commit()
    return body


async def _processing_quota_out(
    session: AsyncSession,
    project: Project,
) -> schemas.ProjectProcessingQuotaOut:
    active_override, daily_override = processing_quotas.quota_overrides(project)
    current = await processing_quotas.status(
        session,
        project_id=project.id,
        settings=get_settings(),
    )
    return schemas.ProjectProcessingQuotaOut(
        max_active_submissions=active_override,
        max_daily_submissions=daily_override,
        effective_max_active_submissions=current.max_active_submissions,
        effective_max_daily_submissions=current.max_daily_submissions,
        active_submissions=current.active_submissions,
        daily_submissions=current.daily_submissions,
        daily_reset_at=current.daily_reset_at,
    )


@router.get(
    "/projects/{project_id}/processing-quota",
    response_model=schemas.ProjectProcessingQuotaOut,
)
async def get_project_processing_quota(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    return await _processing_quota_out(session, project)


@router.put(
    "/projects/{project_id}/processing-quota",
    response_model=schemas.ProjectProcessingQuotaOut,
)
async def put_project_processing_quota(
    project_id: uuid.UUID,
    body: schemas.ProjectProcessingQuotaIn,
    actor: AuthenticatedUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    settings = dict(project.settings or {})
    override = body.model_dump(exclude_none=True)
    if override:
        settings["processing_quota"] = override
    else:
        settings.pop("processing_quota", None)
    project.settings = settings
    session.add(
        AuditEvent(
            actor=actor.email,
            action="project_processing_quota_updated",
            entity_type="project",
            entity_id=str(project.id),
            details={
                "max_active_submissions": body.max_active_submissions,
                "max_daily_submissions": body.max_daily_submissions,
            },
        )
    )
    await session.commit()
    return await _processing_quota_out(session, project)


@router.get(
    "/projects/{project_id}/pipeline",
    response_model=schemas.ProjectPipelineSettings,
)
async def get_project_pipeline(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    return _pipeline_settings(project)


@router.put(
    "/projects/{project_id}/pipeline",
    response_model=schemas.ProjectPipelineSettings,
)
async def put_project_pipeline(
    project_id: uuid.UUID,
    body: schemas.ProjectPipelineSettings,
    session: AsyncSession = Depends(get_session),
):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    settings = dict(project.settings or {})
    settings[PIPELINE_SETTINGS_KEY] = body.model_dump()
    project.settings = settings
    await session.commit()
    return body


@router.delete("/projects/{project_id}", status_code=204)
async def delete_project(project_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    await session.delete(project)
    await session.commit()
