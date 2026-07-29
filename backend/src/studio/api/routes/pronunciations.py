"""Project pronunciation dictionary CRUD and deterministic preview."""

import hashlib
import uuid

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from studio.api import schemas
from studio.api.deps import AuthenticatedUser, get_session, require_user
from studio.db.models import (
    AuditEvent,
    Project,
    PronunciationDictionary,
    PronunciationEntry,
)
from studio.services import pronunciations

router = APIRouter(
    tags=["pronunciations"],
    dependencies=[Depends(require_user)],
)


async def _require_project(session: AsyncSession, project_id: uuid.UUID) -> Project:
    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    return project


async def _state_for_update(
    session: AsyncSession,
    project_id: uuid.UUID,
    actor: str,
) -> PronunciationDictionary:
    state = await session.scalar(
        sa.select(PronunciationDictionary)
        .where(PronunciationDictionary.project_id == project_id)
        .with_for_update()
    )
    if state is None:
        state = PronunciationDictionary(
            project_id=project_id,
            revision=0,
            created_by=actor,
            updated_by=actor,
        )
        session.add(state)
        await session.flush()
    return state


async def _entries(
    session: AsyncSession,
    project_id: uuid.UUID,
    *,
    active_only: bool,
) -> list[PronunciationEntry]:
    statement = sa.select(PronunciationEntry).where(PronunciationEntry.project_id == project_id)
    if active_only:
        statement = statement.where(PronunciationEntry.active.is_(True))
    return list(
        (
            await session.execute(
                statement.order_by(
                    PronunciationEntry.language,
                    PronunciationEntry.normalized_phrase,
                    PronunciationEntry.alphabet,
                    PronunciationEntry.id,
                )
            )
        )
        .scalars()
        .all()
    )


async def _active_snapshot(
    session: AsyncSession,
    project_id: uuid.UUID,
) -> dict:
    return await pronunciations.load_active_snapshot(session, project_id)


async def _dictionary_out(
    session: AsyncSession,
    project_id: uuid.UUID,
) -> schemas.PronunciationDictionaryOut:
    state = await session.get(PronunciationDictionary, project_id)
    entries = await _entries(session, project_id, active_only=False)
    active = [entry for entry in entries if entry.active]
    snapshot = pronunciations.dictionary_snapshot(
        project_id=project_id,
        revision=state.revision if state is not None else 0,
        entries=active,
    )
    return schemas.PronunciationDictionaryOut(
        project_id=project_id,
        revision=snapshot["revision"],
        fingerprint=snapshot["fingerprint"],
        entries=[schemas.PronunciationEntryOut.model_validate(entry) for entry in entries],
    )


def _validation_error(exc: ValueError) -> HTTPException:
    return HTTPException(422, str(exc))


def _entry_values(
    *,
    phrase: str,
    pronunciation: str,
    alphabet: str,
    language: str,
    case_sensitive: bool,
) -> dict:
    try:
        clean, normalized = pronunciations.clean_phrase(
            phrase,
            case_sensitive=case_sensitive,
        )
        return {
            "phrase": clean,
            "normalized_phrase": normalized,
            "pronunciation": pronunciations.clean_pronunciation(pronunciation),
            "alphabet": pronunciations.normalize_alphabet(alphabet),
            "language": pronunciations.normalize_language(language),
            "case_sensitive": case_sensitive,
        }
    except ValueError as exc:
        raise _validation_error(exc) from None


def _audit_details(entry: PronunciationEntry, dictionary_revision: int) -> dict:
    return {
        "entry_id": str(entry.id),
        "phrase_sha256": hashlib.sha256(entry.phrase.encode()).hexdigest(),
        "alphabet": entry.alphabet,
        "language": entry.language,
        "case_sensitive": entry.case_sensitive,
        "active": entry.active,
        "entry_revision": entry.revision,
        "dictionary_revision": dictionary_revision,
    }


@router.get(
    "/projects/{project_id}/pronunciations",
    response_model=schemas.PronunciationDictionaryOut,
)
async def get_dictionary(
    project_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    await _require_project(session, project_id)
    return await _dictionary_out(session, project_id)


@router.post(
    "/projects/{project_id}/pronunciations/entries",
    response_model=schemas.PronunciationDictionaryOut,
    status_code=201,
)
async def create_entry(
    project_id: uuid.UUID,
    body: schemas.PronunciationEntryCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    await _require_project(session, project_id)
    count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(PronunciationEntry)
        .where(PronunciationEntry.project_id == project_id)
    )
    if int(count or 0) >= pronunciations.MAX_ENTRIES:
        raise HTTPException(
            409,
            f"a project pronunciation dictionary is limited to "
            f"{pronunciations.MAX_ENTRIES:,} entries",
        )
    state = await _state_for_update(session, project_id, actor.email)
    values = _entry_values(**body.model_dump(exclude={"active"}))
    entry = PronunciationEntry(
        project_id=project_id,
        **values,
        active=body.active,
        revision=1,
        created_by=actor.email,
        updated_by=actor.email,
    )
    state.revision += 1
    state.updated_by = actor.email
    session.add(entry)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            409,
            "an entry for this phrase, language, alphabet, and case mode already exists",
        ) from None
    session.add(
        AuditEvent(
            actor=actor.email,
            action="pronunciation_entry_created",
            entity_type="pronunciation_entry",
            entity_id=str(entry.id),
            details=_audit_details(entry, state.revision),
        )
    )
    await session.commit()
    return await _dictionary_out(session, project_id)


