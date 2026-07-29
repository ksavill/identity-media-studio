"""Evaluated semantic indexing, freshness validation, and retrieval."""

from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from studio.core.config import Settings
from studio.db.models import (
    SEMANTIC_EMBEDDING_DIM,
    EditProject,
    EditSequence,
    EvaluationRun,
    Identity,
    IdentityObservation,
    IdentityScope,
    IdentityStatus,
    Job,
    MediaFile,
    MediaKind,
    ModelProvider,
    ObservationStatus,
    Project,
    ProviderUsage,
    RouteDecision,
    Segment,
    SemanticSearchDocument,
    SemanticSearchEmbedding,
    TimelineRevision,
    UserRole,
)
from studio.engines.base import EngineTask, SemanticEmbeddingEngine
from studio.engines.registry import EngineRegistry
from studio.services import provider_routing
from studio.services.engine_select import select_engine

MAX_DOCUMENT_TEXT = 6000
INDEX_BATCH_SIZE = 64
_METADATA_CATEGORIES = {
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
_METADATA_CONTAINERS = {"analysis", "enrichment", "enrichments", "metadata"}


class SemanticSearchUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class MetadataEntry:
    category: str
    text: str
    start_ms: int | None = None
    end_ms: int | None = None


@dataclass(frozen=True)
class SemanticSource:
    source_key: str
    project_id: uuid.UUID
    result_kind: str
    semantic_type: str
    entity_id: str
    title: str
    content: str
    media_file_id: uuid.UUID | None = None
    segment_id: uuid.UUID | None = None
    identity_id: uuid.UUID | None = None
    timeline_revision_id: uuid.UUID | None = None
    source_revision_id: uuid.UUID | None = None
    source_updated_at: datetime | None = None
    start_ms: int | None = None
    end_ms: int | None = None
    meta: dict = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.content.encode("utf-8")).hexdigest()


def _clean_text(value: object, *, limit: int = MAX_DOCUMENT_TEXT) -> str:
    parts: list[str] = []
    used = 0

    def append(text: str) -> None:
        nonlocal used
        cleaned = " ".join(text.split())
        if not cleaned or used >= limit:
            return
        piece = cleaned[: max(0, limit - used)]
        if piece:
            parts.append(piece)
            used += len(piece)

    def visit(current: object) -> None:
        if used >= limit:
            return
        if isinstance(current, str):
            append(current)
        elif isinstance(current, (int, float)) and not isinstance(current, bool):
            append(str(current))
        elif isinstance(current, list):
            for item in current[:100]:
                visit(item)
        elif isinstance(current, dict):
            for key in sorted(current)[:100]:
                if str(key).casefold() in {"label", "name", "text", "title", "value"}:
                    visit(current[key])

    visit(value)
    return " · ".join(parts)[:limit]


