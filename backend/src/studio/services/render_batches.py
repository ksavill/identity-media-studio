"""Exact-input planning for multi-media voice conversion batches."""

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
    JobStatus,
    MediaFile,
    Project,
    RenderStatus,
    Segment,
    SegmentRevision,
    Speaker,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.base import EngineTask
from studio.engines.registry import EngineRegistry
from studio.services import assets as assets_svc
from studio.services import voice_model_evaluations

SCHEMA = "identity-media-studio.render-batch.v1"
MAX_ITEMS = 100


class RenderBatchError(ValueError):
    def __init__(self, blockers: list[str]):
        self.blockers = sorted(set(blockers))
        super().__init__("; ".join(self.blockers))


@dataclass(frozen=True)
class RenderBatchPlan:
    plan: dict
    profiles: dict[str, VoiceProfile]


def canonical_hash(payload: dict) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


def normalize_params(raw: dict | None) -> dict:
    values = dict(raw or {})
    allowed = {
        "pitch_shift_semitones",
        "index_rate",
        "volume_envelope",
        "protect",
        "merge_gap_ms",
        "pad_ms",
        "min_span_ms",
        "crossfade_ms",
        "overlap_policy",
        "engine",
        "f0_method",
    }
    unknown = sorted(set(values) - allowed)
    if unknown:
        raise RenderBatchError(
            [f"unknown voice-conversion parameter(s): {', '.join(unknown)}"]
        )

    def integer(key: str, default: int, minimum: int, maximum: int) -> int:
        value = values.get(key, default)
        if isinstance(value, bool):
            raise RenderBatchError([f"{key} must be from {minimum} to {maximum}"])
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise RenderBatchError([f"{key} must be from {minimum} to {maximum}"]) from None
        if number != value or not minimum <= number <= maximum:
            raise RenderBatchError([f"{key} must be from {minimum} to {maximum}"])
        return number

    def ratio(key: str, default: float) -> float:
        value = values.get(key, default)
        if isinstance(value, bool):
            raise RenderBatchError([f"{key} must be a number from 0 to 1"])
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise RenderBatchError([f"{key} must be a number from 0 to 1"]) from None
        if not 0 <= number <= 1:
            raise RenderBatchError([f"{key} must be a number from 0 to 1"])
        return number

    overlap_policy = str(values.get("overlap_policy") or "skip")
    if overlap_policy not in {"skip", "convert_anyway"}:
        raise RenderBatchError(["overlap_policy must be skip or convert_anyway"])
    engine = str(values.get("engine") or "").strip() or None
    if engine is not None and len(engine) > 100:
        raise RenderBatchError(["engine cannot exceed 100 characters"])
    f0_method = str(values.get("f0_method") or "rmvpe")
    if f0_method != "rmvpe":
        raise RenderBatchError(["f0_method must be rmvpe"])
    return {
        "pitch_shift_semitones": integer(
            "pitch_shift_semitones", 0, -24, 24
        ),
        "index_rate": ratio("index_rate", 0.5),
        "volume_envelope": ratio("volume_envelope", 1.0),
        "protect": ratio("protect", 0.5),
        "merge_gap_ms": integer("merge_gap_ms", 250, 0, 2_000),
        "pad_ms": integer("pad_ms", 200, 0, 1_000),
        "min_span_ms": integer("min_span_ms", 300, 50, 5_000),
        "crossfade_ms": integer("crossfade_ms", 40, 0, 250),
        "overlap_policy": overlap_policy,
        "engine": engine,
        "f0_method": f0_method,
    }


async def _source_assets(
    session: AsyncSession,
    media_id: uuid.UUID,
    *,
    channel_aware: bool,
) -> tuple[Asset | None, Asset | None]:
    if channel_aware:
        return (
            await assets_svc.latest_of_kind(session, media_id, AssetKind.MASTER_WAV),
            None,
        )
    vocal = await assets_svc.latest_of_kind(session, media_id, AssetKind.VOCAL_STEM)
    instrumental = await assets_svc.latest_of_kind(
        session, media_id, AssetKind.INSTRUMENTAL_STEM
    )
    if vocal is None:
        vocal = await assets_svc.latest_of_kind(session, media_id, AssetKind.MASTER_WAV)
        instrumental = None
    return vocal, instrumental


