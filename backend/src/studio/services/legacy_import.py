"""One-time, local migration helpers for the V2 and V3 applications.

These functions always copy audio into V4's content-addressed store. Legacy paths are
read only by the explicit CLI migration command; they are never saved as runtime paths.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlparse

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from studio.db.models import (
    AssetKind,
    AuditEvent,
    JobType,
    Lane,
    MediaFile,
    Project,
    SegmentSource,
)
from studio.engines.base import SegmentDraft
from studio.jobs import queue
from studio.services import assets as assets_svc
from studio.services import segments as segments_svc
from studio.storage import LocalStorage
from studio.storage.local import sha256_file

_AUDIO_EXTENSIONS = {
    ".aac",
    ".flac",
    ".m4a",
    ".mp3",
    ".oga",
    ".ogg",
    ".opus",
    ".wav",
    ".wave",
    ".webm",
}
_GENERIC_SPEAKER = re.compile(r"^(?:SPEAKER|speaker)[_-]?\d+$")


@dataclass(slots=True)
class ImportStats:
    projects_created: int = 0
    projects_reused: int = 0
    media_imported: int = 0
    media_skipped: int = 0
    revisions_imported: int = 0
    missing_files: list[str] = field(default_factory=list)


@dataclass(slots=True)
class V3Recording:
    source_id: str
    project_source_id: str
    project_name: str
    project_description: str
    title: str
    original_filename: str | None
    audio_uri: str
    transcript_uri: str | None
    duration_seconds: int | None


def _json_object(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _safe_source_ext(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    return ext if re.fullmatch(r"[a-z0-9]{1,10}", ext) else "bin"


def _scoped_speaker(media_stem: str, speaker: object) -> str:
    label = str(speaker or "SPEAKER_00").strip()[:160] or "SPEAKER_00"
    if _GENERIC_SPEAKER.fullmatch(label):
        return f"{media_stem[:80]}::{label}"
    return label


def _seconds(value: object) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result >= 0 else None


def parse_v3_transcript(path: Path, media_stem: str) -> list[SegmentDraft]:
    """Read V3 raw/masked transcript JSON, accepting its known provider variants."""
    payload = _json_object(path)
    rows = payload.get("segments", [])
    if not isinstance(rows, list):
        return []
    drafts: list[SegmentDraft] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if "start_ms" in row:
            start_ms = int(_seconds(row.get("start_ms")) or 0)
            end_ms = int(_seconds(row.get("end_ms")) or 0)
        else:
            start = _seconds(row.get("start"))
            end = _seconds(row.get("end"))
            if start is None or end is None:
                continue
            start_ms, end_ms = round(start * 1000), round(end * 1000)
        if end_ms <= start_ms:
            continue
        speaker = (
            row.get("display_name") or row.get("speaker_name") or row.get("speaker") or "SPEAKER_00"
        )
        confidence = _seconds(row.get("confidence"))
        drafts.append(
            SegmentDraft(
                start_ms=start_ms,
                end_ms=end_ms,
                speaker_label=_scoped_speaker(media_stem, speaker),
                confidence=confidence,
                text=str(row["text"]).strip() if row.get("text") is not None else None,
            )
        )
    return drafts


def _v2_speaker_name(
    rttm_name: str,
    media_stem: str,
    local_speaker: str,
    mapping: dict,
    metadata: dict,
) -> tuple[str, str]:
    global_id = mapping.get(f"{rttm_name}::{local_speaker}")
    if global_id:
        details = metadata.get(str(global_id), {})
        if isinstance(details, dict) and details.get("custom_name"):
            return str(details["custom_name"])[:200], str(global_id)
        return str(global_id)[:200], str(global_id)
    return _scoped_speaker(media_stem, local_speaker), local_speaker


def parse_v2_rttm(project_dir: Path, rttm_path: Path) -> list[SegmentDraft]:
    """Parse V2 RTTM and approximately distribute its per-speaker text over spans."""
    mapping = _json_object(project_dir / "global_speaker_mapping.json")
    metadata = _json_object(project_dir / "speaker_metadata.json")
    records: list[tuple[SegmentDraft, str]] = []
    try:
        lines = rttm_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return []
    for line in lines:
        parts = line.split()
        if len(parts) < 8 or parts[0].upper() != "SPEAKER":
            continue
        start = _seconds(parts[3])
        duration = _seconds(parts[4])
        if start is None or duration is None or duration <= 0:
            continue
        label, transcript_key = _v2_speaker_name(
            rttm_path.name, rttm_path.stem, parts[7], mapping, metadata
        )
        records.append(
            (
                SegmentDraft(
                    start_ms=round(start * 1000),
                    end_ms=round((start + duration) * 1000),
                    speaker_label=label,
                ),
                transcript_key,
            )
        )

    transcript_dir = project_dir / "transcriptions" / rttm_path.stem
    for transcript_key in {key for _, key in records}:
        transcript = transcript_dir / f"{transcript_key}.txt"
        try:
            words = transcript.read_text(encoding="utf-8").split()
        except (OSError, UnicodeError):
            continue
        matching = [draft for draft, key in records if key == transcript_key]
        total_ms = sum(draft.end_ms - draft.start_ms for draft in matching)
        position = 0
        for index, draft in enumerate(matching):
            if index == len(matching) - 1:
                end = len(words)
            else:
                share = (draft.end_ms - draft.start_ms) / total_ms if total_ms else 0
                end = min(len(words), position + round(len(words) * share))
            draft.text = " ".join(words[position:end]) or None
            position = end
    return [draft for draft, _ in records]


def resolve_file_uri(uri: str, storage_root: Path | None = None) -> Path | None:
    """Resolve V3's file:// URIs, including Windows drive-letter URIs."""
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        raw = unquote(f"//{parsed.netloc}{parsed.path}" if parsed.netloc else parsed.path)
        if os.name == "nt" and re.match(r"^/[A-Za-z]:/", raw):
            raw = raw[1:]
        path = Path(raw)
    elif not parsed.scheme:
        path = Path(uri)
        if not path.is_absolute() and storage_root is not None:
            path = storage_root / path
    else:
        return None
    return path.expanduser().resolve()


