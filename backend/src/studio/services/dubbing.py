"""Source-aligned dubbing planning."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import (
    Asset,
    AssetKind,
    GlobalSpeaker,
    Identity,
    MediaFile,
    Speaker,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.services import assets as assets_svc
from studio.services import pronunciations, speech_controls, transcript_translation
from studio.services import segments as segments_svc
from studio.services.transcript_translation import SCHEMA as TRANSLATION_SCHEMA
from studio.storage import Storage

SCHEMA = "identity-media-studio.dubbing-plan.v1"
MAX_SEGMENTS = 2_000
MAX_ASSIGNMENTS = 100
MAX_TRANSLATION_BYTES = 25 * 1024 * 1024
MAX_SEGMENT_CHARACTERS = 4_096
MAX_TOTAL_CHARACTERS = 1_000_000


class DubbingPlanError(ValueError):
    def __init__(self, blockers: list[str]):
        self.blockers = blockers
        super().__init__("; ".join(blockers))


@dataclass(frozen=True)
class DubbingPlan:
    plan: dict
    translated_segments: list[dict]
    profiles: dict[str, VoiceProfile]
    speakers: dict[str, Speaker]


def load_translation(storage: Storage, asset: Asset) -> dict:
    if asset.kind != AssetKind.TRANSLATED_TRANSCRIPT:
        raise DubbingPlanError(["the selected asset is not an aligned translation"])
    if asset.size_bytes > MAX_TRANSLATION_BYTES:
        raise DubbingPlanError(["the translation asset exceeds the 25 MiB dubbing limit"])
    try:
        payload = json.loads(storage.path_for(asset.uri).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DubbingPlanError(["the translation asset is unreadable or invalid"]) from exc
    if not isinstance(payload, dict) or payload.get("schema") != TRANSLATION_SCHEMA:
        raise DubbingPlanError(["the translation asset schema is not supported"])
    rows = payload.get("segments")
    if not isinstance(rows, list) or not rows:
        raise DubbingPlanError(["the translation has no aligned segments"])
    if len(rows) > MAX_SEGMENTS:
        raise DubbingPlanError(
            [f"dubbing is limited to {MAX_SEGMENTS:,} aligned segments per render"]
        )
    return payload


def normalize_params(params: dict | None) -> dict:
    raw = dict(params or {})
    allowed = {
        "background_mode",
        "background_gain",
        "dialogue_gain",
        "instructions",
        "speech_controls",
        "tts_engine",
    }
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise DubbingPlanError([f"unknown dubbing parameter(s): {', '.join(unknown)}"])
    background_mode = str(raw.get("background_mode") or "instrumental")
    if background_mode not in {"instrumental", "dub_only"}:
        raise DubbingPlanError(["background_mode must be instrumental or dub_only"])

    def bounded_gain(key: str, default: float) -> float:
        value = raw.get(key, default)
        if isinstance(value, bool):
            raise DubbingPlanError([f"{key} must be a number from 0 to 2"])
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise DubbingPlanError([f"{key} must be a number from 0 to 2"]) from None
        if not 0 <= number <= 2:
            raise DubbingPlanError([f"{key} must be a number from 0 to 2"])
        return number

    instructions = str(raw.get("instructions") or "").strip()
    if len(instructions) > 1_000:
        raise DubbingPlanError(["instructions cannot exceed 1,000 characters"])
    tts_engine = str(raw.get("tts_engine") or "").strip() or None
    if tts_engine is not None and len(tts_engine) > 100:
        raise DubbingPlanError(["tts_engine cannot exceed 100 characters"])
    try:
        normalized_controls = speech_controls.normalize_request(
            raw.get("speech_controls")
        )
    except speech_controls.SpeechControlError as exc:
        raise DubbingPlanError([str(exc)]) from None
    return {
        "background_mode": background_mode,
        "background_gain": bounded_gain("background_gain", 1),
        "dialogue_gain": bounded_gain("dialogue_gain", 1),
        "instructions": instructions,
        "speech_controls": normalized_controls,
        "tts_engine": tts_engine,
    }


def _canonical_hash(payload: dict) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


async def build_plan(
    session: AsyncSession,
    storage: Storage,
    *,
    media: MediaFile,
    translation_asset: Asset,
    assignments: list[dict],
    params: dict | None,
    pronunciation_snapshot: dict,
) -> DubbingPlan:
    blockers: list[str] = []
    try:
        pronunciation_snapshot = pronunciations.validate_snapshot(
            pronunciation_snapshot,
            project_id=media.project_id,
        )
    except ValueError as exc:
        blockers.append(str(exc))
    if media.kind.value not in {"audio", "video"}:
        blockers.append("only audio and video media can be dubbed")
    if media.duration_ms is None or media.duration_ms <= 0:
        blockers.append("the media has no usable duration evidence")
    if media.current_revision_id is None:
        blockers.append("the media has no current transcript revision")
    if translation_asset.media_file_id != media.id:
        blockers.append("the translation does not belong to this media")
    if translation_asset.project_id != media.project_id:
        blockers.append("the translation is outside this project")
    payload = load_translation(storage, translation_asset)
    if str(payload.get("media_file_id")) != str(media.id):
        blockers.append("the translation payload references different media")
    if str(payload.get("source_revision_id")) != str(media.current_revision_id):
        blockers.append("the translation is stale for the current transcript revision")
    if str((translation_asset.meta or {}).get("revision_id")) != str(media.current_revision_id):
        blockers.append("the translation asset metadata is stale")

    try:
        normalized_params = normalize_params(params)
    except DubbingPlanError as exc:
        blockers.extend(exc.blockers)
        normalized_params = {}
    source_asset = await assets_svc.latest_of_kind(
        session,
        media.id,
        AssetKind.SOURCE,
    )
    if source_asset is None:
        blockers.append("the immutable source asset is unavailable")
    background_asset = None
    if normalized_params.get("background_mode") == "instrumental":
        background_asset = await assets_svc.latest_of_kind(
            session,
            media.id,
            AssetKind.INSTRUMENTAL_STEM,
        )
        if background_asset is None:
            blockers.append("instrumental background mode requires an isolated instrumental stem")
    if not 1 <= len(assignments) <= MAX_ASSIGNMENTS:
        blockers.append(f"provide between 1 and {MAX_ASSIGNMENTS} unique speaker assignments")
    assignment_by_speaker: dict[str, dict] = {}
    for raw in assignments:
        speaker_id = str(raw.get("speaker_id") or "")
        voice_profile_id = str(raw.get("voice_profile_id") or "")
        carrier_voice = str(raw.get("carrier_voice") or "marin").strip()
        try:
            uuid.UUID(speaker_id)
            uuid.UUID(voice_profile_id)
        except ValueError:
            blockers.append("every assignment needs valid speaker and voice-profile IDs")
            continue
        if speaker_id in assignment_by_speaker:
            blockers.append(f"speaker {speaker_id} is assigned more than once")
            continue
        if not carrier_voice or len(carrier_voice) > 100:
            blockers.append(f"speaker {speaker_id} has an invalid carrier voice")
            continue
        assignment_by_speaker[speaker_id] = {
            "speaker_id": speaker_id,
            "voice_profile_id": voice_profile_id,
            "carrier_voice": carrier_voice,
        }

    current_segments = await segments_svc.current_segments(session, media)
    transcript_fingerprint = transcript_translation.transcript_fingerprint(
        [
            {
                "id": str(segment.id),
                "start_ms": segment.start_ms,
                "end_ms": segment.end_ms,
                "speaker": (segment.speaker.label if segment.speaker is not None else "SPEAKER_00"),
                "speaker_id": (str(segment.speaker_id) if segment.speaker_id is not None else None),
                "text": segment.text or "",
                "channel_index": segment.channel_index,
                "channel_label": segment.channel_label,
                "words": list(segment.words or []),
            }
            for segment in current_segments
        ]
    )
    if payload.get("source_transcript_fingerprint") != transcript_fingerprint:
        blockers.append("the translation transcript fingerprint is stale")
    if (translation_asset.meta or {}).get(
        "source_transcript_fingerprint"
    ) != transcript_fingerprint:
        blockers.append("the translation asset fingerprint evidence is stale")
    current_by_id = {str(segment.id): segment for segment in current_segments}
    expected_ids = {
        str(segment.id) for segment in current_segments if str(segment.text or "").strip()
    }
    translated: list[dict] = []
    translated_ids: set[str] = set()
    translation_ids: set[str] = set()
    used_speaker_ids: set[str] = set()
    rows = payload.get("segments") if isinstance(payload.get("segments"), list) else []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            blockers.append(f"translation row {index} is not an object")
            continue
        source_id = str(row.get("source_segment_id") or "")
        if source_id in translated_ids:
            blockers.append(f"translation repeats source segment {source_id}")
            continue
        segment = current_by_id.get(source_id)
        if segment is None:
            blockers.append(f"translation references unknown source segment {source_id}")
            continue
        try:
            start_ms = int(row["start_ms"])
            end_ms = int(row["end_ms"])
        except (KeyError, TypeError, ValueError):
            blockers.append(f"translation row {source_id} has invalid timing")
            continue
        text = str(row.get("translated_text") or "").strip()
        translation_id = str(row.get("id") or "")
        alignment = row.get("source_alignment")
        if not translation_id or translation_id in translation_ids:
            blockers.append(
                f"translation row {source_id} has a missing or duplicate identity"
            )
            continue
        if (
            not isinstance(alignment, dict)
            or str(alignment.get("revision_id")) != str(media.current_revision_id)
            or str(alignment.get("segment_id")) != source_id
            or alignment.get("start_ms") != start_ms
            or alignment.get("end_ms") != end_ms
            or alignment.get("translated_word_timing_claim") is not False
        ):
            blockers.append(
                f"translation row {source_id} has invalid source-alignment evidence"
            )
            continue
        if start_ms != segment.start_ms or end_ms != segment.end_ms or end_ms <= start_ms:
            blockers.append(f"translation timing no longer matches source segment {source_id}")
            continue
        if not text:
            blockers.append(f"translation row {source_id} has no translated text")
            continue
        if len(text) > MAX_SEGMENT_CHARACTERS:
            blockers.append(
                f"translation row {source_id} exceeds the "
                f"{MAX_SEGMENT_CHARACTERS:,}-character TTS limit"
            )
            continue
        if end_ms - start_ms < 50:
            blockers.append(
                f"translation row {source_id} is shorter than the 50 ms dubbing limit"
            )
            continue
        if segment.speaker_id is None:
            blockers.append(f"source segment {source_id} has no reviewed speaker")
            continue
        speaker_id = str(segment.speaker_id)
        used_speaker_ids.add(speaker_id)
        translated_ids.add(source_id)
        translation_ids.add(translation_id)
        translated.append(
            {
                "source_segment_id": source_id,
                "speaker_id": speaker_id,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "translated_text": text,
                "translation_id": translation_id,
            }
        )
    missing_rows = expected_ids - translated_ids
    if sum(len(row["translated_text"]) for row in translated) > MAX_TOTAL_CHARACTERS:
        blockers.append(
            f"the dub exceeds the {MAX_TOTAL_CHARACTERS:,}-character render limit"
        )
    if missing_rows:
        blockers.append(f"translation omits {len(missing_rows)} current transcribed segment(s)")
    missing_assignments = used_speaker_ids - set(assignment_by_speaker)
    extra_assignments = set(assignment_by_speaker) - used_speaker_ids
    if missing_assignments:
        blockers.append(
            f"{len(missing_assignments)} translated speaker(s) have no voice assignment"
        )
    if extra_assignments:
        blockers.append(f"{len(extra_assignments)} assignment(s) do not appear in the translation")

    speaker_rows = list(
        (
            await session.execute(
                sa.select(Speaker).where(
                    Speaker.id.in_([uuid.UUID(value) for value in assignment_by_speaker])
                )
            )
        )
        .scalars()
        .all()
    )
    speakers = {str(row.id): row for row in speaker_rows}
    global_ids = {
        row.global_speaker_id for row in speaker_rows if row.global_speaker_id is not None
    }
    global_identity_rows = (
        (
            await session.execute(
                sa.select(
                    GlobalSpeaker.id,
                    GlobalSpeaker.identity_id,
                ).where(GlobalSpeaker.id.in_(global_ids))
            )
        ).all()
        if global_ids
        else []
    )
    identity_by_global = {
        str(global_id): identity_id for global_id, identity_id in global_identity_rows
    }
    identity_ids = {value for value in identity_by_global.values() if value is not None}
    identities = {
        str(row.id): row
        for row in (
            (await session.execute(sa.select(Identity).where(Identity.id.in_(identity_ids))))
            .scalars()
            .all()
            if identity_ids
            else []
        )
    }
    profile_ids = {uuid.UUID(item["voice_profile_id"]) for item in assignment_by_speaker.values()}
    profile_rows = list(
        (await session.execute(sa.select(VoiceProfile).where(VoiceProfile.id.in_(profile_ids))))
        .scalars()
        .all()
    )
    profiles = {str(row.id): row for row in profile_rows}
    resolved_assignments: list[dict] = []
    for speaker_id in sorted(assignment_by_speaker):
        raw = assignment_by_speaker[speaker_id]
        speaker = speakers.get(speaker_id)
        profile = profiles.get(raw["voice_profile_id"])
        if speaker is None or speaker.media_file_id != media.id:
            blockers.append(f"speaker {speaker_id} is not part of this media")
            continue
        identity_id = (
            identity_by_global.get(str(speaker.global_speaker_id))
            if speaker.global_speaker_id is not None
            else None
        )
        identity = identities.get(str(identity_id)) if identity_id is not None else None
        if identity is None:
            blockers.append(f"speaker {speaker.label} has no confirmed canonical identity")
            continue
        if profile is None:
            blockers.append(f"speaker {speaker.label} references a missing voice profile")
            continue
        if profile.status != VoiceProfileStatus.READY:
            blockers.append(f"voice profile {profile.name} is not ready")
            continue
        if profile.identity_id is None or profile.identity_id != identity.id:
            blockers.append(
                f"voice profile {profile.name} is not linked to identity {identity.display_name}"
            )
            continue
        if not profile.engine_id:
            blockers.append(f"voice profile {profile.name} has no conversion engine")
            continue
        resolved_assignments.append(
            {
                **raw,
                "speaker_label": speaker.label,
                "identity_id": str(identity.id),
                "identity_name": identity.display_name,
                "voice_profile_name": profile.name,
                "voice_profile_engine": profile.engine_id,
                "voice_profile_updated_at": profile.updated_at.isoformat(),
            }
        )

    if blockers:
        raise DubbingPlanError(sorted(set(blockers)))
    try:
        target_language = transcript_translation.normalize_language(
            payload.get("target_language"),
            field="translation target_language",
        )
    except ValueError as exc:
        raise DubbingPlanError([str(exc)]) from None
    source_material = {
        "schema": SCHEMA,
        "project_id": str(media.project_id),
        "media_file_id": str(media.id),
        "media_sha256": media.sha256,
        "media_duration_ms": media.duration_ms,
        "source_asset_id": str(source_asset.id),
        "source_asset_sha256": source_asset.sha256,
        "background_asset_id": (str(background_asset.id) if background_asset is not None else None),
        "background_asset_sha256": (
            background_asset.sha256 if background_asset is not None else None
        ),
        "source_revision_id": str(media.current_revision_id),
        "translation_asset_id": str(translation_asset.id),
        "translation_sha256": translation_asset.sha256,
        "translation_schema": payload["schema"],
        "source_transcript_fingerprint": transcript_fingerprint,
        "source_language": payload.get("source_language"),
        "target_language": target_language,
        "translated_segment_count": len(translated),
        "assignments": resolved_assignments,
        "params": normalized_params,
        "pronunciation_snapshot": pronunciation_snapshot,
    }
    plan = {**source_material, "input_hash": _canonical_hash(source_material)}
    return DubbingPlan(
        plan=plan,
        translated_segments=translated,
        profiles=profiles,
        speakers=speakers,
    )
