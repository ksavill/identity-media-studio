"""Project stats + cross-project search (the V3 'comforts': overview and findability)."""

import base64
import csv
import hashlib
import io
import json
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    get_app_settings,
    get_registry,
    get_session,
    require_user,
)
from studio.core.config import Settings, get_settings
from studio.db.models import (
    Asset,
    AuditEvent,
    CloneRender,
    EditProject,
    EditSequence,
    GlobalSpeaker,
    Identity,
    IdentityAlias,
    IdentityExternalId,
    IdentityObservation,
    IdentityScope,
    IdentityStatus,
    Job,
    JobStatus,
    JobType,
    Lane,
    MediaFile,
    MediaKind,
    MediaStatus,
    ObservationStatus,
    Project,
    SearchQueryEvent,
    SearchResultFeedback,
    Segment,
    SegmentRevision,
    Speaker,
    TimelineRevision,
    UserRole,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.registry import EngineRegistry
from studio.jobs import queue as job_queue
from studio.services import search_feedback, semantic_search

router = APIRouter(tags=["discover"], dependencies=[Depends(require_user)])

SearchExportFormat = Literal["json", "csv"]
SearchRanking = Literal["keyword", "hybrid", "semantic"]

_SEARCHABLE_METADATA_KEYS = {
    "caption": "caption",
    "caption_text": "caption",
    "description": "description",
    "event": "event",
    "events": "event",
    "location": "location",
    "object": "object",
    "objects": "object",
    "object_labels": "object",
    "ocr": "ocr",
    "ocr_text": "ocr",
}


def _search_snippet(text: str | None, query: str, *, before: int = 48, after: int = 80) -> str:
    value = text or ""
    position = value.casefold().find(query.casefold())
    if position < 0:
        return value[: before + after].strip()
    start = max(0, position - before)
    end = min(len(value), position + len(query) + after)
    prefix = "…" if start else ""
    suffix = "…" if end < len(value) else ""
    return f"{prefix}{value[start:end].strip()}{suffix}"


def _metadata_text(value: object, *, limit: int = 4000) -> str:
    parts: list[str] = []

    def visit(current: object) -> None:
        if sum(len(part) for part in parts) >= limit:
            return
        if isinstance(current, str):
            stripped = " ".join(current.split())
            if stripped:
                parts.append(stripped[:limit])
        elif isinstance(current, (int, float)) and not isinstance(current, bool):
            parts.append(str(current))
        elif isinstance(current, list):
            for item in current[:100]:
                visit(item)
        elif isinstance(current, dict):
            for key in sorted(current)[:100]:
                if str(key).casefold() in {"label", "name", "text", "title", "value"}:
                    visit(current[key])

    visit(value)
    return " · ".join(parts)[:limit]


def _searchable_metadata_matches(
    metadata: dict | None,
    query: str,
) -> list[tuple[str, str]]:
    """Return only allow-listed enrichment text; never expose arbitrary source JSON."""
    matches: list[tuple[str, str]] = []
    query_folded = query.casefold()

    def visit(current: object) -> None:
        if isinstance(current, dict):
            for key, value in current.items():
                normalized = str(key).strip().casefold().replace("-", "_")
                category = _SEARCHABLE_METADATA_KEYS.get(normalized)
                if category:
                    text = _metadata_text(value)
                    if query_folded in text.casefold():
                        matches.append((category, text))
                if normalized in {"analysis", "enrichment", "enrichments", "metadata"}:
                    visit(value)
        elif isinstance(current, list):
            for item in current[:100]:
                visit(item)

    visit(metadata or {})
    unique: dict[tuple[str, str], None] = {}
    for category, text in matches:
        unique[(category, text)] = None
    return list(unique)[:20]


def _encode_search_cursor(
    query_hash: str,
    offset: int,
    semantic_fingerprint: str | None = None,
) -> str:
    payload = json.dumps(
        {
            "v": 1,
            "query_hash": query_hash,
            "offset": offset,
            "semantic_fingerprint": semantic_fingerprint,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_search_cursor(cursor: str | None, query_hash: str) -> int:
    if not cursor:
        return 0
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode())
        if (
            payload.get("v") != 1
            or payload.get("query_hash") != query_hash
            or int(payload.get("offset", -1)) < 0
        ):
            raise ValueError
        return int(payload["offset"])
    except (TypeError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(422, "search cursor does not match this query") from None


def _cursor_semantic_fingerprint(cursor: str | None) -> str | None:
    if not cursor:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode())
        value = payload.get("semantic_fingerprint")
        return str(value) if value is not None else None
    except (TypeError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
        return None


def _identity_disclosure_predicate(
    actor: AuthenticatedUser,
    project_id: uuid.UUID | None,
):
    if actor.role == UserRole.ADMIN:
        return sa.true()
    project_visibility = (
        sa.and_(
            Identity.scope == IdentityScope.PROJECT,
            sa.exists(
                sa.select(IdentityObservation.id).where(
                    IdentityObservation.identity_id == Identity.id,
                    IdentityObservation.project_id == project_id,
                    IdentityObservation.status == ObservationStatus.ACTIVE,
                )
            ),
        )
        if project_id is not None
        else sa.false()
    )
    return sa.or_(
        Identity.scope == IdentityScope.WORKSPACE,
        project_visibility,
    )


async def _require_searchable_identity(
    session: AsyncSession,
    actor: AuthenticatedUser,
    identity_id: uuid.UUID,
    project_id: uuid.UUID | None,
) -> Identity:
    identity = await session.get(Identity, identity_id)
    if identity is None or identity.status != IdentityStatus.ACTIVE:
        raise HTTPException(404, "identity not found")
    if actor.role == UserRole.ADMIN or identity.scope == IdentityScope.WORKSPACE:
        return identity
    if identity.scope == IdentityScope.PROJECT and project_id is not None:
        visible = await session.scalar(
            sa.select(
                sa.exists(
                    sa.select(IdentityObservation.id).where(
                        IdentityObservation.identity_id == identity.id,
                        IdentityObservation.project_id == project_id,
                        IdentityObservation.status == ObservationStatus.ACTIVE,
                    )
                )
            )
        )
        if visible:
            return identity
    # Do not reveal whether a restricted/private identity exists.
    raise HTTPException(404, "identity not found")


def _duration_bucket(value: int | None) -> str:
    if value is None:
        return "unknown"
    if value < 60_000:
        return "under_1m"
    if value < 300_000:
        return "1m_to_5m"
    if value < 1_800_000:
        return "5m_to_30m"
    return "30m_plus"


def _confidence_bucket(value: float | None) -> str:
    if value is None:
        return "unknown"
    if value < 0.6:
        return "low"
    if value < 0.85:
        return "medium"
    return "high"


def _dedupe_ranked_hits(hits: list[dict]) -> list[dict]:
    unique: dict[tuple[str, str], dict] = {}
    for hit in hits:
        key = (hit["kind"], hit["entity_id"])
        if key not in unique or float(hit.get("score") or 0) > float(
            unique[key].get("score") or 0
        ):
            unique[key] = dict(hit)
    return sorted(
        unique.values(),
        key=lambda item: (
            -float(item.get("score") or 0),
            item["kind"],
            item["entity_id"],
        ),
    )


def _hybrid_rank(
    lexical_hits: list[dict],
    semantic_hits: list[dict],
    *,
    mode: SearchRanking,
    recency: dict[str, float] | None = None,
) -> list[dict]:
    lexical = _dedupe_ranked_hits(lexical_hits)
    semantic = _dedupe_ranked_hits(semantic_hits)
    if mode == "keyword":
        return lexical
    if mode == "semantic":
        return semantic

    lexical_ranks = {
        (hit["kind"], hit["entity_id"]): rank
        for rank, hit in enumerate(lexical, 1)
    }
    semantic_ranks = {
        (hit["kind"], hit["entity_id"]): rank
        for rank, hit in enumerate(semantic, 1)
    }
    lexical_by_key = {
        (hit["kind"], hit["entity_id"]): hit for hit in lexical
    }
    semantic_by_key = {
        (hit["kind"], hit["entity_id"]): hit for hit in semantic
    }
    merged: list[dict] = []
    for key in lexical_by_key.keys() | semantic_by_key.keys():
        lexical_hit = lexical_by_key.get(key)
        semantic_hit = semantic_by_key.get(key)
        hit = dict(lexical_hit or semantic_hit or {})
        if lexical_hit is not None and semantic_hit is not None:
            for field in (
                "semantic_type",
                "semantic_similarity",
                "route_decision_id",
                "engine_version",
            ):
                if semantic_hit.get(field) is not None:
                    hit[field] = semantic_hit[field]
        keyword_rank = lexical_ranks.get(key)
        semantic_rank = semantic_ranks.get(key)
        identity_signal = 1.0 if hit.get("identity_id") or hit["kind"] in {
            "identity",
            "appearance",
        } else 0.0
        recency_signal = max(
            0.0,
            min(1.0, float((recency or {}).get(str(hit.get("media_file_id")), 0))),
        )
        reciprocal = 0.0
        if keyword_rank is not None:
            reciprocal += 0.55 / (60 + keyword_rank)
        if semantic_rank is not None:
            reciprocal += 0.40 / (60 + semantic_rank)
        score = 61 * reciprocal + 0.03 * identity_signal + 0.02 * recency_signal
        hit["score"] = round(score, 8)
        hit["ranking_signals"] = {
            "keyword_rank": keyword_rank,
            "semantic_rank": semantic_rank,
            "semantic_similarity": (
                semantic_hit.get("semantic_similarity")
                if semantic_hit is not None
                else None
            ),
            "identity": identity_signal,
            "recency": round(recency_signal, 6),
        }
        merged.append(hit)
    return sorted(
        merged,
        key=lambda item: (-item["score"], item["kind"], item["entity_id"]),
    )


@router.get("/workspace/overview")
async def workspace_overview(session: AsyncSession = Depends(get_session)):
    """The landing page in one call: per-project stats plus what needs attention."""
    projects = (
        (await session.execute(sa.select(Project).order_by(Project.created_at.desc())))
        .scalars()
        .all()
    )

    media_rows = (
        await session.execute(
            sa.select(
                MediaFile.project_id,
                sa.func.count(MediaFile.id),
                sa.func.count(MediaFile.id).filter(MediaFile.status == MediaStatus.READY),
                sa.func.coalesce(sa.func.sum(MediaFile.duration_ms), 0),
                sa.func.max(MediaFile.created_at),
            ).group_by(MediaFile.project_id)
        )
    ).all()
    media_by_project = {r[0]: r for r in media_rows}

    speaker_rows = (
        await session.execute(
            sa.select(
                MediaFile.project_id,
                sa.func.count(sa.distinct(Speaker.id)),
                sa.func.count(sa.distinct(Speaker.id)).filter(Speaker.global_speaker_id.is_(None)),
            )
            .join(SegmentRevision, SegmentRevision.id == MediaFile.current_revision_id)
            .join(Segment, Segment.revision_id == SegmentRevision.id)
            .join(Speaker, Speaker.id == Segment.speaker_id)
            .where(SegmentRevision.has_diarization.is_(True))
            .group_by(MediaFile.project_id)
        )
    ).all()
    speakers_by_project = {r[0]: r for r in speaker_rows}

    job_rows = (
        await session.execute(
            sa.select(Job.status, sa.func.count(Job.id))
            .where(
                Job.status.in_([JobStatus.FAILED, JobStatus.RUNNING, JobStatus.QUEUED]),
                sa.or_(Job.status != JobStatus.FAILED, Job.resolved_at.is_(None)),
            )
            .group_by(Job.status)
        )
    ).all()
    jobs = {
        status.value if hasattr(status, "value") else str(status): int(n) for status, n in job_rows
    }

    enrolling = (
        (
            await session.execute(
                sa.select(VoiceProfile)
                .where(VoiceProfile.status == VoiceProfileStatus.ENROLLING)
                .order_by(VoiceProfile.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    ready_profiles = (
        await session.execute(
            sa.select(sa.func.count(VoiceProfile.id)).where(
                VoiceProfile.status == VoiceProfileStatus.READY
            )
        )
    ).scalar_one()
    global_speakers = (
        await session.execute(sa.select(sa.func.count(GlobalSpeaker.id)))
    ).scalar_one()

    project_items = []
    total_unmatched = 0
    for p in projects:
        media = media_by_project.get(p.id)
        speakers = speakers_by_project.get(p.id)
        unmatched = int(speakers[2]) if speakers else 0
        total_unmatched += unmatched
        project_items.append(
            {
                "id": str(p.id),
                "name": p.name,
                "description": p.description,
                "created_at": p.created_at.isoformat(),
                "media_count": int(media[1]) if media else 0,
                "ready_count": int(media[2]) if media else 0,
                "total_duration_ms": int(media[3]) if media else 0,
                "last_media_at": media[4].isoformat() if media and media[4] else None,
                "speaker_count": int(speakers[1]) if speakers else 0,
                "unmatched_speakers": unmatched,
            }
        )

    return {
        "projects": project_items,
        "attention": {
            "failed_jobs": jobs.get("failed", 0),
            "running_jobs": jobs.get("running", 0) + jobs.get("queued", 0),
            "unmatched_speakers": total_unmatched,
            "enrolling_profiles": [{"id": str(v.id), "name": v.name} for v in enrolling],
            "global_speakers": int(global_speakers),
            "ready_profiles": int(ready_profiles),
        },
    }


@router.get("/projects/{project_id}/stats")
async def project_stats(project_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")

    media_row = (
        await session.execute(
            sa.select(
                sa.func.count(MediaFile.id),
                sa.func.count(MediaFile.id).filter(MediaFile.status == MediaStatus.READY),
                sa.func.coalesce(sa.func.sum(MediaFile.duration_ms), 0),
            ).where(MediaFile.project_id == project_id)
        )
    ).one()
    segment_count = (
        await session.execute(
            sa.select(sa.func.count(Segment.id))
            .join(SegmentRevision, SegmentRevision.id == Segment.revision_id)
            .join(MediaFile, MediaFile.current_revision_id == SegmentRevision.id)
            .where(
                MediaFile.project_id == project_id,
                SegmentRevision.has_diarization.is_(True),
            )
        )
    ).scalar_one()
    speaker_count = (
        await session.execute(
            sa.select(sa.func.count(sa.distinct(Segment.speaker_id)))
            .join(SegmentRevision, SegmentRevision.id == Segment.revision_id)
            .join(MediaFile, MediaFile.current_revision_id == SegmentRevision.id)
            .where(
                MediaFile.project_id == project_id,
                SegmentRevision.has_diarization.is_(True),
            )
        )
    ).scalar_one()
    render_count = (
        await session.execute(
            sa.select(sa.func.count(CloneRender.id))
            .join(MediaFile, MediaFile.id == CloneRender.media_file_id)
            .where(MediaFile.project_id == project_id)
        )
    ).scalar_one()
    failed_jobs = (
        await session.execute(
            sa.select(sa.func.count(Job.id)).where(
                Job.project_id == project_id,
                Job.status == JobStatus.FAILED,
                Job.resolved_at.is_(None),
            )
        )
    ).scalar_one()

    return {
        "media_count": int(media_row[0]),
        "ready_count": int(media_row[1]),
        "total_duration_ms": int(media_row[2]),
        "segment_count": int(segment_count),
        "speaker_count": int(speaker_count),
        "render_count": int(render_count),
        "failed_jobs": int(failed_jobs),
    }


@router.get("/search")
async def search(
    q: str = Query(min_length=2, max_length=200),
    project_id: uuid.UUID | None = None,
    session: AsyncSession = Depends(get_session),
):
    """Search media names, transcript text, speakers, voices and projects. Up to 40 hits."""
    pattern = f"%{q}%"
    results: list[dict] = []

    if project_id is None:
        for pid, pname, pdesc in (
            await session.execute(
                sa.select(Project.id, Project.name, Project.description)
                .where(sa.or_(Project.name.ilike(pattern), Project.description.ilike(pattern)))
                .limit(5)
            )
        ).all():
            results.append(
                {
                    "kind": "project",
                    "project_id": str(pid),
                    "project_name": pname,
                    "snippet": pdesc or "",
                }
            )
        for gid, gname, gnotes, gsecs in (
            await session.execute(
                sa.select(
                    GlobalSpeaker.id,
                    GlobalSpeaker.name,
                    GlobalSpeaker.notes,
                    GlobalSpeaker.sample_seconds,
                )
                .where(
                    sa.or_(GlobalSpeaker.name.ilike(pattern), GlobalSpeaker.notes.ilike(pattern))
                )
                .limit(5)
            )
        ).all():
            results.append(
                {
                    "kind": "speaker",
                    "global_speaker_id": str(gid),
                    "speaker_name": gname,
                    "snippet": gnotes or f"{gsecs:.0f}s of speech evidence",
                }
            )
        for vid, vname, vstatus in (
            await session.execute(
                sa.select(VoiceProfile.id, VoiceProfile.name, VoiceProfile.status)
                .where(
                    sa.or_(
                        VoiceProfile.name.ilike(pattern), VoiceProfile.description.ilike(pattern)
                    )
                )
                .limit(5)
            )
        ).all():
            results.append(
                {
                    "kind": "voice",
                    "voice_profile_id": str(vid),
                    "voice_name": vname,
                    "snippet": f"voice profile · {vstatus}",
                }
            )
    else:
        for sid, slabel, snotes in (
            await session.execute(
                sa.select(Speaker.id, Speaker.label, Speaker.notes)
                .where(
                    Speaker.project_id == project_id,
                    sa.or_(Speaker.label.ilike(pattern), Speaker.notes.ilike(pattern)),
                )
                .limit(5)
            )
        ).all():
            results.append(
                {
                    "kind": "project_speaker",
                    "speaker_id": str(sid),
                    "project_id": str(project_id),
                    "speaker_name": slabel,
                    "snippet": snotes or "",
                }
            )

    name_stmt = (
        sa.select(MediaFile.id, MediaFile.display_name, Project.id, Project.name)
        .join(Project, Project.id == MediaFile.project_id)
        .where(MediaFile.display_name.ilike(pattern))
        .limit(10)
    )
    if project_id:
        name_stmt = name_stmt.where(MediaFile.project_id == project_id)
    for mid, mname, pid, pname in (await session.execute(name_stmt)).all():
        results.append(
            {
                "media_file_id": str(mid),
                "media_name": mname,
                "project_id": str(pid),
                "project_name": pname,
                "kind": "name",
                "snippet": mname,
                "start_ms": None,
            }
        )

    text_stmt = (
        sa.select(
            MediaFile.id,
            MediaFile.display_name,
            Project.id,
            Project.name,
            Segment.text,
            Segment.start_ms,
            Speaker.label,
        )
        .join(MediaFile, MediaFile.current_revision_id == Segment.revision_id)
        .join(Project, Project.id == MediaFile.project_id)
        .outerjoin(Speaker, Speaker.id == Segment.speaker_id)
        .where(Segment.text.ilike(pattern))
        .order_by(MediaFile.id, Segment.start_ms)
        .limit(25)
    )
    if project_id:
        text_stmt = text_stmt.where(MediaFile.project_id == project_id)
    for mid, mname, pid, pname, text, start_ms, label in (await session.execute(text_stmt)).all():
        lowered = (text or "").lower()
        idx = lowered.find(q.lower())
        snippet = (
            (text or "")[max(0, idx - 40) : idx + len(q) + 60] if idx >= 0 else (text or "")[:100]
        )
        results.append(
            {
                "media_file_id": str(mid),
                "media_name": mname,
                "project_id": str(pid),
                "project_name": pname,
                "kind": "text",
                "snippet": f"[{label or '?'}] …{snippet}…",
                "start_ms": start_ms,
            }
        )
    return results[:40]


@router.get("/search/v2")
async def search_v2(
    q: str = Query(min_length=2, max_length=200),
    project_id: uuid.UUID | None = None,
    kinds: str | None = Query(
        default=None,
        description=(
            "Comma-separated result kinds: project, media, transcript, identity, "
            "appearance, metadata, caption, provenance"
        ),
    ),
    media_kind: MediaKind | None = None,
    status: MediaStatus | None = None,
    identity_id: uuid.UUID | None = None,
    captured_from: datetime | None = None,
    captured_to: datetime | None = None,
    duration_min_ms: int | None = Query(default=None, ge=0),
    duration_max_ms: int | None = Query(default=None, ge=0),
    model_id: str | None = Query(default=None, min_length=1, max_length=100),
    min_confidence: float | None = Query(default=None, ge=0, le=1),
    identity_scope: IdentityScope | None = None,
    ranking: SearchRanking = Query(
        default="hybrid",
        description="keyword, evaluated semantic, or reciprocal-rank hybrid retrieval",
    ),
    minimum_semantic_similarity: float = Query(default=0.2, ge=-1, le=1),
    external_processing_allowed: bool = Query(
        default=False,
        description="Permit an evaluated hosted provider to process this search query.",
    ),
    cursor: str | None = None,
    limit: int = Query(default=40, ge=1, le=100),
    interaction: bool = Query(
        default=False,
        description="Issue actor-bound feedback tokens and retain a content-free impression.",
    ),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    registry: EngineRegistry | None = Depends(get_registry),
    app_settings: Settings | None = Depends(get_app_settings),
):
    """Ranked cross-modal search with FTS, fuzzy names, facets, and seek targets."""
    query = " ".join(q.split())
    if (
        duration_min_ms is not None
        and duration_max_ms is not None
        and duration_min_ms > duration_max_ms
    ):
        raise HTTPException(422, "duration_min_ms must not exceed duration_max_ms")
    if identity_id is not None:
        await _require_searchable_identity(session, actor, identity_id, project_id)
    pattern = f"%{query}%"
    requested_kinds = {
        value.strip().casefold() for value in (kinds or "").split(",") if value.strip()
    }
    supported_kinds = {
        "project",
        "media",
        "transcript",
        "identity",
        "appearance",
        "metadata",
        "caption",
        "provenance",
    }
    if requested_kinds - supported_kinds:
        raise HTTPException(
            422,
            f"unsupported search kinds: {', '.join(sorted(requested_kinds - supported_kinds))}",
        )
    material_query = {
        "q": query.casefold(),
        "project_id": str(project_id) if project_id else None,
        "kinds": sorted(requested_kinds),
        "media_kind": media_kind.value if media_kind else None,
        "status": status.value if status else None,
        "identity_id": str(identity_id) if identity_id else None,
        "captured_from": captured_from.isoformat() if captured_from else None,
        "captured_to": captured_to.isoformat() if captured_to else None,
        "duration_min_ms": duration_min_ms,
        "duration_max_ms": duration_max_ms,
        "model_id": model_id,
        "min_confidence": min_confidence,
        "identity_scope": identity_scope.value if identity_scope else None,
        "ranking": ranking,
        "minimum_semantic_similarity": minimum_semantic_similarity,
        "external_processing_allowed": external_processing_allowed,
    }
    query_hash = hashlib.sha256(
        json.dumps(material_query, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    offset = _decode_search_cursor(cursor, query_hash)
    fetch_limit = min(500, offset + limit + 100)
    hits: list[dict] = []

    def wants(kind: str) -> bool:
        return not requested_kinds or kind in requested_kinds

    def media_predicates() -> list:
        predicates = []
        if project_id is not None:
            predicates.append(MediaFile.project_id == project_id)
        if media_kind is not None:
            predicates.append(MediaFile.kind == media_kind)
        if status is not None:
            predicates.append(MediaFile.status == status)
        if captured_from is not None:
            predicates.append(MediaFile.captured_at >= captured_from)
        if captured_to is not None:
            predicates.append(MediaFile.captured_at <= captured_to)
        if duration_min_ms is not None:
            predicates.append(MediaFile.duration_ms >= duration_min_ms)
        if duration_max_ms is not None:
            predicates.append(MediaFile.duration_ms <= duration_max_ms)
        if identity_id is not None:
            predicates.append(
                sa.exists(
                    sa.select(IdentityObservation.id).where(
                        IdentityObservation.media_file_id == MediaFile.id,
                        IdentityObservation.identity_id == identity_id,
                        IdentityObservation.status == ObservationStatus.ACTIVE,
                    )
                )
            )
        return predicates

    if wants("project") and project_id is None:
        project_score = sa.func.similarity(Project.name, query)
        project_rows = (
            await session.execute(
                sa.select(
                    Project.id,
                    Project.name,
                    Project.description,
                    project_score.label("score"),
                )
                .where(
                    sa.or_(
                        Project.name.ilike(pattern),
                        Project.description.ilike(pattern),
                        project_score >= 0.2,
                    )
                )
                .order_by(sa.desc("score"), Project.id)
                .limit(fetch_limit)
            )
        ).all()
        for pid, name, description, score in project_rows:
            hits.append(
                {
                    "kind": "project",
                    "entity_id": str(pid),
                    "project_id": str(pid),
                    "project_name": name,
                    "title": name,
                    "snippet": _search_snippet(description, query),
                    "score": round(max(float(score or 0), 0.25), 6),
                }
            )

    matched_identity_ids: list[uuid.UUID] = []
    if wants("identity") or wants("appearance"):
        alias_score = sa.func.coalesce(
            sa.func.max(sa.func.similarity(IdentityAlias.value, query)),
            0.0,
        )
        external_id_score = sa.func.coalesce(
            sa.func.max(sa.func.similarity(IdentityExternalId.value, query)),
            0.0,
        )
        identity_score = sa.func.greatest(
            sa.func.similarity(Identity.display_name, query),
            alias_score,
            external_id_score,
        )
        identity_statement = (
            sa.select(
                Identity.id,
                Identity.display_name,
                Identity.description,
                Identity.scope,
                identity_score.label("score"),
            )
            .outerjoin(IdentityAlias, IdentityAlias.identity_id == Identity.id)
            .outerjoin(
                IdentityExternalId,
                IdentityExternalId.identity_id == Identity.id,
            )
            .where(
                Identity.status == IdentityStatus.ACTIVE,
                _identity_disclosure_predicate(actor, project_id),
                sa.or_(
                    Identity.display_name.ilike(pattern),
                    Identity.description.ilike(pattern),
                    IdentityAlias.value.ilike(pattern),
                    IdentityExternalId.value.ilike(pattern),
                    sa.func.similarity(Identity.display_name, query) >= 0.2,
                    sa.func.similarity(IdentityAlias.value, query) >= 0.2,
                    sa.func.similarity(IdentityExternalId.value, query) >= 0.2,
                ),
            )
            .group_by(
                Identity.id,
                Identity.display_name,
                Identity.description,
            )
            .order_by(sa.desc("score"), Identity.id)
            .limit(fetch_limit)
        )
        if project_id is not None:
            identity_statement = identity_statement.where(
                sa.exists(
                    sa.select(IdentityObservation.id).where(
                        IdentityObservation.identity_id == Identity.id,
                        IdentityObservation.project_id == project_id,
                        IdentityObservation.status == ObservationStatus.ACTIVE,
                    )
                )
            )
        identity_rows = (await session.execute(identity_statement)).all()
        matched_identity_ids = [row[0] for row in identity_rows]
        if wants("identity"):
            for iid, name, description, scope, score in identity_rows:
                hits.append(
                    {
                        "kind": "identity",
                        "entity_id": str(iid),
                        "identity_id": str(iid),
                        "title": name,
                        "identity_name": name,
                        "identity_scope": scope.value,
                        "snippet": _search_snippet(description, query),
                        "score": round(max(float(score or 0), 0.3), 6),
                    }
                )

    if wants("media"):
        name_score = sa.func.similarity(MediaFile.display_name, query)
        metadata_matches = sa.or_(
            sa.cast(MediaFile.tags, sa.Text).ilike(pattern),
            sa.cast(MediaFile.external_ids, sa.Text).ilike(pattern),
            sa.cast(MediaFile.source_metadata, sa.Text).ilike(pattern),
        )
        media_statement = (
            sa.select(
                MediaFile.id,
                MediaFile.display_name,
                MediaFile.kind,
                MediaFile.status,
                MediaFile.duration_ms,
                MediaFile.project_id,
                Project.name,
                name_score.label("score"),
            )
            .join(Project, Project.id == MediaFile.project_id)
            .where(
                *media_predicates(),
                sa.or_(
                    MediaFile.display_name.ilike(pattern),
                    MediaFile.original_filename.ilike(pattern),
                    name_score >= 0.2,
                    metadata_matches,
                ),
            )
            .order_by(sa.desc("score"), MediaFile.id)
            .limit(fetch_limit)
        )
        for mid, name, kind, media_status, duration_ms, pid, project_name, score in (
            await session.execute(media_statement)
        ).all():
            hits.append(
                {
                    "kind": "media",
                    "entity_id": str(mid),
                    "media_file_id": str(mid),
                    "media_name": name,
                    "media_kind": kind.value,
                    "status": media_status.value,
                    "duration_ms": duration_ms,
                    "project_id": str(pid),
                    "project_name": project_name,
                    "title": name,
                    "snippet": name,
                    "start_ms": None,
                    "score": round(max(float(score or 0), 0.2), 6),
                }
            )

    if wants("metadata"):
        metadata_statement = (
            sa.select(
                MediaFile.id,
                MediaFile.display_name,
                MediaFile.kind,
                MediaFile.status,
                MediaFile.duration_ms,
                MediaFile.project_id,
                Project.name,
                MediaFile.source_metadata,
            )
            .join(Project, Project.id == MediaFile.project_id)
            .where(
                *media_predicates(),
                sa.cast(MediaFile.source_metadata, sa.Text).ilike(pattern),
            )
            .order_by(MediaFile.id)
            .limit(fetch_limit)
        )
        for (
            mid,
            media_name,
            kind,
            media_status,
            duration_ms,
            pid,
            project_name,
            metadata,
        ) in (await session.execute(metadata_statement)).all():
            for category, text in _searchable_metadata_matches(metadata, query):
                hits.append(
                    {
                        "kind": "metadata",
                        "entity_id": f"{mid}:{category}",
                        "media_file_id": str(mid),
                        "media_name": media_name,
                        "media_kind": kind.value,
                        "status": media_status.value,
                        "duration_ms": duration_ms,
                        "project_id": str(pid),
                        "project_name": project_name,
                        "title": media_name,
                        "snippet": f"{category.upper()}: {_search_snippet(text, query)}",
                        "metadata_type": category,
                        "start_ms": None,
                        "score": 0.42,
                    }
                )

    timeline_filters_absent = all(
        value is None
        for value in (
            media_kind,
            status,
            captured_from,
            captured_to,
            duration_min_ms,
            duration_max_ms,
        )
    )
    if wants("caption") and timeline_filters_absent:
        caption_statement = (
            sa.select(
                TimelineRevision.id,
                TimelineRevision.snapshot,
                EditSequence.id,
                EditSequence.name,
                EditSequence.frame_rate_num,
                EditSequence.frame_rate_den,
                EditProject.id,
                EditProject.name,
                EditProject.project_id,
                Project.name,
            )
            .join(
                EditSequence,
                EditSequence.current_revision_id == TimelineRevision.id,
            )
            .join(EditProject, EditProject.id == EditSequence.edit_project_id)
            .join(Project, Project.id == EditProject.project_id)
            .where(
                sa.cast(TimelineRevision.snapshot["captions"], sa.Text).ilike(pattern)
            )
            .order_by(EditProject.project_id, EditSequence.id)
            .limit(fetch_limit)
        )
        if project_id is not None:
            caption_statement = caption_statement.where(EditProject.project_id == project_id)
        if identity_id is not None:
            caption_statement = caption_statement.where(
                sa.cast(TimelineRevision.snapshot["captions"], sa.Text).ilike(
                    f"%{identity_id}%"
                )
            )
        for (
            revision_id,
            snapshot,
            sequence_id,
            sequence_name,
            frame_rate_num,
            frame_rate_den,
            edit_project_id,
            edit_project_name,
            pid,
            project_name,
        ) in (await session.execute(caption_statement)).all():
            for index, caption in enumerate((snapshot or {}).get("captions") or []):
                if not isinstance(caption, dict):
                    continue
                text = str(caption.get("text") or "")
                if query.casefold() not in text.casefold():
                    continue
                caption_id = str(caption.get("id") or f"{revision_id}:{index}")
                start_frame = max(0, int(caption.get("start_frame") or 0))
                start_ms = round(start_frame * 1000 * frame_rate_den / frame_rate_num)
                hits.append(
                    {
                        "kind": "caption",
                        "entity_id": caption_id[:64],
                        "project_id": str(pid),
                        "project_name": project_name,
                        "title": f"{edit_project_name} · {sequence_name}",
                        "snippet": _search_snippet(text, query),
                        "start_ms": start_ms,
                        "edit_project_id": str(edit_project_id),
                        "sequence_id": str(sequence_id),
                        "timeline_revision_id": str(revision_id),
                        "score": 0.62,
                    }
                )

    if wants("transcript") and media_kind not in {MediaKind.IMAGE}:
        vector = sa.func.to_tsvector("simple", sa.func.coalesce(Segment.text, ""))
        tsquery = sa.func.websearch_to_tsquery("simple", query)
        rank = sa.func.ts_rank_cd(vector, tsquery)
        transcript_statement = (
            sa.select(
                MediaFile.id,
                MediaFile.display_name,
                MediaFile.kind,
                MediaFile.status,
                MediaFile.duration_ms,
                MediaFile.project_id,
                Project.name,
                Segment.id,
                Segment.text,
                Segment.start_ms,
                Segment.end_ms,
                Speaker.label,
                rank.label("score"),
            )
            .join(MediaFile, MediaFile.current_revision_id == Segment.revision_id)
            .join(Project, Project.id == MediaFile.project_id)
            .outerjoin(Speaker, Speaker.id == Segment.speaker_id)
            .where(
                *media_predicates(),
                sa.or_(vector.op("@@")(tsquery), Segment.text.ilike(pattern)),
            )
            .order_by(sa.desc("score"), MediaFile.id, Segment.start_ms, Segment.id)
            .limit(fetch_limit)
        )
        for (
            mid,
            media_name,
            kind,
            media_status,
            duration_ms,
            pid,
            project_name,
            segment_id,
            text,
            start_ms,
            end_ms,
            speaker,
            score,
        ) in (await session.execute(transcript_statement)).all():
            hits.append(
                {
                    "kind": "transcript",
                    "entity_id": str(segment_id),
                    "media_file_id": str(mid),
                    "media_name": media_name,
                    "media_kind": kind.value,
                    "status": media_status.value,
                    "duration_ms": duration_ms,
                    "project_id": str(pid),
                    "project_name": project_name,
                    "title": media_name,
                    "snippet": f"[{speaker or '?'}] {_search_snippet(text, query)}",
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "score": round(max(float(score or 0), 0.1), 6),
                }
            )

    if wants("provenance") and actor.role == UserRole.ADMIN:
        provenance_statement = (
            sa.select(
                Asset.id,
                Asset.kind,
                Asset.sha256,
                Asset.engine_id,
                Asset.engine_version,
                Asset.meta,
                MediaFile.id,
                MediaFile.display_name,
                MediaFile.kind,
                MediaFile.status,
                MediaFile.duration_ms,
                MediaFile.project_id,
                Project.name,
            )
            .join(MediaFile, MediaFile.id == Asset.media_file_id)
            .join(Project, Project.id == MediaFile.project_id)
            .where(
                *media_predicates(),
                sa.or_(
                    Asset.engine_id.ilike(pattern),
                    Asset.engine_version.ilike(pattern),
                    Asset.sha256.ilike(pattern),
                    sa.cast(Asset.kind, sa.Text).ilike(pattern),
                    sa.cast(Asset.meta, sa.Text).ilike(pattern),
                ),
            )
            .order_by(Asset.created_at.desc(), Asset.id)
            .limit(fetch_limit)
        )
        for (
            asset_id,
            asset_kind,
            sha256,
            engine_id,
            engine_version,
            _meta,
            mid,
            media_name,
            kind,
            media_status,
            duration_ms,
            pid,
            project_name,
        ) in (await session.execute(provenance_statement)).all():
            engine = " · ".join(
                value for value in (engine_id, engine_version) if value
            ) or "Studio"
            hits.append(
                {
                    "kind": "provenance",
                    "entity_id": str(asset_id),
                    "media_file_id": str(mid),
                    "media_name": media_name,
                    "media_kind": kind.value,
                    "status": media_status.value,
                    "duration_ms": duration_ms,
                    "project_id": str(pid),
                    "project_name": project_name,
                    "title": media_name,
                    "snippet": (
                        f"{asset_kind.value.replace('_', ' ')} · {engine} · "
                        f"sha256 {sha256[:12]}…"
                    ),
                    "asset_kind": asset_kind.value,
                    "model_id": engine_id,
                    "engine_version": engine_version,
                    "score": 0.48,
                }
            )

    if wants("appearance") and matched_identity_ids:
        appearance_filters = [
            IdentityObservation.identity_id.in_(matched_identity_ids),
            IdentityObservation.status == ObservationStatus.ACTIVE,
            _identity_disclosure_predicate(actor, project_id),
            *media_predicates(),
        ]
        if model_id is not None:
            appearance_filters.append(IdentityObservation.engine_id == model_id)
        if min_confidence is not None:
            appearance_filters.append(IdentityObservation.quality_score >= min_confidence)
        if identity_scope is not None:
            appearance_filters.append(Identity.scope == identity_scope)
        appearance_statement = (
            sa.select(
                IdentityObservation.id,
                IdentityObservation.identity_id,
                Identity.display_name,
                IdentityObservation.modality,
                IdentityObservation.start_ms,
                IdentityObservation.end_ms,
                MediaFile.id,
                MediaFile.display_name,
                MediaFile.kind,
                MediaFile.status,
                MediaFile.duration_ms,
                MediaFile.project_id,
                Project.name,
                IdentityObservation.quality_score,
                IdentityObservation.engine_id,
                Identity.scope,
            )
            .join(Identity, Identity.id == IdentityObservation.identity_id)
            .join(MediaFile, MediaFile.id == IdentityObservation.media_file_id)
            .join(Project, Project.id == MediaFile.project_id)
            .where(*appearance_filters)
            .order_by(
                Identity.display_name,
                MediaFile.id,
                IdentityObservation.start_ms,
                IdentityObservation.id,
            )
            .limit(fetch_limit)
        )
        for (
            observation_id,
            iid,
            identity_name,
            modality,
            start_ms,
            end_ms,
            mid,
            media_name,
            kind,
            media_status,
            duration_ms,
            pid,
            project_name,
            confidence,
            engine_id,
            scope,
        ) in (await session.execute(appearance_statement)).all():
            hits.append(
                {
                    "kind": "appearance",
                    "entity_id": str(observation_id),
                    "identity_id": str(iid),
                    "identity_name": identity_name,
                    "media_file_id": str(mid),
                    "media_name": media_name,
                    "media_kind": kind.value,
                    "status": media_status.value,
                    "duration_ms": duration_ms,
                    "modality": modality.value,
                    "model_id": engine_id,
                    "confidence": confidence,
                    "identity_scope": scope.value,
                    "project_id": str(pid),
                    "project_name": project_name,
                    "title": identity_name,
                    "snippet": f"{identity_name} in {media_name}",
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "score": 0.55,
                }
            )

    semantic_capable_kinds = {
        "project",
        "media",
        "transcript",
        "identity",
        "metadata",
        "caption",
    }
    semantic_items: list[dict] = []
    semantic_info: dict = {
        "status": "not_requested" if ranking == "keyword" else "unavailable",
        "hit_count": 0,
    }
    semantic_fingerprint = "keyword"
    semantic_applicable = (
        ranking != "keyword"
        and (
            not requested_kinds
            or bool(requested_kinds & semantic_capable_kinds)
        )
    )
    if semantic_applicable:
        if registry is None or app_settings is None:
            raise HTTPException(500, "semantic search dependencies are unavailable")
        try:
            semantic_items, semantic_info = await semantic_search.semantic_hits(
                session,
                registry=registry,
                settings=app_settings,
                query=query,
                project_id=project_id,
                requested_kinds=requested_kinds,
                actor_role=actor.role,
                actor_email=actor.email,
                identity_id=identity_id,
                limit=fetch_limit,
                minimum_similarity=minimum_semantic_similarity,
                external_processing_allowed=external_processing_allowed,
            )
        except semantic_search.SemanticSearchUnavailable:
            unavailable_detail = (
                "No evaluated semantic provider and current index are available "
                "for this scope."
            )
            if ranking == "semantic":
                raise HTTPException(503, unavailable_detail) from None
            semantic_info = {
                "status": "unavailable",
                "detail": unavailable_detail,
                "hit_count": 0,
            }
            semantic_fingerprint = "keyword-fallback"
        else:
            semantic_fingerprint = ":".join(
                (
                    str(semantic_info.get("provider_id") or ""),
                    str(semantic_info.get("evaluation_run_id") or ""),
                    str(semantic_info.get("engine_version") or ""),
                )
            )
    elif ranking != "keyword":
        semantic_info = {"status": "not_applicable", "hit_count": 0}
        semantic_fingerprint = "not-applicable"

    cursor_fingerprint = _cursor_semantic_fingerprint(cursor)
    if cursor_fingerprint is not None and cursor_fingerprint != semantic_fingerprint:
        raise HTTPException(
            422,
            "search cursor semantic provider/index no longer matches this query",
        )

    media_ids = {
        uuid.UUID(str(item["media_file_id"]))
        for item in [*hits, *semantic_items]
        if item.get("media_file_id")
    }
    recency: dict[str, float] = {}
    if media_ids:
        now = datetime.now(UTC)
        for media_id_value, captured_at, updated_at in (
            await session.execute(
                sa.select(
                    MediaFile.id,
                    MediaFile.captured_at,
                    MediaFile.updated_at,
                ).where(MediaFile.id.in_(media_ids))
            )
        ).all():
            source_time = captured_at or updated_at
            age_days = max(0.0, (now - source_time).total_seconds() / 86_400)
            recency[str(media_id_value)] = max(0.0, 1 - age_days / 365)
    applied_ranking: SearchRanking | str = ranking
    if ranking == "hybrid" and not semantic_items:
        applied_ranking = "keyword_fallback"
    ordered = _hybrid_rank(
        hits,
        semantic_items,
        mode=ranking,
        recency=recency,
    )
    if duration_min_ms is not None:
        ordered = [
            item
            for item in ordered
            if item.get("duration_ms") is not None
            and item["duration_ms"] >= duration_min_ms
        ]
    if duration_max_ms is not None:
        ordered = [
            item
            for item in ordered
            if item.get("duration_ms") is not None
            and item["duration_ms"] <= duration_max_ms
        ]
    if captured_from is not None:
        ordered = [
            item
            for item in ordered
            if item.get("_captured_at") is None
            or datetime.fromisoformat(item["_captured_at"]) >= captured_from
        ]
    if captured_to is not None:
        ordered = [
            item
            for item in ordered
            if item.get("_captured_at") is None
            or datetime.fromisoformat(item["_captured_at"]) <= captured_to
        ]
    if model_id is not None:
        ordered = [item for item in ordered if item.get("model_id") == model_id]
    if min_confidence is not None:
        ordered = [
            item
            for item in ordered
            if item.get("confidence") is not None
            and item["confidence"] >= min_confidence
        ]
    if identity_scope is not None:
        ordered = [
            item for item in ordered if item.get("identity_scope") == identity_scope.value
        ]
    facets = {
        "kind": dict(Counter(item["kind"] for item in ordered)),
        "media_kind": dict(
            Counter(item["media_kind"] for item in ordered if item.get("media_kind"))
        ),
        "status": dict(Counter(item["status"] for item in ordered if item.get("status"))),
        "modality": dict(Counter(item["modality"] for item in ordered if item.get("modality"))),
        "duration": dict(
            Counter(_duration_bucket(item.get("duration_ms")) for item in ordered)
        ),
        "model": dict(Counter(item["model_id"] for item in ordered if item.get("model_id"))),
        "confidence": dict(
            Counter(_confidence_bucket(item.get("confidence")) for item in ordered)
        ),
        "identity_scope": dict(
            Counter(
                item["identity_scope"] for item in ordered if item.get("identity_scope")
            )
        ),
    }
    for item in ordered:
        for private_key in tuple(
            key for key in item if key.startswith("_")
        ):
            item.pop(private_key, None)
    page = ordered[offset : offset + limit]
    next_cursor = (
        _encode_search_cursor(
            query_hash,
            offset + limit,
            semantic_fingerprint,
        )
        if offset + limit < len(ordered)
        else None
    )
    interaction_id = None
    if (
        interaction
        and actor.id is not None
        and actor.session_id is not None
    ):
        secret = get_settings().secret_key.get_secret_value()
        query_event = SearchQueryEvent(
            user_id=actor.id,
            project_id=project_id,
            query_digest=search_feedback.query_digest(secret, query_hash),
            match_count=len(ordered),
            returned_count=len(page),
            page_offset=offset,
            result_kinds=dict(Counter(item["kind"] for item in page)),
        )
        session.add(query_event)
        await session.flush()
        interaction_id = str(query_event.id)
        for index, item in enumerate(page, start=offset + 1):
            item["feedback_token"] = search_feedback.sign_token(
                secret,
                query_event_id=query_event.id,
                user_id=actor.id,
                result_kind=item["kind"],
                result_entity_id=item["entity_id"],
                rank=index,
            )
        await session.commit()
    return {
        "items": page,
        "facets": facets,
        "next_cursor": next_cursor,
        "query_hash": query_hash,
        "interaction_id": interaction_id,
        "ranking": {
            "requested": ranking,
            "applied": applied_ranking,
            "minimum_semantic_similarity": minimum_semantic_similarity,
            "external_processing_allowed": external_processing_allowed,
            "semantic": semantic_info,
        },
    }


@router.get(
    "/search/v2/semantic-index",
    response_model=schemas.SemanticIndexStatusOut,
)
async def semantic_index_status(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    try:
        return await semantic_search.project_index_status(session, project_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None


@router.post(
    "/search/v2/semantic-index",
    response_model=schemas.JobOut,
    status_code=201,
)
async def create_semantic_index(
    body: schemas.SemanticIndexCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    if actor.role != UserRole.ADMIN:
        raise HTTPException(403, "administrator role required")
    if await session.get(Project, body.project_id) is None:
        raise HTTPException(404, "project not found")
    active = await session.scalar(
        sa.select(
            sa.exists().where(
                Job.project_id == body.project_id,
                Job.type == JobType.INDEX_SEMANTIC_SEARCH,
                Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
            )
        )
    )
    if active:
        raise HTTPException(409, "semantic indexing is already queued or running")
    job = await job_queue.enqueue(
        session,
        type=JobType.INDEX_SEMANTIC_SEARCH,
        lane=Lane.CPU,
        project_id=body.project_id,
        payload={
            "project_id": str(body.project_id),
            "params": {
                "engine": body.engine,
                "max_documents": body.max_documents,
            },
        },
    )
    session.add(
        AuditEvent(
            actor=actor.email,
            action="semantic_search_index_requested",
            entity_type="project",
            entity_id=str(body.project_id),
            details={
                "job_id": str(job.id),
                "requested_engine": body.engine,
                "max_documents": body.max_documents,
                "external_processing_allowed": (
                    body.external_processing_allowed
                ),
                "allowed_data_locations": body.allowed_data_locations,
            },
        )
    )
    await session.commit()
    return job


@router.post("/search/v2/feedback", response_model=schemas.SearchFeedbackOut)
async def record_search_feedback(
    body: schemas.SearchFeedbackIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    if actor.id is None or actor.session_id is None:
        raise HTTPException(403, "search feedback requires a human browser session")
    try:
        token = search_feedback.verify_token(
            get_settings().secret_key.get_secret_value(),
            body.token,
            user_id=actor.id,
        )
    except search_feedback.FeedbackTokenError as exc:
        raise HTTPException(422, str(exc)) from None
    query_event = await session.get(SearchQueryEvent, token.query_event_id)
    if query_event is None or query_event.user_id != actor.id:
        raise HTTPException(404, "search interaction not found")
    now = datetime.now(UTC)
    values = {
        "id": uuid.uuid4(),
        "query_event_id": query_event.id,
        "user_id": actor.id,
        "result_kind": token.result_kind,
        "result_entity_id": token.result_entity_id,
        "rank": token.rank,
        "opened_at": now if body.action == "opened" else None,
        "judgment": body.action if body.action != "opened" else None,
        "judged_at": now if body.action != "opened" else None,
    }
    updates: dict = {
        "rank": token.rank,
        "updated_at": now,
    }
    if body.action == "opened":
        updates["opened_at"] = sa.func.coalesce(SearchResultFeedback.opened_at, now)
    else:
        updates["judgment"] = body.action
        updates["judged_at"] = now
    row = (
        await session.execute(
            pg_insert(SearchResultFeedback)
            .values(**values)
            .on_conflict_do_update(
                constraint="uq_search_feedback_event_result",
                set_=updates,
            )
            .returning(
                SearchResultFeedback.opened_at,
                SearchResultFeedback.judgment,
            )
        )
    ).one()
    await session.commit()
    return schemas.SearchFeedbackOut(
        recorded=True,
        opened=row.opened_at is not None,
        judgment=row.judgment,
    )


@router.get("/search/v2/quality", response_model=schemas.SearchQualityOut)
async def search_quality(
    days: int = Query(default=30, ge=1, le=365),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    if actor.role != UserRole.ADMIN:
        raise HTTPException(403, "administrator role required")
    cutoff = datetime.now(UTC) - timedelta(days=days)
    query_pages, zero_result_pages, result_impressions = (
        await session.execute(
            sa.select(
                sa.func.count(SearchQueryEvent.id),
                sa.func.count(SearchQueryEvent.id).filter(
                    SearchQueryEvent.match_count == 0
                ),
                sa.func.coalesce(sa.func.sum(SearchQueryEvent.returned_count), 0),
            ).where(SearchQueryEvent.created_at >= cutoff)
        )
    ).one()
    rows = (
        await session.execute(
            sa.select(
                SearchResultFeedback.result_kind,
                SearchResultFeedback.rank,
                SearchResultFeedback.opened_at,
                SearchResultFeedback.judgment,
            )
            .join(
                SearchQueryEvent,
                SearchQueryEvent.id == SearchResultFeedback.query_event_id,
            )
            .where(SearchQueryEvent.created_at >= cutoff)
        )
    ).all()
    opened_rows = [row for row in rows if row.opened_at is not None]
    judged_rows = [row for row in rows if row.judgment is not None]
    useful_rows = [row for row in rows if row.judgment == "useful"]
    not_useful_rows = [row for row in rows if row.judgment == "not_useful"]
    by_kind: dict[str, dict[str, int]] = {}
    for row in rows:
        entry = by_kind.setdefault(
            row.result_kind,
            {"opened": 0, "useful": 0, "not_useful": 0},
        )
        if row.opened_at is not None:
            entry["opened"] += 1
        if row.judgment == "useful":
            entry["useful"] += 1
        elif row.judgment == "not_useful":
            entry["not_useful"] += 1
    impressions = int(result_impressions or 0)
    return schemas.SearchQualityOut(
        days=days,
        query_pages=int(query_pages or 0),
        zero_result_pages=int(zero_result_pages or 0),
        result_impressions=impressions,
        opened_results=len(opened_rows),
        judged_results=len(judged_rows),
        useful_results=len(useful_rows),
        not_useful_results=len(not_useful_rows),
        click_through_rate=(
            round(len(opened_rows) / impressions, 6) if impressions else None
        ),
        useful_rate=(
            round(len(useful_rows) / len(judged_rows), 6) if judged_rows else None
        ),
        mean_reciprocal_open_rank=(
            round(sum(1 / row.rank for row in opened_rows) / len(opened_rows), 6)
            if opened_rows
            else None
        ),
        by_kind=by_kind,
    )


@router.get("/search/v2/export")
async def export_search_v2(
    q: str = Query(min_length=2, max_length=200),
    format_: SearchExportFormat = Query(default="csv", alias="format"),
    project_id: uuid.UUID | None = None,
    kinds: str | None = None,
    media_kind: MediaKind | None = None,
    status: MediaStatus | None = None,
    identity_id: uuid.UUID | None = None,
    captured_from: datetime | None = None,
    captured_to: datetime | None = None,
    duration_min_ms: int | None = Query(default=None, ge=0),
    duration_max_ms: int | None = Query(default=None, ge=0),
    model_id: str | None = Query(default=None, min_length=1, max_length=100),
    min_confidence: float | None = Query(default=None, ge=0, le=1),
    identity_scope: IdentityScope | None = None,
    ranking: SearchRanking = Query(default="hybrid"),
    minimum_semantic_similarity: float = Query(default=0.2, ge=-1, le=1),
    external_processing_allowed: bool = Query(default=False),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    registry: EngineRegistry = Depends(get_registry),
    app_settings: Settings = Depends(get_app_settings),
):
    """Export the caller's ranked result set."""
    items: list[dict] = []
    cursor: str | None = None
    facets: dict = {}
    query_hash = ""
    ranking_info: dict = {}
    while True:
        page = await search_v2(
            q=q,
            project_id=project_id,
            kinds=kinds,
            media_kind=media_kind,
            status=status,
            identity_id=identity_id,
            captured_from=captured_from,
            captured_to=captured_to,
            duration_min_ms=duration_min_ms,
            duration_max_ms=duration_max_ms,
            model_id=model_id,
            min_confidence=min_confidence,
            identity_scope=identity_scope,
            ranking=ranking,
            minimum_semantic_similarity=minimum_semantic_similarity,
            external_processing_allowed=external_processing_allowed,
            cursor=cursor,
            limit=100,
            interaction=False,
            actor=actor,
            session=session,
            registry=registry,
            app_settings=app_settings,
        )
        items.extend(page["items"])
        facets = page["facets"]
        query_hash = page["query_hash"]
        ranking_info = page["ranking"]
        cursor = page["next_cursor"]
        if cursor is None or len(items) >= 500:
            break
    items = items[:500]
    session.add(
        AuditEvent(
            actor=actor.email,
            action="search_results_exported",
            entity_type="search",
            entity_id=query_hash,
            details={
                "format": format_,
                "result_count": len(items),
                "project_id": str(project_id) if project_id else None,
                "kinds": kinds,
                "identity_scope": identity_scope.value if identity_scope else None,
            },
        )
    )
    await session.commit()

    headers = {
        "Content-Disposition": f'attachment; filename="studio-search-{query_hash[:12]}.{format_}"',
        "X-Search-Query-Hash": query_hash,
        "X-Result-Count": str(len(items)),
    }
    if format_ == "json":
        content = json.dumps(
            {
                "schema": "identity-media-studio.search-results.v1",
                "query_hash": query_hash,
                "exported_at": datetime.now().astimezone().isoformat(),
                "result_count": len(items),
                "facets": facets,
                "ranking": ranking_info,
                "items": items,
            },
            ensure_ascii=False,
            indent=2,
        )
        return Response(content=content, media_type="application/json", headers=headers)

    fields = [
        "rank",
        "kind",
        "entity_id",
        "title",
        "snippet",
        "score",
        "project_id",
        "project_name",
        "media_file_id",
        "media_name",
        "media_kind",
        "status",
        "duration_ms",
        "start_ms",
        "end_ms",
        "identity_id",
        "identity_name",
        "modality",
        "model_id",
        "confidence",
        "identity_scope",
        "metadata_type",
        "edit_project_id",
        "sequence_id",
        "timeline_revision_id",
        "asset_kind",
        "engine_version",
        "semantic_type",
        "semantic_similarity",
        "route_decision_id",
        "ranking_signals",
    ]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for rank, item in enumerate(items, 1):
        writer.writerow({"rank": rank, **item})
    return Response(content=output.getvalue(), media_type="text/csv", headers=headers)
