"""Stateless, scoped MCP tools for safe Studio discovery and operations."""

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import IntegrityError

from studio import events
from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    enforce_auth_failure_rate_limit,
    enforce_authenticated_rate_limit,
)
from studio.api.routes import discover
from studio.core.config import get_settings
from studio.core.logging import get_logger
from studio.core.request_context import set_request_principal
from studio.db.models import (
    AssetKind,
    AuditEvent,
    IdempotencyRecord,
    Identity,
    IdentityMatchAssertion,
    IdentityObservation,
    IdentityScope,
    IdentityStatus,
    Job,
    JobStatus,
    JobType,
    Lane,
    MatchDecision,
    MatchSource,
    MediaFile,
    MediaKind,
    MediaStatus,
    ObservationModality,
    ObservationStatus,
    Project,
    SegmentRevision,
    UserRole,
)
from studio.jobs import queue
from studio.services import (
    api_tokens,
    user_docs,
)
from studio.services import assets as assets_svc
from studio.services import identities as identities_svc
from studio.services.transcription import job_includes_transcription

router = APIRouter(tags=["mcp"])
log = get_logger("studio.api.mcp")
PROTOCOL_VERSION = "2025-06-18"
_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9._:-]{8,200}$")
_MCP_RECEIPT_TTL = timedelta(hours=24)
_RESTORATION_PRESETS = {
    "denoise_audio": "denoise",
    "dereverb_audio": "dereverb",
    "declip_audio": "declip",
    "remove_audio_hum": "remove_hum",
    "cleanup_dialogue": "dialogue_cleanup",
    "restore_audio": "full_restoration",
}
_LOUDNESS_PRESETS = {
    "normalize_podcast": "podcast",
    "normalize_streaming": "streaming",
    "normalize_broadcast": "broadcast",
    "normalize_dialogue": "dialogue",
}
_PROCESS_PRESETS: dict[str, tuple[JobType, Lane]] = {
    "isolate": (JobType.SEPARATE, Lane.GPU),
    "diarize": (JobType.DIARIZE, Lane.GPU),
    "transcribe": (JobType.TRANSCRIBE, Lane.GPU),
    "diarize_transcribe": (JobType.DIARIZE_TRANSCRIBE, Lane.GPU),
    **{
        preset: (JobType.RESTORE_AUDIO, Lane.CPU)
        for preset in _RESTORATION_PRESETS
    },
    **{
        preset: (JobType.NORMALIZE_AUDIO, Lane.CPU)
        for preset in _LOUDNESS_PRESETS
    },
    "analyze_audio_events": (JobType.ANALYZE_AUDIO_EVENTS, Lane.GPU),
    "analyze_transcript_safety": (
        JobType.ANALYZE_TRANSCRIPT_SAFETY,
        Lane.CPU,
    ),
    "translate_transcript": (JobType.TRANSLATE_TRANSCRIPT, Lane.GPU),
    "export_speakers": (JobType.EXPORT_SPEAKERS, Lane.CPU),
    "analyze_faces": (JobType.ANALYZE_PHOTO, Lane.GPU),
    "analyze_video_faces": (JobType.ANALYZE_VIDEO, Lane.GPU),
}