async def _project_for_source(
    session: AsyncSession,
    *,
    source_key: str,
    preferred_name: str,
    description: str,
    version: str,
    stats: ImportStats,
) -> Project:
    projects = list((await session.execute(sa.select(Project))).scalars())
    for project in projects:
        legacy = project.settings.get("legacy_import", {}) if project.settings else {}
        if legacy.get("source_key") == source_key:
            stats.projects_reused += 1
            return project

    used = {project.name for project in projects}
    name = preferred_name[:200] or f"Imported {version.upper()}"
    if name in used:
        base = name[:185]
        index = 2
        while f"{base} ({index})" in used:
            index += 1
        name = f"{base} ({index})"
    project = Project(
        name=name,
        description=description,
        settings={"legacy_import": {"version": version, "source_key": source_key}},
    )
    session.add(project)
    await session.flush()
    stats.projects_created += 1
    return project


async def _import_media(
    session: AsyncSession,
    storage: LocalStorage,
    project: Project,
    source: Path,
    *,
    display_name: str,
    duration_ms: int | None,
    drafts: list[SegmentDraft],
    source_version: str,
    source_id: str,
    stats: ImportStats,
) -> None:
    if not source.is_file():
        stats.missing_files.append(str(source))
        return
    digest = sha256_file(source)
    existing = (
        await session.execute(
            sa.select(MediaFile).where(
                MediaFile.project_id == project.id, MediaFile.sha256 == digest
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        stats.media_skipped += 1
        return

    media = MediaFile(
        project_id=project.id,
        display_name=(display_name or source.name)[:400],
        sha256=digest,
        size_bytes=source.stat().st_size,
        duration_ms=duration_ms,
    )
    session.add(media)
    await session.flush()
    await assets_svc.add_asset(
        session,
        storage,
        project_id=project.id,
        media_file_id=media.id,
        kind=AssetKind.SOURCE,
        src=source,
        ext=_safe_source_ext(source),
        meta={"legacy_version": source_version, "legacy_source_id": source_id},
    )
    await queue.enqueue(
        session,
        type=JobType.INGEST,
        lane=Lane.CPU,
        payload={"media_file_id": str(media.id)},
        project_id=project.id,
        media_file_id=media.id,
    )
    if drafts:
        await segments_svc.create_revision(
            session,
            media,
            drafts,
            author=f"{source_version}-import",
            note=f"Imported from {source_version.upper()}; transcript timing may be approximate",
            source=SegmentSource.HUMAN,
        )
        stats.revisions_imported += 1
    session.add(
        AuditEvent(
            actor="legacy-import",
            action="legacy_media_imported",
            entity_type="media_file",
            entity_id=str(media.id),
            details={"source_version": source_version, "source_id": source_id},
        )
    )
    stats.media_imported += 1


def _v2_audio_files(project_dir: Path) -> list[Path]:
    uploads = [
        path
        for path in (project_dir / "uploads").glob("*")
        if path.is_file() and path.suffix.lower() in _AUDIO_EXTENSIONS
    ]
    upload_stems = {re.sub(r"[^\w.\-]", "", p.stem.replace(" ", "_")) for p in uploads}
    converted = [
        path
        for path in (project_dir / "wav_conversions").glob("*.wav")
        if path.stem not in upload_stems
    ]
    return sorted(uploads + converted)


async def import_v2_projects(
    session: AsyncSession, storage: LocalStorage, projects_root: Path
) -> ImportStats:
    root = projects_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"V2 projects root not found: {root}")
    stats = ImportStats()
    for project_dir in sorted(path for path in root.iterdir() if path.is_dir()):
        source_key = f"v2:{hashlib.sha256(str(project_dir).encode()).hexdigest()}"
        project = await _project_for_source(
            session,
            source_key=source_key,
            preferred_name=project_dir.name,
            description=f"Imported from V2 project {project_dir}",
            version="v2",
            stats=stats,
        )
        for audio in _v2_audio_files(project_dir):
            sanitized_stem = re.sub(r"[^\w.\-]", "", audio.stem.replace(" ", "_"))
            rttm = project_dir / "diarized_audio" / f"{sanitized_stem}.rttm"
            drafts = parse_v2_rttm(project_dir, rttm) if rttm.is_file() else []
            await _import_media(
                session,
                storage,
                project,
                audio,
                display_name=audio.name,
                duration_ms=None,
                drafts=drafts,
                source_version="v2",
                source_id=str(audio.resolve()),
                stats=stats,
            )
        await session.commit()
    return stats


async def read_v3_recordings(
    source_database_url: str, tenant_id: uuid.UUID | None = None
) -> list[V3Recording]:
    engine = create_async_engine(source_database_url, pool_pre_ping=True)
    if tenant_id:
        query_text = """
        SELECT r.id::text AS source_id,
               COALESCE(p.id::text, 'unassigned:' || r.tenant_id::text) AS project_source_id,
               COALESCE(p.name, t.name || ' - Unassigned') AS project_name,
               COALESCE(p.description, '') AS project_description,
               r.title, r.original_filename, r.storage_uri, r.raw_transcript_uri,
               r.duration_seconds
          FROM recordings r
          JOIN tenants t ON t.id = r.tenant_id
          LEFT JOIN projects p ON p.id = r.project_id
         WHERE r.tenant_id = :tenant_id
         ORDER BY t.name, p.name NULLS LAST, r.created_at
        """
    else:
        query_text = """
        SELECT r.id::text AS source_id,
               COALESCE(p.id::text, 'unassigned:' || r.tenant_id::text) AS project_source_id,
               COALESCE(p.name, t.name || ' - Unassigned') AS project_name,
               COALESCE(p.description, '') AS project_description,
               r.title, r.original_filename, r.storage_uri, r.raw_transcript_uri,
               r.duration_seconds
          FROM recordings r
          JOIN tenants t ON t.id = r.tenant_id
          LEFT JOIN projects p ON p.id = r.project_id
         ORDER BY t.name, p.name NULLS LAST, r.created_at
        """
    query = sa.text(query_text)
    try:
        async with engine.connect() as connection:
            rows = (await connection.execute(query, {"tenant_id": tenant_id})).mappings()
            return [
                V3Recording(
                    source_id=row["source_id"],
                    project_source_id=row["project_source_id"],
                    project_name=row["project_name"],
                    project_description=row["project_description"],
                    title=row["title"],
                    original_filename=row["original_filename"],
                    audio_uri=row["storage_uri"],
                    transcript_uri=row["raw_transcript_uri"],
                    duration_seconds=row["duration_seconds"],
                )
                for row in rows
            ]
    finally:
        await engine.dispose()


async def import_v3_database(
    session: AsyncSession,
    storage: LocalStorage,
    source_database_url: str,
    *,
    storage_root: Path | None = None,
    tenant_id: uuid.UUID | None = None,
) -> ImportStats:
    records = await read_v3_recordings(source_database_url, tenant_id)
    stats = ImportStats()
    projects: dict[str, Project] = {}
    for record in records:
        project = projects.get(record.project_source_id)
        if project is None:
            project = await _project_for_source(
                session,
                source_key=f"v3:{record.project_source_id}",
                preferred_name=record.project_name,
                description=record.project_description,
                version="v3",
                stats=stats,
            )
            projects[record.project_source_id] = project
        audio = resolve_file_uri(record.audio_uri, storage_root)
        if audio is None:
            stats.missing_files.append(record.audio_uri)
            continue
        transcript = (
            resolve_file_uri(record.transcript_uri, storage_root) if record.transcript_uri else None
        )
        drafts = (
            parse_v3_transcript(transcript, audio.stem)
            if transcript is not None and transcript.is_file()
            else []
        )
        await _import_media(
            session,
            storage,
            project,
            audio,
            display_name=record.original_filename or record.title,
            duration_ms=record.duration_seconds * 1000 if record.duration_seconds else None,
            drafts=drafts,
            source_version="v3",
            source_id=record.source_id,
            stats=stats,
        )
    await session.commit()
    return stats
