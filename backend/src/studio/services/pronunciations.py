"""Deterministic project pronunciation dictionaries and script resolution."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import PronunciationDictionary, PronunciationEntry

ALPHABETS = frozenset({"alias", "ipa", "arpabet", "x_sampa"})
MAX_ENTRIES = 2_000
_LANGUAGE_RE = re.compile(r"^(?:und|[a-z]{2,3})(?:-[a-z0-9]{2,8})*$")
_SPACE_RE = re.compile(r"\s+")


def clean_phrase(value: str, *, case_sensitive: bool) -> tuple[str, str]:
    phrase = _SPACE_RE.sub(" ", unicodedata.normalize("NFKC", value).strip())
    if not phrase:
        raise ValueError("phrase cannot be blank")
    if any(unicodedata.category(char) == "Cc" for char in phrase):
        raise ValueError("phrase cannot contain control characters")
    return phrase, phrase if case_sensitive else phrase.casefold()


def clean_pronunciation(value: str) -> str:
    pronunciation = _SPACE_RE.sub(" ", unicodedata.normalize("NFKC", value).strip())
    if not pronunciation:
        raise ValueError("pronunciation cannot be blank")
    if any(unicodedata.category(char) == "Cc" for char in pronunciation):
        raise ValueError("pronunciation cannot contain control characters")
    return pronunciation


def normalize_language(value: str) -> str:
    language = value.strip().replace("_", "-").lower() or "und"
    if not _LANGUAGE_RE.fullmatch(language):
        raise ValueError("language must be a simple BCP 47 tag such as en, en-us, or und")
    return language


def normalize_alphabet(value: str) -> str:
    alphabet = value.strip().lower()
    if alphabet not in ALPHABETS:
        raise ValueError(f"alphabet must be one of {', '.join(sorted(ALPHABETS))}")
    return alphabet


def entry_snapshot(entry: PronunciationEntry) -> dict:
    return {
        "id": str(entry.id),
        "phrase": entry.phrase,
        "pronunciation": entry.pronunciation,
        "alphabet": entry.alphabet,
        "language": entry.language,
        "case_sensitive": entry.case_sensitive,
        "revision": entry.revision,
    }


def dictionary_snapshot(
    *,
    project_id: uuid.UUID | str | None,
    revision: int,
    entries: Iterable[PronunciationEntry | dict],
) -> dict:
    serialized = [
        entry_snapshot(entry) if isinstance(entry, PronunciationEntry) else dict(entry)
        for entry in entries
    ]
    serialized.sort(key=lambda item: str(item["id"]))
    canonical = {
        "project_id": str(project_id) if project_id is not None else None,
        "revision": int(revision),
        "entries": serialized,
    }
    fingerprint = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {**canonical, "fingerprint": fingerprint}


def empty_snapshot(project_id: uuid.UUID | str | None = None) -> dict:
    return dictionary_snapshot(project_id=project_id, revision=0, entries=[])


def validate_snapshot(
    snapshot: dict,
    *,
    project_id: uuid.UUID | str | None,
) -> dict:
    if not isinstance(snapshot, dict):
        raise ValueError("pronunciation snapshot must be an object")
    entries = snapshot.get("entries")
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise ValueError(f"pronunciation snapshot must contain at most {MAX_ENTRIES:,} entries")
    normalized: list[dict] = []
    for raw in entries:
        if not isinstance(raw, dict):
            raise ValueError("pronunciation snapshot entry must be an object")
        try:
            entry_id = str(uuid.UUID(str(raw["id"])))
            case_sensitive = raw["case_sensitive"]
            revision = raw["revision"]
            if not isinstance(case_sensitive, bool):
                raise ValueError
            if isinstance(revision, bool) or int(revision) <= 0:
                raise ValueError
            phrase, _ = clean_phrase(
                str(raw["phrase"]),
                case_sensitive=case_sensitive,
            )
            normalized.append(
                {
                    "id": entry_id,
                    "phrase": phrase,
                    "pronunciation": clean_pronunciation(str(raw["pronunciation"])),
                    "alphabet": normalize_alphabet(str(raw["alphabet"])),
                    "language": normalize_language(str(raw["language"])),
                    "case_sensitive": case_sensitive,
                    "revision": int(revision),
                }
            )
        except (KeyError, TypeError, ValueError):
            raise ValueError("pronunciation snapshot entry is invalid") from None
    try:
        revision = int(snapshot["revision"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("pronunciation snapshot revision is invalid") from None
    if revision < 0:
        raise ValueError("pronunciation snapshot revision is invalid")
    rebuilt = dictionary_snapshot(
        project_id=project_id,
        revision=revision,
        entries=normalized,
    )
    if rebuilt["fingerprint"] != snapshot.get("fingerprint"):
        raise ValueError("pronunciation snapshot fingerprint does not verify")
    return rebuilt


async def load_active_snapshot(
    session: AsyncSession,
    project_id: uuid.UUID,
) -> dict:
    state = await session.get(PronunciationDictionary, project_id)
    entries = list(
        (
            await session.execute(
                sa.select(PronunciationEntry)
                .where(
                    PronunciationEntry.project_id == project_id,
                    PronunciationEntry.active.is_(True),
                )
                .order_by(PronunciationEntry.id)
            )
        )
        .scalars()
        .all()
    )
    return dictionary_snapshot(
        project_id=project_id,
        revision=state.revision if state is not None else 0,
        entries=entries,
    )


def _language_rank(entry_language: str, requested: str) -> int | None:
    if entry_language == requested:
        return 3
    requested_base = requested.split("-", 1)[0]
    if entry_language == requested_base:
        return 2
    if entry_language == "und":
        return 1
    return None


def _phrase_pattern(phrase: str) -> str:
    parts = [re.escape(part) for part in phrase.split(" ")]
    core = r"\s+".join(parts)
    prefix = r"(?<!\w)" if phrase[0].isalnum() or phrase[0] == "_" else ""
    suffix = r"(?!\w)" if phrase[-1].isalnum() or phrase[-1] == "_" else ""
    return f"{prefix}{core}{suffix}"


@dataclass(frozen=True)
class _Candidate:
    start: int
    end: int
    language_rank: int
    entry: dict


def resolve(
    text: str,
    *,
    language: str,
    snapshot: dict,
) -> tuple[str, dict]:
    """Apply aliases with leftmost-longest matching and return safe provenance."""

    requested_language = normalize_language(language)
    candidates: list[_Candidate] = []
    for raw in snapshot.get("entries") or []:
        entry = dict(raw)
        language_rank = _language_rank(str(entry["language"]), requested_language)
        if language_rank is None:
            continue
        flags = 0 if bool(entry["case_sensitive"]) else re.IGNORECASE
        for match in re.finditer(_phrase_pattern(str(entry["phrase"])), text, flags):
            candidates.append(
                _Candidate(
                    start=match.start(),
                    end=match.end(),
                    language_rank=language_rank,
                    entry=entry,
                )
            )

    alphabet_rank = {"alias": 0, "ipa": 1, "arpabet": 2, "x_sampa": 3}
    candidates.sort(
        key=lambda candidate: (
            candidate.start,
            -(candidate.end - candidate.start),
            -candidate.language_rank,
            alphabet_rank[str(candidate.entry["alphabet"])],
            str(candidate.entry["id"]),
        )
    )
    selected: list[_Candidate] = []
    cursor = 0
    for candidate in candidates:
        if candidate.start < cursor:
            continue
        selected.append(candidate)
        cursor = candidate.end

    resolved = text
    for candidate in reversed(selected):
        if candidate.entry["alphabet"] == "alias":
            resolved = (
                resolved[: candidate.start]
                + str(candidate.entry["pronunciation"])
                + resolved[candidate.end :]
            )

    counts: dict[str, int] = {}
    matched: dict[str, dict] = {}
    for candidate in selected:
        entry_id = str(candidate.entry["id"])
        counts[entry_id] = counts.get(entry_id, 0) + 1
        matched[entry_id] = candidate.entry
    matched_entries = [
        {**matched[entry_id], "occurrences": counts[entry_id]} for entry_id in sorted(matched)
    ]
    alias_ids = [item["id"] for item in matched_entries if item["alphabet"] == "alias"]
    phoneme_ids = [item["id"] for item in matched_entries if item["alphabet"] != "alias"]
    provenance = {
        "project_id": snapshot.get("project_id"),
        "dictionary_revision": int(snapshot.get("revision") or 0),
        "dictionary_fingerprint": str(snapshot["fingerprint"]),
        "language": requested_language,
        "matched_entries": matched_entries,
        "matched_entry_ids": [item["id"] for item in matched_entries],
        "applied_alias_entry_ids": alias_ids,
        "phoneme_entry_ids": phoneme_ids,
        "match_count": len(selected),
        "source_text_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "resolved_text_sha256": hashlib.sha256(resolved.encode()).hexdigest(),
    }
    return resolved, provenance


def provider_resolution(provenance: dict, supported_alphabets: Iterable[str]) -> dict:
    supported = sorted(set(supported_alphabets) & (ALPHABETS - {"alias"}))
    matched = list(provenance.get("matched_entries") or [])
    applied = [str(item["id"]) for item in matched if item.get("alphabet") in supported]
    unapplied = [
        str(item["id"])
        for item in matched
        if item.get("alphabet") != "alias" and item.get("alphabet") not in supported
    ]
    return {
        **provenance,
        "provider_supported_phoneme_alphabets": supported,
        "applied_phoneme_entry_ids": applied,
        "unapplied_phoneme_entry_ids": unapplied,
    }


def provider_hints(provenance: dict, supported_alphabets: Iterable[str]) -> list[dict]:
    supported = set(supported_alphabets)
    return [
        {
            "entry_id": str(item["id"]),
            "phrase": str(item["phrase"]),
            "pronunciation": str(item["pronunciation"]),
            "alphabet": str(item["alphabet"]),
            "language": str(item["language"]),
        }
        for item in provenance.get("matched_entries") or []
        if item.get("alphabet") in supported and item.get("alphabet") != "alias"
    ]