@router.patch(
    "/projects/{project_id}/pronunciations/entries/{entry_id}",
    response_model=schemas.PronunciationDictionaryOut,
)
async def patch_entry(
    project_id: uuid.UUID,
    entry_id: uuid.UUID,
    body: schemas.PronunciationEntryPatch,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    await _require_project(session, project_id)
    entry = await session.get(PronunciationEntry, entry_id)
    if entry is None or entry.project_id != project_id:
        raise HTTPException(404, "pronunciation entry not found")
    if not body.model_fields_set:
        return await _dictionary_out(session, project_id)
    state = await _state_for_update(session, project_id, actor.email)
    phrase = body.phrase if body.phrase is not None else entry.phrase
    pronunciation = body.pronunciation if body.pronunciation is not None else entry.pronunciation
    alphabet = body.alphabet if body.alphabet is not None else entry.alphabet
    language = body.language if body.language is not None else entry.language
    case_sensitive = (
        body.case_sensitive if body.case_sensitive is not None else entry.case_sensitive
    )
    for key, value in _entry_values(
        phrase=phrase,
        pronunciation=pronunciation,
        alphabet=alphabet,
        language=language,
        case_sensitive=case_sensitive,
    ).items():
        setattr(entry, key, value)
    if body.active is not None:
        entry.active = body.active
    entry.revision += 1
    entry.updated_by = actor.email
    state.revision += 1
    state.updated_by = actor.email
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            409,
            "an entry for this phrase, language, alphabet, and case mode already exists",
        ) from None
    session.add(
        AuditEvent(
            actor=actor.email,
            action="pronunciation_entry_updated",
            entity_type="pronunciation_entry",
            entity_id=str(entry.id),
            details=_audit_details(entry, state.revision),
        )
    )
    await session.commit()
    return await _dictionary_out(session, project_id)


@router.delete(
    "/projects/{project_id}/pronunciations/entries/{entry_id}",
    status_code=204,
)
async def delete_entry(
    project_id: uuid.UUID,
    entry_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    await _require_project(session, project_id)
    entry = await session.get(PronunciationEntry, entry_id)
    if entry is None or entry.project_id != project_id:
        raise HTTPException(404, "pronunciation entry not found")
    state = await _state_for_update(session, project_id, actor.email)
    state.revision += 1
    state.updated_by = actor.email
    details = _audit_details(entry, state.revision)
    await session.delete(entry)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="pronunciation_entry_deleted",
            entity_type="pronunciation_entry",
            entity_id=str(entry.id),
            details=details,
        )
    )
    await session.commit()
    return Response(status_code=204)


@router.post(
    "/projects/{project_id}/pronunciations/preview",
    response_model=schemas.PronunciationPreviewOut,
)
async def preview_dictionary(
    project_id: uuid.UUID,
    body: schemas.PronunciationPreviewIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    await _require_project(session, project_id)
    snapshot = await _active_snapshot(session, project_id)
    try:
        resolved, provenance = pronunciations.resolve(
            body.text,
            language=body.language,
            snapshot=snapshot,
        )
    except ValueError as exc:
        raise _validation_error(exc) from None
    matches = [
        schemas.PronunciationMatchOut(
            entry_id=item["id"],
            phrase=item["phrase"],
            pronunciation=item["pronunciation"],
            alphabet=item["alphabet"],
            language=item["language"],
            occurrences=item["occurrences"],
            applied_to_text=item["alphabet"] == "alias",
        )
        for item in provenance["matched_entries"]
    ]
    session.add(
        AuditEvent(
            actor=actor.email,
            action="pronunciation_dictionary_previewed",
            entity_type="project",
            entity_id=str(project_id),
            details={
                "dictionary_revision": provenance["dictionary_revision"],
                "dictionary_fingerprint": provenance["dictionary_fingerprint"],
                "language": provenance["language"],
                "matched_entry_ids": provenance["matched_entry_ids"],
                "match_count": provenance["match_count"],
                "source_text_sha256": provenance["source_text_sha256"],
            },
        )
    )
    await session.commit()
    return schemas.PronunciationPreviewOut(
        project_id=project_id,
        dictionary_revision=provenance["dictionary_revision"],
        dictionary_fingerprint=provenance["dictionary_fingerprint"],
        language=provenance["language"],
        resolved_text=resolved,
        matches=matches,
    )