async def _audit_tool_access(
    request: Request,
    *,
    actor: str,
    tool_name: str,
    success: bool,
) -> None:
    """Record one MCP action without retaining arguments or returned content."""
    safe_tool_name = (
        tool_name
        if tool_name in {str(definition["name"]) for definition in TOOLS}
        else "<unknown>"
    )
    try:
        async with request.app.state.session_factory() as audit_session:
            audit_session.add(
                AuditEvent(
                    actor=actor,
                    action="mcp_tool_access",
                    entity_type="mcp_tool",
                    entity_id=None,
                    details={
                        "tool_name": safe_tool_name,
                        "success": success,
                        "content_captured": False,
                    },
                )
            )
            await audit_session.commit()
    except Exception:
        log.exception(
            "mcp_tool_access_audit_failed",
            tool_name=safe_tool_name,
            success=success,
        )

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
                "confirmation": {
                    "type": "string",
                    "const": "permanently-delete-project",
                },
            },
            "required": ["project_id", "confirm_name", "confirmation"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_studio",
        "description": (
            "Ranked search across projects, media, transcripts, identities, "
            "and identity appearances. Returns seekable timestamps and a cursor."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 200},
                "project_id": {"type": "string", "format": "uuid"},
                "kinds": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": [
                            "project",
                            "media",
                            "transcript",
                            "identity",
                            "appearance",
                        ],
                    },
                    "uniqueItems": True,
                },
                "identity_id": {"type": "string", "format": "uuid"},
                "cursor": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_jobs",
        "description": "List recent processing jobs and their current status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "format": "uuid"},
                "status": {
                    "type": "string",
                    "enum": [value.value for value in JobStatus],
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_job_status",
        "description": "Get one processing job and its current status.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "format": "uuid"}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "queue_media_process",
        "description": (
            "Queue one allow-listed media processing preset. Requires an explicit "
            "confirmation phrase and a durable idempotency key. Presets: "
            "isolate = Remove background music & noise; "
            "diarize = Find who spoke when; "
            "transcribe = Write the transcript; "
            "diarize_transcribe = Find who spoke when & write the transcript; "
            "denoise_audio = Reduce steady background noise; "
            "dereverb_audio = Reduce room echo; "
            "declip_audio = Repair clipped/distorted audio; "
            "remove_audio_hum = Remove electrical hum; "
            "cleanup_dialogue = One-pass dialogue cleanup; "
            "restore_audio = Full audio restoration chain; "
            "normalize_podcast = Podcast loudness (-19/-16 LUFS); "
            "normalize_streaming = Streaming loudness (-14 LUFS); "
            "normalize_broadcast = Broadcast loudness (-23 LUFS); "
            "normalize_dialogue = Dialogue-anchored loudness (-18 LUFS); "
            "analyze_audio_events = Tag non-speech sounds; "
            "analyze_transcript_safety = Flag sensitive transcript content; "
            "translate_transcript = Translate the transcript; "
            "export_speakers = Export per-speaker audio; "
            "analyze_faces = Detect faces in a photo; "
            "analyze_video_faces = Detect & track faces in video."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "media_id": {"type": "string", "format": "uuid"},
                "preset": {"type": "string", "enum": sorted(_PROCESS_PRESETS)},
                "parameters": {"type": "object"},
                "confirmation": {"type": "string", "const": "queue-processing"},
                "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 200},
            },
            "required": [
                "media_id",
                "preset",
                "confirmation",
                "idempotency_key",
            ],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_identities",
        "description": "List canonical identities with cursor pagination.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": [value.value for value in IdentityStatus],
                },
                "scope": {
                    "type": "string",
                    "enum": [value.value for value in IdentityScope],
                },
                "cursor": {"type": "string", "format": "uuid"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_identity_observations",
        "description": (
            "List identity evidence, including unassigned observations awaiting review."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "identity_id": {"type": "string", "format": "uuid"},
                "unassigned": {"type": "boolean"},
                "modality": {
                    "type": "string",
                    "enum": [value.value for value in ObservationModality],
                },
                "cursor": {"type": "string", "format": "uuid"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "review_identity_observation",
        "description": (
            "Confirm or reject an observation-to-identity match. This changes canonical "
            "identity state and requires explicit confirmation plus idempotency."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "observation_id": {"type": "string", "format": "uuid"},
                "candidate_identity_id": {"type": "string", "format": "uuid"},
                "decision": {
                    "type": "string",
                    "enum": [
                        MatchDecision.CONFIRMED.value,
                        MatchDecision.REJECTED.value,
                        MatchDecision.NOT_SAME.value,
                    ],
                },
                "reason": {"type": "string", "minLength": 3, "maxLength": 2000},
                "confirmation": {
                    "type": "string",
                    "const": "confirm-identity-review",
                },
                "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 200},
            },
            "required": [
                "observation_id",
                "candidate_identity_id",
                "decision",
                "reason",
                "confirmation",
                "idempotency_key",
            ],
            "additionalProperties": False,
        },
    },
]

_READ_ONLY_TOOLS = {
    "list_projects",
    "get_project",
    "search_studio",
    "list_jobs",
    "get_job_status",
    "list_identities",
    "list_identity_observations",
}
_DESTRUCTIVE_TOOLS = {
    "delete_project",
    "review_identity_observation",
}
for _tool in TOOLS:
    _tool["annotations"] = {
        "readOnlyHint": _tool["name"] in _READ_ONLY_TOOLS,
        "destructiveHint": _tool["name"] in _DESTRUCTIVE_TOOLS,
        "idempotentHint": (
            _tool["name"] in _READ_ONLY_TOOLS
            or _tool["name"]
            in {
                "queue_media_process",
                "review_identity_observation",
            }
        ),
        "openWorldHint": False,
    }


_CAPABILITIES_URI = "studio://capabilities"
_DOCS_URI_PREFIX = "studio-docs://"
_LOUDNESS_TARGET_NAMES = ("broadcast", "dialogue", "podcast", "streaming")

