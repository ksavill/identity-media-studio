import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import get_session, require_user
from studio.db.models import Project

router = APIRouter(tags=["projects"], dependencies=[Depends(require_user)])

PIPELINE_SETTINGS_KEY = "pipeline"


def _pipeline_settings(project: Project) -> schemas.ProjectPipelineSettings:
    raw = (project.settings or {}).get(PIPELINE_SETTINGS_KEY, {})
    return schemas.ProjectPipelineSettings.model_validate(raw)


@router.get("/projects", response_model=list[schemas.ProjectOut])
async def list_projects(session: AsyncSession = Depends(get_session)):
    rows = (
        await session.execute(sa.select(Project).order_by(Project.created_at.desc()))
    ).scalars()
    return list(rows)


@router.post("/projects", response_model=schemas.ProjectOut, status_code=201)
async def create_project(
    body: schemas.ProjectCreate, session: AsyncSession = Depends(get_session)
):
    project = Project(name=body.name.strip(), description=body.description)
    session.add(project)
    try:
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