async def _item_snapshot(
    session: AsyncSession,
    registry: EngineRegistry,
    *,
    project_id: uuid.UUID,
    media: MediaFile,
    revision: SegmentRevision,
    speaker: Speaker,
    profile: VoiceProfile,
    params: dict,
) -> tuple[dict, str]:
    requested_engine = params.get("engine") or profile.engine_id
    try:
        engine = registry.get(str(requested_engine or ""))
    except KeyError:
        raise RenderBatchError(
            [f"voice profile {profile.name} uses unavailable engine {requested_engine!r}"]
        ) from None
    if engine.task != EngineTask.VC:
        raise RenderBatchError(
            [f"voice profile {profile.name} does not use a voice-conversion engine"]
        )

    segments = list(
        (
            await session.execute(
                sa.select(Segment).where(
                    Segment.revision_id == revision.id,
                    Segment.speaker_id == speaker.id,
                )
            )
        ).scalars()
    )
    if not segments:
        raise RenderBatchError(
            [f"{media.display_name}: speaker {speaker.label} has no current segments"]
        )
    channels = {segment.channel_index for segment in segments}
    if len(channels) > 1:
        raise RenderBatchError(
            [
                f"{media.display_name}: speaker {speaker.label} spans multiple "
                "channels or mixes channel-aware and mixdown evidence"
            ]
        )
    channel_index = next(iter(channels), None)
    eligible_count = sum(
        1 for segment in segments if segment.overlap_status == "none"
    )
    if params["overlap_policy"] == "skip" and eligible_count == 0:
        raise RenderBatchError(
            [
                f"{media.display_name}: speaker {speaker.label} has no "
                "non-overlapping segments"
            ]
        )
    vocal, instrumental = await _source_assets(
        session,
        media.id,
        channel_aware=channel_index is not None,
    )
    if vocal is None:
        raise RenderBatchError([f"{media.display_name}: source audio is unavailable"])

    global_speaker = (
        await session.get(GlobalSpeaker, speaker.global_speaker_id)
        if speaker.global_speaker_id is not None
        else None
    )
    model = await voice_model_evaluations.model_snapshot(
        session,
        profile,
        engine_version=engine.version,
    )
    material = {
        "schema": SCHEMA,
        "project_id": str(project_id),
        "media_file_id": str(media.id),
        "media_sha256": media.sha256,
        "revision_id": str(revision.id),
        "revision_rev": revision.rev,
        "target_speaker_id": str(speaker.id),
        "target_global_speaker_id": (
            str(speaker.global_speaker_id) if speaker.global_speaker_id else None
        ),
        "source_identity_id": (
            str(global_speaker.identity_id)
            if global_speaker is not None and global_speaker.identity_id is not None
            else None
        ),
        "voice_profile_id": str(profile.id),
        "voice_model_fingerprint": model["model_fingerprint"],
        "engine_id": engine.id,
        "engine_version": engine.version,
        "source_asset_id": str(vocal.id),
        "source_asset_sha256": vocal.sha256,
        "instrumental_asset_id": (
            str(instrumental.id) if instrumental is not None else None
        ),
        "instrumental_asset_sha256": (
            instrumental.sha256 if instrumental is not None else None
        ),
        "channel_index": channel_index,
        "segment_count": len(segments),
        "eligible_segment_count": eligible_count,
        "params": params,
    }
    snapshot = {
        **material,
        "media_name": media.display_name,
        "speaker_label": speaker.label,
        "voice_profile_name": profile.name,
        "voice_model": model,
    }
    return snapshot, canonical_hash(material)