PROMPTS: list[dict[str, Any]] = [
    {
        "name": "transcribe-and-label",
        "description": (
            "Transcribe media in a project and label who spoke when, then surface "
            "speakers that need identity review."
        ),
        "arguments": [
            {
                "name": "project_name",
                "description": "Name of the Studio project to work in (optional).",
                "required": False,
            },
        ],
    },
    {
        "name": "review-identities",
        "description": (
            "Work through unassigned identity observations and record confirm/reject "
            "decisions with evidence."
        ),
        "arguments": [],
    },
    {
        "name": "batch-loudness",
        "description": (
            "Normalize loudness for a batch of media files to a delivery target."
        ),
        "arguments": [
            {
                "name": "target",
                "description": (
                    "Delivery target: podcast, streaming, broadcast, or dialogue."
                ),
                "required": True,
            },
        ],
    },
]


def _render_prompt(name: str, arguments: dict[str, Any]) -> tuple[str, str]:
    """Return (description, filled user-message text); ValueError on bad input."""
    definitions = {str(prompt["name"]): prompt for prompt in PROMPTS}
    if name not in definitions:
        raise ValueError(f"unknown prompt {name!r}")
    description = str(definitions[name]["description"])
    if name == "transcribe-and-label":
        project_name = str(arguments.get("project_name") or "").strip()
        project_clause = (
            f"the project named {project_name!r} (find it with list_projects, or "
            "create it with create_project if it does not exist)"
            if project_name
            else (
                "the target project (pick one with list_projects, or create one "
                "with create_project)"
            )
        )
        return description, (
            f"Transcribe media and label who spoke when in {project_clause}. "
            "1. Locate the project and the ready media file to process. "
            "2. Call queue_media_process with preset 'diarize_transcribe', "
            "confirmation 'queue-processing', and a fresh idempotency_key that you "
            "record for replays. "
            "3. Poll get_job_status until the job completes or fails. "
            "4. On completion, review the detected speakers and flag any that need "
            "human identity review."
        )
    if name == "review-identities":
        return description, (
            "Review unassigned identity evidence. "
            "1. Call list_identity_observations with unassigned=true to fetch "
            "observations awaiting review. "
            "2. For each observation, evaluate candidate identities "
            "(list_identities helps) and judge whether the evidence matches. "
            "3. Record each decision with review_identity_observation, passing the "
            "decision, a short evidence-based reason, confirmation "
            "'confirm-identity-review', and a fresh idempotency_key. "
            "Never confirm a match without stating the supporting evidence."
        )
    target = str(arguments.get("target") or "").strip().lower()
    if target not in _LOUDNESS_TARGET_NAMES:
        raise ValueError(
            "target must be one of: " + ", ".join(_LOUDNESS_TARGET_NAMES)
        )
    return description, (
        f"Normalize loudness for the selected media files to the {target} target. "
        f"For each media file, call queue_media_process with preset "
        f"'normalize_{target}', confirmation 'queue-processing', and a unique "
        "idempotency_key per file. Then poll get_job_status for every queued job "
        "until each normalization completes."
    )


def _help_articles() -> list[user_docs.HelpArticle]:
    return user_docs.load_articles(user_docs.resolve_docs_dir(get_settings()))


def _resource_entries() -> list[dict[str, str]]:
    entries = [
        {
            "uri": f"{_DOCS_URI_PREFIX}{article.slug}",
            "name": article.title,
            "mimeType": "text/markdown",
            "description": f"{article.title} ({article.audience})",
        }
        for article in _help_articles()
    ]
    if user_docs.capabilities_registry_path() is not None:
        entries.append(
            {
                "uri": _CAPABILITIES_URI,
                "name": "Capability status registry",
                "mimeType": "application/json",
                "description": (
                    "Implementation status for every advertised Studio capability."
                ),
            }
        )
    return entries


def _read_resource(uri: str) -> dict[str, str] | None:
    if uri == _CAPABILITIES_URI:
        path = user_docs.capabilities_registry_path()
        if path is None:
            return None
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return None
        return {"uri": uri, "mimeType": "application/json", "text": text}
    if uri.startswith(_DOCS_URI_PREFIX):
        article = user_docs.load_article(
            user_docs.resolve_docs_dir(get_settings()),
            uri[len(_DOCS_URI_PREFIX):],
        )
        if article is None:
            return None
        return {"uri": uri, "mimeType": "text/markdown", "text": article.markdown}
    return None


