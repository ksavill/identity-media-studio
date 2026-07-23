"""Stateless MCP Streamable HTTP endpoint backed by Studio API tokens.

The endpoint implements the JSON-RPC methods used by MCP clients for initialization,
tool discovery, and tool calls. It intentionally exposes project management only.
"""

import json
import uuid
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import IntegrityError

from studio.db.models import Project
from studio.services import api_tokens

router = APIRouter(tags=["mcp"])
PROTOCOL_VERSION = "2025-06-18"

TOOLS = [
    {
        "name": "list_projects",
        "description": "List every Studio project.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_project",
        "description": "Get one Studio project by UUID.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string", "format": "uuid"}},
            "required": ["project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "create_project",
        "description": "Create a Studio project.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1, "maxLength": 200},
                "description": {"type": "string"},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_project",
        "description": "Rename a project or update its description.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "format": "uuid"},
                "name": {"type": "string", "minLength": 1, "maxLength": 200},
                "description": {"type": "string"},
            },
            "required": ["project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_project",
        "description": "Permanently delete a project after confirming its current name.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "format": "uuid"},
                "confirm_name": {"type": "string"},
            },
            "required": ["project_id", "confirm_name"],
            "additionalProperties": False,
        },
    },
]


def _project(project: Project) -> dict[str, Any]:
    return {
        "id": str(project.id),
        "name": project.name,
        "description": project.description,
        "settings": project.settings,
        "created_at": project.created_at.isoformat(),
    }


def _result(request_id: Any, value: Any, *, error: bool = False) -> JSONResponse:
    content = [{"type": "text", "text": json.dumps(value, default=str)}]
    return JSONResponse(
        {"jsonrpc": "2.0", "id": request_id, "result": {"content": content, "isError": error}},
        headers={"MCP-Protocol-Version": PROTOCOL_VERSION},
    )


def _rpc_error(request_id: Any, code: int, message: str, status: int = 200) -> JSONResponse:
    return JSONResponse(
        {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}},
        status_code=status,
        headers={"MCP-Protocol-Version": PROTOCOL_VERSION},
    )


async def _call_tool(session, name: str, args: dict, scopes: set[str]) -> Any:
    if name in {"list_projects", "get_project"} and "projects:read" not in scopes:
        raise PermissionError("tool requires scope projects:read")
    if name in {"create_project", "update_project", "delete_project"} and "projects:write" not in scopes:
        raise PermissionError("tool requires scope projects:write")
    if name == "list_projects":
        rows = (await session.execute(sa.select(Project).order_by(Project.created_at.desc()))).scalars()
        return [_project(row) for row in rows]
    if name == "create_project":
        project = Project(name=str(args.get("name", "")).strip(), description=args.get("description", ""))
        if not project.name:
            raise ValueError("name is required")
        session.add(project)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise ValueError(f"project {project.name!r} already exists") from None
        await session.refresh(project)
        return _project(project)
    try:
        project_id = uuid.UUID(str(args.get("project_id", "")))
    except ValueError:
        raise ValueError("project_id must be a UUID") from None
    project = await session.get(Project, project_id)
    if project is None:
        raise ValueError("project not found")
    if name == "get_project":
        return _project(project)
    if name == "update_project":
        if "name" in args:
            project.name = str(args["name"]).strip()
            if not project.name:
                raise ValueError("name cannot be blank")
        if "description" in args:
            project.description = str(args["description"])
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise ValueError(f"project {project.name!r} already exists") from None
        await session.refresh(project)
        return _project(project)
    if name == "delete_project":
        if args.get("confirm_name") != project.name:
            raise ValueError("confirm_name must exactly match the current project name")
        await session.delete(project)
        await session.commit()
        return {"deleted": True, "project_id": str(project_id)}
    raise ValueError(f"unknown tool {name!r}")


@router.post("/mcp", include_in_schema=False)
async def mcp(request: Request):
    authorization = request.headers.get("authorization", "")
    if not authorization.lower().startswith("bearer "):
        return _rpc_error(None, -32001, "Bearer API token required", 401)
    secret = authorization[7:].strip()
    async with request.app.state.session_factory() as session:
        verified = await api_tokens.verify(session, secret)
        if verified is None:
            return _rpc_error(None, -32001, "Invalid, expired, or revoked API token", 401)
        token, _user = verified
        try:
            body = await request.json()
        except Exception:
            return _rpc_error(None, -32700, "Parse error", 400)
        request_id = body.get("id")
        method = body.get("method")
        if request_id is None:
            return Response(status_code=202, headers={"MCP-Protocol-Version": PROTOCOL_VERSION})
        if method == "initialize":
            return JSONResponse({
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "Studio V4", "version": "0.1.0"},
                },
            }, headers={"MCP-Protocol-Version": PROTOCOL_VERSION})
        if method == "ping":
            return JSONResponse({"jsonrpc": "2.0", "id": request_id, "result": {}}, headers={"MCP-Protocol-Version": PROTOCOL_VERSION})
        if method == "tools/list":
            return JSONResponse({"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}, headers={"MCP-Protocol-Version": PROTOCOL_VERSION})
        if method == "tools/call":
            params = body.get("params") or {}
            try:
                value = await _call_tool(session, params.get("name", ""), params.get("arguments") or {}, set(token.scopes))
            except (ValueError, PermissionError) as exc:
                return _result(request_id, {"error": str(exc)}, error=True)
            return _result(request_id, value)
        return _rpc_error(request_id, -32601, f"Method not found: {method}")