def _bounded_milliseconds(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if 0 <= parsed <= 2_147_483_647 else None


def allowlisted_metadata_entries(metadata: dict | None) -> list[MetadataEntry]:
    """Extract only explicitly searchable enrichment values and safe time bounds."""
    entries: list[MetadataEntry] = []

    def add(category: str, value: object) -> None:
        values = value if isinstance(value, list) else [value]
        for item in values[:100]:
            text = _clean_text(item)
            if not text:
                continue
            start_ms = (
                _bounded_milliseconds(item.get("start_ms"))
                if isinstance(item, dict)
                else None
            )
            end_ms = (
                _bounded_milliseconds(item.get("end_ms"))
                if isinstance(item, dict)
                else None
            )
            if start_ms is not None and end_ms is not None and end_ms < start_ms:
                end_ms = None
            entries.append(MetadataEntry(category, text, start_ms, end_ms))

    def visit(current: object) -> None:
        if isinstance(current, dict):
            for key, value in current.items():
                normalized = str(key).strip().casefold().replace("-", "_")
                category = _METADATA_CATEGORIES.get(normalized)
                if category:
                    add(category, value)
                if normalized in _METADATA_CONTAINERS:
                    visit(value)
        elif isinstance(current, list):
            for item in current[:100]:
                visit(item)

    visit(metadata or {})
    unique: dict[tuple[str, str, int | None, int | None], MetadataEntry] = {}
    for entry in entries:
        unique[(entry.category, entry.text, entry.start_ms, entry.end_ms)] = entry
    return list(unique.values())[:200]


def _source_key(*parts: object) -> str:
    payload = "\x1f".join(str(part) for part in parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate_embedding_batch(values: object, expected_rows: int) -> np.ndarray:
    array = np.asarray(values, dtype=np.float32)
    if array.shape != (expected_rows, SEMANTIC_EMBEDDING_DIM):
        raise SemanticSearchUnavailable(
            "semantic provider returned an incompatible embedding shape"
        )
    if not np.isfinite(array).all():
        raise SemanticSearchUnavailable("semantic provider returned non-finite values")
    norms = np.linalg.norm(array, axis=1, keepdims=True)
    if np.any(norms <= 1e-12):
        raise SemanticSearchUnavailable("semantic provider returned a zero vector")
    return array / norms


async def collect_project_sources(
    session: AsyncSession,
    project_id: uuid.UUID,
    *,
    max_documents: int,
) -> tuple[list[SemanticSource], bool]:
    project = await session.get(Project, project_id)
    if project is None:
        raise ValueError("project not found")
    sources: list[SemanticSource] = []

    def append(source: SemanticSource) -> None:
        if len(sources) <= max_documents:
            sources.append(source)

    project_content = _clean_text([project.name, project.description])
    if project_content:
        append(
            SemanticSource(
                source_key=_source_key("project", project.id),
                project_id=project.id,
                result_kind="project",
                semantic_type="project_description",
                entity_id=str(project.id),
                title=project.name,
                content=project_content,
                source_updated_at=project.updated_at,
            )
        )

    media_rows = list(
        (
            await session.execute(
                sa.select(MediaFile)
                .where(MediaFile.project_id == project_id)
                .order_by(MediaFile.id)
            )
        ).scalars()
    )
    for media in media_rows:
        media_content = _clean_text([media.display_name, media.tags])
        if media_content:
            append(
                SemanticSource(
                    source_key=_source_key("media", media.id),
                    project_id=project_id,
                    media_file_id=media.id,
                    result_kind="media",
                    semantic_type="media_catalog",
                    entity_id=str(media.id),
                    title=media.display_name,
                    content=media_content,
                    source_updated_at=media.updated_at,
                )
            )
        for index, entry in enumerate(
            allowlisted_metadata_entries(media.source_metadata)
        ):
            semantic_type = f"metadata_{entry.category}"
            if media.kind == MediaKind.IMAGE and entry.category in {
                "caption",
                "description",
                "object",
                "location",
                "event",
            }:
                semantic_type = "image_description"
            elif (
                media.kind in {MediaKind.VIDEO, MediaKind.COMPOUND}
                and entry.start_ms is not None
                and entry.category in {"caption", "description", "event", "object"}
            ):
                semantic_type = "scene_description"
            append(
                SemanticSource(
                    source_key=_source_key(
                        "metadata",
                        media.id,
                        entry.category,
                        index,
                        hashlib.sha256(entry.text.encode()).hexdigest(),
                    ),
                    project_id=project_id,
                    media_file_id=media.id,
                    result_kind="metadata",
                    semantic_type=semantic_type,
                    entity_id=f"{media.id}:{entry.category}:{index}"[:64],
                    title=media.display_name,
                    content=entry.text,
                    source_updated_at=media.updated_at,
                    start_ms=entry.start_ms,
                    end_ms=entry.end_ms,
                    meta={"metadata_type": entry.category},
                )
            )

    transcript_rows = (
        await session.execute(
            sa.select(
                Segment,
                MediaFile.id,
                MediaFile.display_name,
                MediaFile.current_revision_id,
            )
            .join(MediaFile, MediaFile.current_revision_id == Segment.revision_id)
            .where(
                MediaFile.project_id == project_id,
                Segment.text.is_not(None),
                sa.func.length(sa.func.trim(Segment.text)) > 0,
            )
            .order_by(MediaFile.id, Segment.start_ms, Segment.id)
        )
    ).all()
    for segment, media_id, media_name, revision_id in transcript_rows:
        content = _clean_text(segment.text)
        if content:
            append(
                SemanticSource(
                    source_key=_source_key("transcript", segment.id, revision_id),
                    project_id=project_id,
                    media_file_id=media_id,
                    segment_id=segment.id,
                    result_kind="transcript",
                    semantic_type="transcript",
                    entity_id=str(segment.id),
                    title=media_name,
                    content=content,
                    source_revision_id=revision_id,
                    start_ms=segment.start_ms,
                    end_ms=segment.end_ms,
                )
            )

    timeline_rows = (
        await session.execute(
            sa.select(
                TimelineRevision,
                EditSequence.id,
                EditSequence.name,
                EditSequence.frame_rate_num,
                EditSequence.frame_rate_den,
                EditProject.id,
                EditProject.name,
            )
            .join(EditSequence, EditSequence.current_revision_id == TimelineRevision.id)
            .join(EditProject, EditProject.id == EditSequence.edit_project_id)
            .where(EditProject.project_id == project_id)
            .order_by(EditProject.id, EditSequence.id)
        )
    ).all()
    for (
        revision,
        sequence_id,
        sequence_name,
        frame_rate_num,
        frame_rate_den,
        edit_project_id,
        edit_project_name,
    ) in timeline_rows:
        for index, caption in enumerate((revision.snapshot or {}).get("captions") or []):
            if not isinstance(caption, dict):
                continue
            content = _clean_text(caption.get("text"))
            if not content:
                continue
            caption_id = str(caption.get("id") or f"{revision.id}:{index}")[:64]
            start_frame = max(0, int(caption.get("start_frame") or 0))
            end_frame = max(start_frame, int(caption.get("end_frame") or start_frame))
            append(
                SemanticSource(
                    source_key=_source_key("caption", revision.id, caption_id),
                    project_id=project_id,
                    result_kind="caption",
                    semantic_type="timeline_caption",
                    entity_id=caption_id,
                    title=f"{edit_project_name} · {sequence_name}",
                    content=content,
                    timeline_revision_id=revision.id,
                    source_revision_id=revision.id,
                    start_ms=round(
                        start_frame * 1000 * frame_rate_den / frame_rate_num
                    ),
                    end_ms=round(
                        end_frame * 1000 * frame_rate_den / frame_rate_num
                    ),
                    meta={
                        "edit_project_id": str(edit_project_id),
                        "sequence_id": str(sequence_id),
                        "timeline_revision_id": str(revision.id),
                    },
                )
            )

    identity_rows = list(
        (
            await session.execute(
                sa.select(Identity)
                .join(
                    IdentityObservation,
                    IdentityObservation.identity_id == Identity.id,
                )
                .where(
                    Identity.status == IdentityStatus.ACTIVE,
                    IdentityObservation.project_id == project_id,
                    IdentityObservation.status == ObservationStatus.ACTIVE,
                )
                .group_by(Identity.id)
                .order_by(Identity.id)
            )
        ).scalars()
    )
    for identity in identity_rows:
        content = _clean_text([identity.display_name, identity.description])
        if content:
            append(
                SemanticSource(
                    source_key=_source_key("identity", project_id, identity.id),
                    project_id=project_id,
                    identity_id=identity.id,
                    result_kind="identity",
                    semantic_type="identity_description",
                    entity_id=str(identity.id),
                    title=identity.display_name,
                    content=content,
                    source_updated_at=identity.updated_at,
                )
            )

    truncated = len(sources) > max_documents
    return sources[:max_documents], truncated


def _document_values(source: SemanticSource) -> dict:
    return {
        "source_key": source.source_key,
        "project_id": source.project_id,
        "media_file_id": source.media_file_id,
        "segment_id": source.segment_id,
        "identity_id": source.identity_id,
        "timeline_revision_id": source.timeline_revision_id,
        "result_kind": source.result_kind,
        "semantic_type": source.semantic_type,
        "entity_id": source.entity_id,
        "title": source.title[:500],
        "content": source.content[:MAX_DOCUMENT_TEXT],
        "content_hash": source.content_hash,
        "source_revision_id": source.source_revision_id,
        "source_updated_at": source.source_updated_at,
        "start_ms": source.start_ms,
        "end_ms": source.end_ms,
        "meta": source.meta,
    }


async def index_project(
    *,
    session_factory: async_sessionmaker,
    registry: EngineRegistry,
    settings: Settings,
    job_id: uuid.UUID,
    project_id: uuid.UUID,
    requested_engine: str | None,
    max_documents: int,
    actor: str,
    progress,
) -> dict:
    request_id = f"job:{job_id}:semantic-index"
    async with session_factory() as session:
        engine, secrets = await select_engine(
            session,
            registry,
            EngineTask.SEMANTIC_EMBEDDING,
            settings,
            requested_engine,
            project_id=project_id,
            request_id=request_id,
            job_id=job_id,
        )
        if not isinstance(engine, SemanticEmbeddingEngine):
            raise RuntimeError("selected provider violates the semantic embedding contract")
        job = await session.get(Job, job_id)
        if job is None or not job.route_decision_ids:
            raise RuntimeError("semantic index route decision was not retained")
        decision = await session.get(
            RouteDecision,
            uuid.UUID(str(job.route_decision_ids[-1])),
        )
        if (
            decision is None
            or decision.selected_provider_id is None
            or decision.evaluation_run_id is None
        ):
            raise RuntimeError("semantic index has no promoted evaluated provider")
        provider = await session.get(ModelProvider, decision.selected_provider_id)
        evaluation = await session.get(EvaluationRun, decision.evaluation_run_id)
        if provider is None or evaluation is None:
            raise RuntimeError("semantic provider provenance disappeared")
        decision_id = decision.id
        provider_id = provider.id
        evaluation_id = evaluation.id
        collected_sources, truncated = await collect_project_sources(
            session,
            project_id,
            max_documents=max_documents,
        )
        sources = collected_sources
        existing_rows = (
            await session.execute(
                sa.select(
                    SemanticSearchDocument.source_key,
                    SemanticSearchDocument.content_hash,
                )
                .join(
                    SemanticSearchEmbedding,
                    SemanticSearchEmbedding.document_id == SemanticSearchDocument.id,
                )
                .where(
                    SemanticSearchDocument.project_id == project_id,
                    SemanticSearchEmbedding.provider_id == provider_id,
                    SemanticSearchEmbedding.evaluation_run_id == evaluation_id,
                    SemanticSearchEmbedding.content_hash
                    == SemanticSearchDocument.content_hash,
                )
            )
        ).all()
        existing = {row.source_key: row.content_hash for row in existing_rows}

    changed = [
        source
        for source in sources
        if existing.get(source.source_key) != source.content_hash
    ]
    vectors: dict[str, list[float]] = {}
    started = time.perf_counter()
    for offset in range(0, len(changed), INDEX_BATCH_SIZE):
        batch = changed[offset : offset + INDEX_BATCH_SIZE]
        raw = await asyncio.to_thread(
            engine.embed_texts,
            [source.content for source in batch],
            {},
            secrets,
        )
        normalized = validate_embedding_batch(raw, len(batch))
        for source, vector in zip(batch, normalized, strict=True):
            vectors[source.source_key] = vector.tolist()
        await progress(
            0.1 + 0.7 * ((offset + len(batch)) / max(1, len(changed))),
            f"embedded {min(offset + len(batch), len(changed))} of {len(changed)} changed documents",
        )

    async with session_factory() as session:
        source_keys = [source.source_key for source in sources]
        if source_keys:
            await session.execute(
                sa.delete(SemanticSearchDocument).where(
                    SemanticSearchDocument.project_id == project_id,
                    SemanticSearchDocument.source_key.not_in(source_keys),
                )
            )
        else:
            await session.execute(
                sa.delete(SemanticSearchDocument).where(
                    SemanticSearchDocument.project_id == project_id
                )
            )
        document_ids: dict[str, uuid.UUID] = {}
        for offset in range(0, len(sources), 500):
            batch = sources[offset : offset + 500]
            statement = (
                pg_insert(SemanticSearchDocument)
                .values([_document_values(source) for source in batch])
                .on_conflict_do_update(
                    index_elements=[SemanticSearchDocument.source_key],
                    set_={
                        "project_id": sa.text("excluded.project_id"),
                        "media_file_id": sa.text("excluded.media_file_id"),
                        "segment_id": sa.text("excluded.segment_id"),
                        "identity_id": sa.text("excluded.identity_id"),
                        "timeline_revision_id": sa.text(
                            "excluded.timeline_revision_id"
                        ),
                        "result_kind": sa.text("excluded.result_kind"),
                        "semantic_type": sa.text("excluded.semantic_type"),
                        "entity_id": sa.text("excluded.entity_id"),
                        "title": sa.text("excluded.title"),
                        "content": sa.text("excluded.content"),
                        "content_hash": sa.text("excluded.content_hash"),
                        "source_revision_id": sa.text("excluded.source_revision_id"),
                        "source_updated_at": sa.text("excluded.source_updated_at"),
                        "start_ms": sa.text("excluded.start_ms"),
                        "end_ms": sa.text("excluded.end_ms"),
                        "meta": sa.text("excluded.meta"),
                        "updated_at": sa.func.now(),
                    },
                )
                .returning(
                    SemanticSearchDocument.id,
                    SemanticSearchDocument.source_key,
                )
            )
            for document_id, source_key in (await session.execute(statement)).all():
                document_ids[source_key] = document_id
        changed_ids = [
            document_ids[source.source_key]
            for source in changed
            if source.source_key in document_ids
        ]
        if changed_ids:
            await session.execute(
                sa.delete(SemanticSearchEmbedding).where(
                    SemanticSearchEmbedding.document_id.in_(changed_ids)
                )
            )
            await session.execute(
                pg_insert(SemanticSearchEmbedding).values(
                    [
                        {
                            "document_id": document_ids[source.source_key],
                            "provider_id": provider_id,
                            "evaluation_run_id": evaluation_id,
                            "engine_id": engine.id,
                            "engine_version": engine.version,
                            "dimension": SEMANTIC_EMBEDDING_DIM,
                            "embedding": vectors[source.source_key],
                            "content_hash": source.content_hash,
                        }
                        for source in changed
                    ]
                )
            )
        current_job = await session.get(Job, job_id)
        if current_job is not None:
            payload = dict(current_job.payload or {})
            payload["semantic_index_result"] = {
                "documents": len(sources),
                "embedded": len(changed),
                "reused": len(sources) - len(changed),
                "truncated": truncated,
                "provider_id": str(provider_id),
                "evaluation_run_id": str(evaluation_id),
                "engine_id": engine.id,
                "engine_version": engine.version,
            }
            current_job.payload = payload
        await session.commit()
        existing_usage = await session.scalar(
            sa.select(ProviderUsage.id).where(
                ProviderUsage.route_decision_id == decision_id,
                ProviderUsage.attempt == max(1, current_job.attempts if current_job else 1),
            )
        )
        if existing_usage is None:
            current_decision = await session.get(RouteDecision, decision_id)
            current_provider = await session.get(ModelProvider, provider_id)
            if current_decision is None or current_provider is None:
                raise RuntimeError("semantic provider provenance disappeared")
            await provider_routing.record_usage(
                session,
                decision=current_decision,
                provider=current_provider,
                attempt=max(1, current_job.attempts if current_job else 1),
                units=sum(len(source.content) for source in changed) / 1000,
                latency_ms=(time.perf_counter() - started) * 1000,
                success=True,
            )
    return {
        "documents": len(sources),
        "embedded": len(changed),
        "reused": len(sources) - len(changed),
        "truncated": truncated,
        "provider_id": str(provider_id),
        "evaluation_run_id": str(evaluation_id),
        "engine_id": engine.id,
        "engine_version": engine.version,
    }


def _identity_visibility(
    *,
    actor_role: UserRole,
    project_id: uuid.UUID | None,
):
    if actor_role == UserRole.ADMIN:
        return sa.true()
    project_visible = (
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
    return sa.or_(Identity.scope == IdentityScope.WORKSPACE, project_visible)


def _fresh_document_predicate(
    *,
    actor_role: UserRole,
    project_id: uuid.UUID | None,
):
    document = SemanticSearchDocument
    return sa.or_(
        sa.and_(
            document.result_kind == "project",
            Project.updated_at == document.source_updated_at,
        ),
        sa.and_(
            document.result_kind.in_(["media", "metadata"]),
            MediaFile.updated_at == document.source_updated_at,
        ),
        sa.and_(
            document.result_kind == "transcript",
            MediaFile.current_revision_id == document.source_revision_id,
            Segment.revision_id == document.source_revision_id,
        ),
        sa.and_(
            document.result_kind == "caption",
            sa.exists(
                sa.select(EditSequence.id).where(
                    EditSequence.current_revision_id
                    == document.timeline_revision_id
                )
            ),
        ),
        sa.and_(
            document.result_kind == "identity",
            Identity.status == IdentityStatus.ACTIVE,
            Identity.updated_at == document.source_updated_at,
            _identity_visibility(
                actor_role=actor_role,
                project_id=project_id,
            ),
        ),
    )


async def semantic_hits(
    session: AsyncSession,
    *,
    registry: EngineRegistry,
    settings: Settings,
    query: str,
    project_id: uuid.UUID | None,
    requested_kinds: set[str],
    actor_role: UserRole,
    actor_email: str,
    identity_id: uuid.UUID | None,
    limit: int,
    minimum_similarity: float,
    external_processing_allowed: bool,
) -> tuple[list[dict], dict]:
    request_id = f"search-semantic:{uuid.uuid4()}"
    try:
        engine, secrets = await select_engine(
            session,
            registry,
            EngineTask.SEMANTIC_EMBEDDING,
            settings,
            project_id=project_id,
            routing_context={
                "expected_units": len(query) / 1000,
                "external_processing_allowed": external_processing_allowed,
            },
            request_id=request_id,
        )
    except (KeyError, RuntimeError, ValueError) as exc:
        raise SemanticSearchUnavailable(str(exc)) from None
    if not isinstance(engine, SemanticEmbeddingEngine):
        raise SemanticSearchUnavailable(
            "selected provider violates the semantic embedding contract"
        )
    decision = await session.scalar(
        sa.select(RouteDecision)
        .where(RouteDecision.request_id == request_id)
        .order_by(RouteDecision.created_at.desc())
    )
    if (
        decision is None
        or decision.selected_provider_id is None
        or decision.evaluation_run_id is None
    ):
        raise SemanticSearchUnavailable("semantic route has no promoted evaluation")
    provider = await session.get(ModelProvider, decision.selected_provider_id)
    if provider is None:
        raise SemanticSearchUnavailable("selected semantic provider disappeared")
    started = time.perf_counter()
    try:
        raw = await asyncio.to_thread(engine.embed_texts, [query], {}, secrets)
        query_vector = validate_embedding_batch(raw, 1)[0].tolist()
    except Exception as exc:
        await provider_routing.record_usage(
            session,
            decision=decision,
            provider=provider,
            attempt=1,
            units=len(query) / 1000,
            latency_ms=(time.perf_counter() - started) * 1000,
            success=False,
            error_code="provider_unavailable",
        )
        if isinstance(exc, SemanticSearchUnavailable):
            raise
        raise SemanticSearchUnavailable(f"semantic provider failed: {exc}") from None
    await provider_routing.record_usage(
        session,
        decision=decision,
        provider=provider,
        attempt=1,
        units=len(query) / 1000,
        latency_ms=(time.perf_counter() - started) * 1000,
        success=True,
    )

    distance = SemanticSearchEmbedding.embedding.cosine_distance(query_vector)
    statement = (
        sa.select(
            SemanticSearchDocument,
            distance.label("distance"),
            Project.name.label("project_name"),
            MediaFile.display_name.label("media_name"),
            MediaFile.kind.label("media_kind"),
            MediaFile.status.label("media_status"),
            MediaFile.duration_ms,
            MediaFile.captured_at,
            Identity.display_name.label("identity_name"),
            Identity.scope.label("identity_scope"),
        )
        .join(
            SemanticSearchEmbedding,
            SemanticSearchEmbedding.document_id == SemanticSearchDocument.id,
        )
        .join(Project, Project.id == SemanticSearchDocument.project_id)
        .outerjoin(MediaFile, MediaFile.id == SemanticSearchDocument.media_file_id)
        .outerjoin(Segment, Segment.id == SemanticSearchDocument.segment_id)
        .outerjoin(Identity, Identity.id == SemanticSearchDocument.identity_id)
        .where(
            SemanticSearchEmbedding.provider_id == provider.id,
            SemanticSearchEmbedding.evaluation_run_id
            == decision.evaluation_run_id,
            SemanticSearchEmbedding.content_hash
            == SemanticSearchDocument.content_hash,
            _fresh_document_predicate(
                actor_role=actor_role,
                project_id=project_id,
            ),
            distance <= 1 - minimum_similarity,
        )
        .order_by(distance, SemanticSearchDocument.id)
        .limit(min(5000, max(limit, limit * 5)))
    )
    if project_id is not None:
        statement = statement.where(
            SemanticSearchDocument.project_id == project_id
        )
    if identity_id is not None:
        statement = statement.where(
            sa.or_(
                SemanticSearchDocument.identity_id == identity_id,
                sa.and_(
                    SemanticSearchDocument.media_file_id.is_not(None),
                    sa.exists(
                        sa.select(IdentityObservation.id).where(
                            IdentityObservation.identity_id == identity_id,
                            IdentityObservation.media_file_id
                            == SemanticSearchDocument.media_file_id,
                            IdentityObservation.status
                            == ObservationStatus.ACTIVE,
                        )
                    ),
                ),
            )
        )
    semantic_kinds = {
        "project",
        "media",
        "transcript",
        "identity",
        "metadata",
        "caption",
    }
    if requested_kinds:
        statement = statement.where(
            SemanticSearchDocument.result_kind.in_(
                requested_kinds & semantic_kinds
            )
        )
    rows = (await session.execute(statement)).all()
    hits: list[dict] = []
    for row in rows:
        document = row[0]
        similarity = max(-1.0, min(1.0, 1 - float(row.distance)))
        title = document.title
        if document.result_kind == "project":
            title = row.project_name
        elif document.result_kind in {"media", "metadata", "transcript"}:
            title = row.media_name or document.title
        elif document.result_kind == "identity":
            title = row.identity_name or document.title
        hit = {
            "kind": document.result_kind,
            "entity_id": document.entity_id[:64],
            "project_id": str(document.project_id),
            "project_name": row.project_name,
            "media_file_id": (
                str(document.media_file_id)
                if document.media_file_id is not None
                else None
            ),
            "media_name": row.media_name,
            "media_kind": (
                row.media_kind.value if row.media_kind is not None else None
            ),
            "status": (
                row.media_status.value
                if row.media_status is not None
                else None
            ),
            "duration_ms": row.duration_ms,
            "title": title,
            "snippet": document.content[:240],
            "start_ms": document.start_ms,
            "end_ms": document.end_ms,
            "semantic_type": document.semantic_type,
            "semantic_similarity": round(similarity, 6),
            "model_id": engine.id,
            "engine_version": engine.version,
            "route_decision_id": str(decision.id),
            "score": similarity,
            "_semantic_score": similarity,
            "_recency_at": (
                row.captured_at.isoformat()
                if row.captured_at is not None
                else None
            ),
            "_captured_at": (
                row.captured_at.isoformat()
                if row.captured_at is not None
                else None
            ),
            **dict(document.meta or {}),
        }
        if document.result_kind == "identity":
            hit.update(
                {
                    "identity_id": str(document.identity_id),
                    "identity_name": title,
                    "identity_scope": (
                        row.identity_scope.value
                        if row.identity_scope is not None
                        else None
                    ),
                }
            )
        hits.append(hit)
        if len(hits) >= limit:
            break
    return hits, {
        "status": "ready" if hits else "index_empty",
        "provider_id": str(provider.id),
        "provider_key": provider.key,
        "evaluation_run_id": str(decision.evaluation_run_id),
        "engine_id": engine.id,
        "engine_version": engine.version,
        "route_decision_id": str(decision.id),
        "hit_count": len(hits),
    }


async def project_index_status(
    session: AsyncSession,
    project_id: uuid.UUID,
) -> dict:
    if await session.get(Project, project_id) is None:
        raise ValueError("project not found")
    rows = (
        await session.execute(
            sa.select(
                ModelProvider.id.label("provider_id"),
                ModelProvider.key.label("provider_key"),
                SemanticSearchEmbedding.evaluation_run_id,
                SemanticSearchEmbedding.engine_id,
                SemanticSearchEmbedding.engine_version,
                sa.func.count(SemanticSearchEmbedding.id).label(
                    "embedding_count"
                ),
                sa.func.max(SemanticSearchEmbedding.created_at).label(
                    "indexed_at"
                ),
            )
            .join(
                SemanticSearchEmbedding,
                SemanticSearchEmbedding.provider_id == ModelProvider.id,
            )
            .join(
                SemanticSearchDocument,
                SemanticSearchDocument.id
                == SemanticSearchEmbedding.document_id,
            )
            .where(SemanticSearchDocument.project_id == project_id)
            .group_by(
                ModelProvider.id,
                ModelProvider.key,
                SemanticSearchEmbedding.evaluation_run_id,
                SemanticSearchEmbedding.engine_id,
                SemanticSearchEmbedding.engine_version,
            )
            .order_by(ModelProvider.key, SemanticSearchEmbedding.evaluation_run_id)
        )
    ).all()
    document_count = int(
        await session.scalar(
            sa.select(sa.func.count(SemanticSearchDocument.id)).where(
                SemanticSearchDocument.project_id == project_id
            )
        )
        or 0
    )
    fresh_document_count = int(
        await session.scalar(
            sa.select(sa.func.count(SemanticSearchDocument.id))
            .join(Project, Project.id == SemanticSearchDocument.project_id)
            .outerjoin(
                MediaFile,
                MediaFile.id == SemanticSearchDocument.media_file_id,
            )
            .outerjoin(
                Segment,
                Segment.id == SemanticSearchDocument.segment_id,
            )
            .outerjoin(
                Identity,
                Identity.id == SemanticSearchDocument.identity_id,
            )
            .where(
                SemanticSearchDocument.project_id == project_id,
                _fresh_document_predicate(
                    actor_role=UserRole.ADMIN,
                    project_id=project_id,
                ),
            )
        )
        or 0
    )
    return {
        "project_id": str(project_id),
        "document_count": document_count,
        "fresh_document_count": fresh_document_count,
        "stale_document_count": max(
            0,
            document_count - fresh_document_count,
        ),
        "indexes": [
            {
                "provider_id": str(row.provider_id),
                "provider_key": row.provider_key,
                "evaluation_run_id": str(row.evaluation_run_id),
                "engine_id": row.engine_id,
                "engine_version": row.engine_version,
                "embedding_count": int(row.embedding_count),
                "indexed_at": (
                    row.indexed_at.isoformat()
                    if row.indexed_at is not None
                    else None
                ),
            }
            for row in rows
        ],
    }