async def _audit_resource_read(
    request: Request,
    *,
    actor: str,
    uri: str,
    success: bool,
) -> None:
    """Record one MCP resource read without retaining the returned content."""
    safe_uri = uri if uri in {entry["uri"] for entry in _resource_entries()} else "<unknown>"
    try:
        async with request.app.state.session_factory() as audit_session:
            audit_session.add(
                AuditEvent(
                    actor=actor,
                    action="mcp_resource_read",
                    entity_type="mcp_resource",
                    entity_id=None,
                    details={
                        "uri": safe_uri,
                        "success": success,
                        "content_captured": False,
                    },
                )
            )
            await audit_session.commit()
    except Exception:
        log.exception("mcp_resource_read_audit_failed", uri=safe_uri, success=success)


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


def _optional_uuid(args: dict, key: str) -> uuid.UUID | None:
    value = args.get(key)
    if value in {None, ""}:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise ValueError(f"{key} must be a UUID") from None


async def _claim_mcp_receipt(
    session,
    *,
    token_id: uuid.UUID,
    tool_name: str,
    args: dict,
) -> tuple[IdempotencyRecord | None, Any | None]:
    key = str(args.get("idempotency_key") or "")
    if not _IDEMPOTENCY_KEY.fullmatch(key):
        raise ValueError(
            "idempotency_key must be 8-200 characters using letters, digits, "
            "dot, underscore, colon, or hyphen"
        )
    request_material = {name: value for name, value in args.items() if name != "idempotency_key"}
    request_hash = hashlib.sha256(
        json.dumps(
            {"tool": tool_name, "arguments": request_material},
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    principal_hash = hashlib.sha256(f"mcp-token:{token_id}".encode()).hexdigest()
    now = datetime.now(UTC)
    record = await session.scalar(
        sa.select(IdempotencyRecord).where(
            IdempotencyRecord.principal_hash == principal_hash,
            IdempotencyRecord.key == key,
        )
    )
    if record is not None and record.expires_at <= now:
        await session.delete(record)
        await session.flush()
        record = None
    if record is not None:
        if (
            record.method != "MCP"
            or record.path != f"tools/{tool_name}"
            or record.request_hash != request_hash
        ):
            raise ValueError("idempotency_key was already used for different MCP input")
        if record.state == "completed":
            return None, json.loads(record.response_body or "null")
        raise ValueError("an identical idempotent MCP action is still processing")
    record = IdempotencyRecord(
        principal_hash=principal_hash,
        key=key,
        method="MCP",
        path=f"tools/{tool_name}",
        request_hash=request_hash,
        state="processing",
        expires_at=now + _MCP_RECEIPT_TTL,
    )
    session.add(record)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise ValueError("an identical idempotent MCP action is already claimed") from None
    return record, None


def _complete_mcp_receipt(record: IdempotencyRecord, value: Any) -> None:
    record.state = "completed"
    record.response_status = 200
    record.response_headers = {"content-type": "application/json"}
    record.response_body = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _job_value(job: Job) -> dict:
    return schemas.JobOut.model_validate(job).model_dump(mode="json")


async def _call_tool(
    session,
    name: str,
    args: dict,
    scopes: set[str],
    *,
    actor: str,
    actor_role: UserRole,
    token_id: uuid.UUID,
) -> Any:
    if name in {"list_projects", "get_project"} and "projects:read" not in scopes:
        raise PermissionError("tool requires scope projects:read")
    if (
        name in {"create_project", "update_project", "delete_project"}
        and "projects:write" not in scopes
    ):
        raise PermissionError("tool requires scope projects:write")
    if name == "search_studio":
        if not {"projects:read", "media:read"} <= scopes:
            raise PermissionError("tool requires scopes projects:read and media:read")
        kinds = set(args.get("kinds") or [])
        if kinds.intersection({"identity", "appearance"}) and "identities:read" not in scopes:
            raise PermissionError("identity search requires scope identities:read")
    if name in {"list_jobs", "get_job_status"} and "projects:read" not in scopes:
        raise PermissionError("tool requires scope projects:read")
    if name == "queue_media_process" and "processing:write" not in scopes:
        raise PermissionError("tool requires scope processing:write")
    if name in {"list_identities", "list_identity_observations"} and (
        "identities:read" not in scopes
    ):
        raise PermissionError("tool requires scope identities:read")
    if name == "review_identity_observation" and "identities:review" not in scopes:
        raise PermissionError("tool requires scope identities:review")
    if name == "list_projects":
        rows = (
            await session.execute(sa.select(Project).order_by(Project.created_at.desc()))
        ).scalars()
        return [_project(row) for row in rows]
    if name == "create_project":
        project = Project(
            name=str(args.get("name", "")).strip(), description=args.get("description", "")
        )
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
    if name == "search_studio":
        query = " ".join(str(args.get("query") or "").split())
        if len(query) < 2:
            raise ValueError("query must contain at least two characters")
        kinds = args.get("kinds") or []
        if not isinstance(kinds, list):
            raise ValueError("kinds must be an array")
        try:
            return await discover.search_v2(
                q=query,
                project_id=_optional_uuid(args, "project_id"),
                kinds=",".join(str(value) for value in kinds) or None,
                media_kind=None,
                status=None,
                identity_id=_optional_uuid(args, "identity_id"),
                captured_from=None,
                captured_to=None,
                duration_min_ms=None,
                duration_max_ms=None,
                model_id=None,
                min_confidence=None,
                ranking="keyword",
                minimum_semantic_similarity=0.2,
                external_processing_allowed=False,
                cursor=str(args["cursor"]) if args.get("cursor") else None,
                limit=min(max(int(args.get("limit", 40)), 1), 100),
                interaction=False,
                actor=AuthenticatedUser(
                    id=None,
                    email=actor,
                    role=actor_role,
                    api_token_id=token_id,
                    scopes=frozenset(scopes),
                ),
                session=session,
                registry=None,
                app_settings=None,
            )
        except HTTPException as exc:
            raise ValueError(str(exc.detail)) from None
    if name in {"list_jobs", "get_job_status"}:
        if name == "get_job_status":
            job_id = _optional_uuid(args, "job_id")
            if job_id is None:
                raise ValueError("job_id is required")
            job = await session.get(Job, job_id)
            if job is None:
                raise ValueError("job not found")
            return _job_value(job)
        statement = sa.select(Job)
        project_id = _optional_uuid(args, "project_id")
        if project_id is not None:
            statement = statement.where(Job.project_id == project_id)
        if args.get("status"):
            try:
                status = JobStatus(str(args["status"]))
            except ValueError:
                raise ValueError("invalid job status") from None
            statement = statement.where(Job.status == status)
        limit = min(max(int(args.get("limit", 50)), 1), 200)
        jobs = list(
            (
                await session.execute(
                    statement.order_by(Job.queued_at.desc(), Job.id.desc()).limit(limit)
                )
            ).scalars()
        )
        return [_job_value(job) for job in jobs]
    if name == "queue_media_process":
        if args.get("confirmation") != "queue-processing":
            raise ValueError("confirmation must exactly equal 'queue-processing'")
        receipt, replay = await _claim_mcp_receipt(
            session,
            token_id=token_id,
            tool_name=name,
            args=args,
        )
        if replay is not None:
            return replay
        media_id = _optional_uuid(args, "media_id")
        if media_id is None:
            raise ValueError("media_id is required")
        media = await session.get(MediaFile, media_id)
        if media is None:
            raise ValueError("media not found")
        if media.status != MediaStatus.READY:
            raise ValueError(f"media is {media.status.value}, not ready")
        preset = str(args.get("preset") or "")
        if preset not in _PROCESS_PRESETS:
            raise ValueError(f"unsupported process preset {preset!r}")
        parameters = args.get("parameters") or {}
        if not isinstance(parameters, dict):
            raise ValueError("parameters must be an object")
        parameters = dict(parameters)
        job_type, lane = _PROCESS_PRESETS[preset]
        if preset == "export_speakers":
            revision = (
                await session.get(SegmentRevision, media.current_revision_id)
                if media.current_revision_id
                else None
            )
            if revision is None or not revision.has_diarization:
                raise ValueError("diarization must complete before speaker export")
        if job_type == JobType.RESTORE_AUDIO:
            if media.kind not in {
                MediaKind.AUDIO,
                MediaKind.VIDEO,
                MediaKind.COMPOUND,
            }:
                raise ValueError("audio restoration requires media with audio")
            master = await assets_svc.latest_of_kind(
                session,
                media.id,
                AssetKind.MASTER_WAV,
            )
            if master is None:
                raise ValueError("audio restoration requires an ingested audio master")
            parameters["preset"] = _RESTORATION_PRESETS[preset]
        if job_type == JobType.ANALYZE_AUDIO_EVENTS:
            if media.kind not in {
                MediaKind.AUDIO,
                MediaKind.VIDEO,
                MediaKind.COMPOUND,
            }:
                raise ValueError("audio event analysis requires media with audio")
            proxy = await assets_svc.latest_of_kind(
                session,
                media.id,
                AssetKind.PROXY_WAV,
            )
            if proxy is None:
                raise ValueError("audio event analysis requires an ingested proxy")
        if job_type == JobType.ANALYZE_TRANSCRIPT_SAFETY:
            revision = (
                await session.get(SegmentRevision, media.current_revision_id)
                if media.current_revision_id
                else None
            )
            if revision is None or not revision.has_transcription:
                raise ValueError(
                    "transcript safety analysis requires a current transcript"
                )
        if job_type == JobType.TRANSLATE_TRANSCRIPT:
            revision = (
                await session.get(SegmentRevision, media.current_revision_id)
                if media.current_revision_id
                else None
            )
            if revision is None or not revision.has_transcription:
                raise ValueError("translation requires a current transcript")
        if job_type == JobType.NORMALIZE_AUDIO:
            if media.kind not in {
                MediaKind.AUDIO,
                MediaKind.VIDEO,
                MediaKind.COMPOUND,
            }:
                raise ValueError("loudness normalization requires media with audio")
            master = await assets_svc.latest_of_kind(
                session,
                media.id,
                AssetKind.MASTER_WAV,
            )
            if master is None:
                raise ValueError(
                    "loudness normalization requires an ingested audio master"
                )
            parameters["preset"] = _LOUDNESS_PRESETS[preset]
        active_jobs = list(
            (
                await session.execute(
                    sa.select(Job).where(
                        Job.media_file_id == media.id,
                        Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
                    )
                )
            ).scalars()
        )
        if job_type in {JobType.TRANSCRIBE, JobType.DIARIZE_TRANSCRIBE} and any(
            job_includes_transcription(job) for job in active_jobs
        ):
            raise ValueError("transcription is already queued for this media")
        if any(job.type == job_type for job in active_jobs):
            raise ValueError(f"{preset} is already queued for this media")
        job = await queue.enqueue(
            session,
            type=job_type,
            lane=lane,
            payload={
                "media_file_id": str(media.id),
                "params": parameters,
                **(
                    {"loudness_preset": _LOUDNESS_PRESETS[preset]}
                    if job_type == JobType.NORMALIZE_AUDIO
                    else {}
                ),
                "requested_via": "mcp",
            },
            project_id=media.project_id,
            media_file_id=media.id,
        )
        value = _job_value(job)
        assert receipt is not None
        _complete_mcp_receipt(receipt, value)
        session.add(
            AuditEvent(
                actor=actor,
                action="mcp_media_process_queued",
                entity_type="job",
                entity_id=str(job.id),
                details={
                    "media_file_id": str(media.id),
                    "preset": preset,
                    "idempotency_key": str(args["idempotency_key"]),
                },
            )
        )
        await session.commit()
        return value
    if name == "list_identities":
        statement = sa.select(Identity)
        if args.get("status"):
            try:
                statement = statement.where(Identity.status == IdentityStatus(str(args["status"])))
            except ValueError:
                raise ValueError("invalid identity status") from None
        if args.get("scope"):
            try:
                statement = statement.where(Identity.scope == IdentityScope(str(args["scope"])))
            except ValueError:
                raise ValueError("invalid identity scope") from None
        cursor = _optional_uuid(args, "cursor")
        if cursor is not None:
            cursor_row = await session.get(Identity, cursor)
            if cursor_row is None:
                raise ValueError("identity cursor is invalid")
            statement = statement.where(
                sa.or_(
                    Identity.created_at < cursor_row.created_at,
                    sa.and_(
                        Identity.created_at == cursor_row.created_at,
                        Identity.id < cursor_row.id,
                    ),
                )
            )
        limit = min(max(int(args.get("limit", 50)), 1), 200)
        identities = list(
            (
                await session.execute(
                    statement.order_by(
                        Identity.created_at.desc(),
                        Identity.id.desc(),
                    ).limit(limit + 1)
                )
            ).scalars()
        )
        has_more = len(identities) > limit
        identities = identities[:limit]
        return {
            "items": [
                {
                    "id": str(identity.id),
                    "display_name": identity.display_name,
                    "description": identity.description,
                    "status": identity.status.value,
                    "scope": identity.scope.value,
                    "tags": identity.tags,
                    "quality": schemas.IdentityQualityOut.model_validate(
                        await identities_svc.identity_quality(session, identity.id)
                    ).model_dump(mode="json"),
                    "created_at": identity.created_at.isoformat(),
                    "updated_at": identity.updated_at.isoformat(),
                }
                for identity in identities
            ],
            "next_cursor": (str(identities[-1].id) if has_more and identities else None),
        }
    if name == "list_identity_observations":
        statement = sa.select(IdentityObservation)
        identity_id = _optional_uuid(args, "identity_id")
        if identity_id is not None:
            statement = statement.where(IdentityObservation.identity_id == identity_id)
        elif bool(args.get("unassigned")):
            statement = statement.where(IdentityObservation.identity_id.is_(None))
        if args.get("modality"):
            try:
                statement = statement.where(
                    IdentityObservation.modality == ObservationModality(str(args["modality"]))
                )
            except ValueError:
                raise ValueError("invalid observation modality") from None
        cursor = _optional_uuid(args, "cursor")
        if cursor is not None:
            cursor_row = await session.get(IdentityObservation, cursor)
            if cursor_row is None:
                raise ValueError("observation cursor is invalid")
            statement = statement.where(
                sa.or_(
                    IdentityObservation.created_at < cursor_row.created_at,
                    sa.and_(
                        IdentityObservation.created_at == cursor_row.created_at,
                        IdentityObservation.id < cursor_row.id,
                    ),
                )
            )
        limit = min(max(int(args.get("limit", 100)), 1), 200)
        observations = list(
            (
                await session.execute(
                    statement.order_by(
                        IdentityObservation.created_at.desc(),
                        IdentityObservation.id.desc(),
                    ).limit(limit + 1)
                )
            ).scalars()
        )
        has_more = len(observations) > limit
        observations = observations[:limit]
        return {
            "items": [
                schemas.IdentityObservationOut.model_validate(row).model_dump(mode="json")
                for row in observations
            ],
            "next_cursor": (str(observations[-1].id) if has_more and observations else None),
        }
    if name == "review_identity_observation":
        if args.get("confirmation") != "confirm-identity-review":
            raise ValueError("confirmation must exactly equal 'confirm-identity-review'")
        reason = str(args.get("reason") or "").strip()
        if len(reason) < 3:
            raise ValueError("a review reason of at least three characters is required")
        receipt, replay = await _claim_mcp_receipt(
            session,
            token_id=token_id,
            tool_name=name,
            args=args,
        )
        if replay is not None:
            return replay
        observation_id = _optional_uuid(args, "observation_id")
        candidate_id = _optional_uuid(args, "candidate_identity_id")
        if observation_id is None or candidate_id is None:
            raise ValueError("observation_id and candidate_identity_id are required")
        observation = await session.get(IdentityObservation, observation_id)
        candidate = await session.get(Identity, candidate_id)
        if observation is None or observation.status != ObservationStatus.ACTIVE:
            raise ValueError("active identity observation not found")
        if candidate is None or candidate.status != IdentityStatus.ACTIVE:
            raise ValueError("active candidate identity not found")
        try:
            decision = MatchDecision(str(args.get("decision") or ""))
        except ValueError:
            raise ValueError("invalid identity review decision") from None
        if decision not in {
            MatchDecision.CONFIRMED,
            MatchDecision.REJECTED,
            MatchDecision.NOT_SAME,
        }:
            raise ValueError("unsupported identity review decision")
        previous = (
            await session.execute(
                sa.select(IdentityMatchAssertion)
                .where(
                    IdentityMatchAssertion.observation_id == observation.id,
                    IdentityMatchAssertion.candidate_identity_id == candidate.id,
                )
                .order_by(IdentityMatchAssertion.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        assertion = IdentityMatchAssertion(
            observation_id=observation.id,
            candidate_identity_id=candidate.id,
            decision=decision,
            source=MatchSource.HUMAN,
            actor=actor,
            reason=reason,
            supersedes_id=previous.id if previous else None,
        )
        session.add(assertion)
        if decision == MatchDecision.CONFIRMED:
            observation.identity_id = candidate.id
        elif observation.identity_id == candidate.id:
            observation.identity_id = None
        await session.flush()
        value = schemas.IdentityMatchAssertionOut.model_validate(assertion).model_dump(mode="json")
        assert receipt is not None
        _complete_mcp_receipt(receipt, value)
        session.add(
            AuditEvent(
                actor=actor,
                action="mcp_identity_match_reviewed",
                entity_type="identity_observation",
                entity_id=str(observation.id),
                details={
                    "candidate_identity_id": str(candidate.id),
                    "decision": decision.value,
                    "assertion_id": str(assertion.id),
                    "idempotency_key": str(args["idempotency_key"]),
                },
            )
        )
        await events.emit(
            session,
            "identity",
            action="match_asserted",
            identity_id=(str(observation.identity_id) if observation.identity_id else None),
            observation_id=str(observation.id),
            candidate_identity_id=str(candidate.id),
            decision=decision.value,
        )
        await session.commit()
        return value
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
        if args.get("confirmation") != "permanently-delete-project":
            raise ValueError("confirmation must exactly equal 'permanently-delete-project'")
        if args.get("confirm_name") != project.name:
            raise ValueError("confirm_name must exactly match the current project name")
        await session.delete(project)
        await session.commit()
        return {"deleted": True, "project_id": str(project_id)}
    raise ValueError(f"unknown tool {name!r}")


@router.post("/mcp", include_in_schema=False)
async def mcp(request: Request):
    settings = get_settings()
    authorization = request.headers.get("authorization", "")
    async with request.app.state.session_factory() as session:
        if not authorization.lower().startswith("bearer "):
            try:
                await enforce_auth_failure_rate_limit(request, session, settings)
            except HTTPException:
                return _rpc_error(None, -32029, "Too many authentication attempts", 429)
            return _rpc_error(None, -32001, "Bearer API token required", 401)
        secret = authorization[7:].strip()
        verified = await api_tokens.verify(session, secret)
        if verified is None:
            try:
                await enforce_auth_failure_rate_limit(request, session, settings)
            except HTTPException:
                return _rpc_error(None, -32029, "Too many authentication attempts", 429)
            return _rpc_error(None, -32001, "Invalid, expired, or revoked API token", 401)
        token, user = verified
        try:
            await enforce_authenticated_rate_limit(
                request,
                session,
                settings,
                principal_value=f"token:{token.id}",
            )
        except HTTPException:
            return _rpc_error(None, -32029, "MCP request rate limit exceeded", 429)
        actor = user.email if hasattr(user, "email") else f"service-account:{user.slug}"
        set_request_principal(actor)
        try:
            body = await request.json()
        except Exception:
            return _rpc_error(None, -32700, "Parse error", 400)
        request_id = body.get("id")
        method = body.get("method")
        if request_id is None:
            return Response(status_code=202, headers={"MCP-Protocol-Version": PROTOCOL_VERSION})
        if method == "initialize":
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "protocolVersion": PROTOCOL_VERSION,
                        "capabilities": {
                            "tools": {"listChanged": False},
                            "resources": {"listChanged": False, "subscribe": False},
                            "prompts": {"listChanged": False},
                        },
                        "serverInfo": {"name": "Studio V4", "version": "0.1.0"},
                    },
                },
                headers={"MCP-Protocol-Version": PROTOCOL_VERSION},
            )
        if method == "ping":
            return JSONResponse(
                {"jsonrpc": "2.0", "id": request_id, "result": {}},
                headers={"MCP-Protocol-Version": PROTOCOL_VERSION},
            )
        if method == "tools/list":
            return JSONResponse(
                {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}},
                headers={"MCP-Protocol-Version": PROTOCOL_VERSION},
            )
        if method == "tools/call":
            params = body.get("params") or {}
            tool_name = str(params.get("name") or "")
            try:
                value = await _call_tool(
                    session,
                    tool_name,
                    params.get("arguments") or {},
                    set(token.scopes),
                    actor=actor,
                    actor_role=user.role,
                    token_id=token.id,
                )
            except (ValueError, PermissionError) as exc:
                await _audit_tool_access(
                    request,
                    actor=actor,
                    tool_name=tool_name,
                    success=False,
                )
                return _result(request_id, {"error": str(exc)}, error=True)
            await _audit_tool_access(
                request,
                actor=actor,
                tool_name=tool_name,
                success=True,
            )
            return _result(request_id, value)
        if method == "resources/list":
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"resources": _resource_entries()},
                },
                headers={"MCP-Protocol-Version": PROTOCOL_VERSION},
            )
        if method == "resources/read":
            params = body.get("params") or {}
            uri = str(params.get("uri") or "")
            contents = _read_resource(uri)
            await _audit_resource_read(
                request,
                actor=actor,
                uri=uri,
                success=contents is not None,
            )
            if contents is None:
                return _rpc_error(request_id, -32002, f"Resource not found: {uri}")
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"contents": [contents]},
                },
                headers={"MCP-Protocol-Version": PROTOCOL_VERSION},
            )
        if method == "prompts/list":
            return JSONResponse(
                {"jsonrpc": "2.0", "id": request_id, "result": {"prompts": PROMPTS}},
                headers={"MCP-Protocol-Version": PROTOCOL_VERSION},
            )
        if method == "prompts/get":
            params = body.get("params") or {}
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                return _rpc_error(request_id, -32602, "arguments must be an object")
            try:
                description, text = _render_prompt(str(params.get("name") or ""), arguments)
            except ValueError as exc:
                return _rpc_error(request_id, -32602, str(exc))
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "description": description,
                        "messages": [
                            {
                                "role": "user",
                                "content": {"type": "text", "text": text},
                            }
                        ],
                    },
                },
                headers={"MCP-Protocol-Version": PROTOCOL_VERSION},
            )
        return _rpc_error(request_id, -32601, f"Method not found: {method}")