async def build_plan(
    session: AsyncSession,
    registry: EngineRegistry,
    *,
    project_id: uuid.UUID,
    name: str,
    items: list[dict],
    params: dict | None,
) -> RenderBatchPlan:
    project = await session.get(Project, project_id)
    if project is None:
        raise RenderBatchError(["project not found"])
    if not 1 <= len(items) <= MAX_ITEMS:
        raise RenderBatchError([f"provide between 1 and {MAX_ITEMS} batch items"])
    normalized_params = normalize_params(params)
    seen: set[tuple[str, str]] = set()
    snapshots: list[dict] = []
    profiles: dict[str, VoiceProfile] = {}
    blockers: list[str] = []
    for position, item in enumerate(items):
        try:
            media_id = uuid.UUID(str(item.get("media_file_id")))
            speaker_id = uuid.UUID(str(item.get("target_speaker_id")))
            profile_id = uuid.UUID(str(item.get("voice_profile_id")))
        except (TypeError, ValueError):
            blockers.append(f"batch item {position + 1} has invalid IDs")
            continue
        key = (str(media_id), str(speaker_id))
        if key in seen:
            blockers.append(
                f"batch item {position + 1} duplicates a media/speaker target"
            )
            continue
        seen.add(key)
        media = await session.get(MediaFile, media_id)
        speaker = await session.get(Speaker, speaker_id)
        profile = await session.get(VoiceProfile, profile_id)
        if media is None or media.project_id != project_id:
            blockers.append(f"batch item {position + 1} references media outside the project")
            continue
        if (
            speaker is None
            or speaker.project_id != project_id
            or speaker.media_file_id != media.id
        ):
            blockers.append(
                f"{media.display_name}: target speaker is not part of this media"
            )
            continue
        if profile is None:
            blockers.append(f"{media.display_name}: voice profile not found")
            continue
        if profile.status != VoiceProfileStatus.READY or not profile.engine_id:
            blockers.append(
                f"{media.display_name}: voice profile {profile.name} is not ready"
            )
            continue
        revision = (
            await session.get(SegmentRevision, media.current_revision_id)
            if media.current_revision_id is not None
            else None
        )
        if revision is None or not revision.has_diarization:
            blockers.append(
                f"{media.display_name}: run and review diarization before conversion"
            )
            continue
        try:
            snapshot, item_hash = await _item_snapshot(
                session,
                registry,
                project_id=project_id,
                media=media,
                revision=revision,
                speaker=speaker,
                profile=profile,
                params=normalized_params,
            )
        except RenderBatchError as exc:
            blockers.extend(exc.blockers)
            continue
        snapshots.append(
            {
                "position": position,
                "input_hash": item_hash,
                "snapshot": snapshot,
            }
        )
        profiles[str(profile.id)] = profile
    if blockers:
        raise RenderBatchError(blockers)
    material = {
        "schema": SCHEMA,
        "project_id": str(project_id),
        "params": normalized_params,
        "items": [
            {
                "position": item["position"],
                "input_hash": item["input_hash"],
            }
            for item in snapshots
        ],
    }
    return RenderBatchPlan(
        plan={
            **material,
            "name": name.strip(),
            "input_hash": canonical_hash(material),
            "items": snapshots,
        },
        profiles=profiles,
    )


async def validate_frozen_item(
    session: AsyncSession,
    registry: EngineRegistry,
    frozen: dict,
    *,
    params: dict,
    expected_input_hash: str,
) -> None:
    try:
        media = await session.get(MediaFile, uuid.UUID(str(frozen["media_file_id"])))
        revision = await session.get(
            SegmentRevision, uuid.UUID(str(frozen["revision_id"]))
        )
        speaker = await session.get(Speaker, uuid.UUID(str(frozen["target_speaker_id"])))
        profile = await session.get(
            VoiceProfile, uuid.UUID(str(frozen["voice_profile_id"]))
        )
    except (KeyError, ValueError):
        raise RenderBatchError(["batch item snapshot is invalid"]) from None
    if (
        media is None
        or revision is None
        or speaker is None
        or profile is None
        or media.current_revision_id != revision.id
    ):
        raise RenderBatchError(["batch item inputs changed after dispatch"])
    current, current_hash = await _item_snapshot(
        session,
        registry,
        project_id=media.project_id,
        media=media,
        revision=revision,
        speaker=speaker,
        profile=profile,
        params=normalize_params(params),
    )
    del current
    expected_hash = canonical_hash(
        {
            key: value
            for key, value in frozen.items()
            if key not in {"media_name", "speaker_label", "voice_profile_name", "voice_model"}
        }
    )
    if expected_hash != expected_input_hash or current_hash != expected_input_hash:
        raise RenderBatchError(
            ["batch item source, revision, speaker, model, engine, or parameters changed"]
        )


def aggregate(items: list[dict]) -> dict:
    counts = {
        "pending": 0,
        "running": 0,
        "succeeded": 0,
        "failed": 0,
        "canceled": 0,
    }
    progress_total = 0.0
    for item in items:
        status = str(item.get("status") or "pending")
        if status not in counts:
            status = "pending"
        counts[status] += 1
        progress_total += float(item.get("progress") or 0)
    total = len(items)
    if total and counts["succeeded"] == total:
        status = "succeeded"
    elif total and counts["canceled"] == total:
        status = "canceled"
    elif counts["running"]:
        status = "running"
    elif counts["pending"]:
        status = "pending"
    elif counts["failed"] or counts["canceled"]:
        status = "partial" if counts["succeeded"] else "failed"
    else:
        status = "pending"
    return {
        "status": status,
        "progress": round(progress_total / total, 4) if total else 0.0,
        "total": total,
        **counts,
    }


def effective_item_status(
    render_status: RenderStatus | None,
    job_status: JobStatus | None,
) -> str:
    if job_status == JobStatus.CANCELED:
        return "canceled"
    if job_status == JobStatus.RUNNING:
        return "running"
    if job_status == JobStatus.FAILED:
        return "failed"
    if render_status is not None:
        return render_status.value
    return "pending"
