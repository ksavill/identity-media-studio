"""Deterministic voice-training quality evidence and human curation plans."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, overload

import numpy as np
import soundfile as sf
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    MediaFile,
    Segment,
    SegmentSource,
    Speaker,
    VoiceProfile,
    VoiceTrainingSample,
)
from studio.media import dsp
from studio.services import overlap_diarization
from studio.storage import Storage

SCORER_VERSION = "studio-voice-quality-v1"
MIN_SAMPLE_SECONDS = 1.5
MAX_SAMPLE_SECONDS = 30.0
MIN_TRAINING_SECONDS = 20.0
MAX_TRAINING_SECONDS = 30 * 60.0
MIN_REFERENCE_SECONDS = 3.0
MAX_REFERENCE_SECONDS = 30.0
RECOMMENDED_SCORE = 0.68
MAX_CANDIDATES = 2_000


class VoiceTrainingError(ValueError):
    pass


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return min(high, max(low, float(value)))


def _dbfs(value: float) -> float:
    return 20.0 * math.log10(max(value, 1e-8))


def _frame_rms(data: np.ndarray, sample_rate: int) -> np.ndarray:
    mono = data.mean(axis=1) if data.ndim == 2 else data
    frame = max(1, int(sample_rate * 0.02))
    count = max(1, math.ceil(mono.shape[0] / frame))
    padded = np.pad(mono, (0, count * frame - mono.shape[0]))
    return np.sqrt(np.mean(np.square(padded.reshape(count, frame)), axis=1))


def score_audio_sample(
    data: np.ndarray,
    sample_rate: int,
    *,
    diarization_confidence: float | None,
    transcription_confidence: float | None,
    overlap: bool,
    human_segment: bool,
) -> dict[str, Any]:
    """Score capture fitness, preserving explainable component metrics.

    This is advisory signal-quality evidence. It is not identity, liveness,
    demographic or identity evidence.
    """
    if sample_rate <= 0 or data.size == 0:
        return {
            "score": 0.0,
            "grade": "poor",
            "eligible": False,
            "recommended": False,
            "metrics": {
                "scorer_version": SCORER_VERSION,
                "duration_seconds": 0.0,
            },
            "warnings": ["unreadable_audio"],
        }
    mono = data.mean(axis=1, keepdims=True).astype(np.float32, copy=False)
    duration = mono.shape[0] / sample_rate
    rms = float(np.sqrt(np.mean(np.square(mono))))
    peak = float(np.max(np.abs(mono)))
    clipping = float(np.mean(np.abs(mono) >= 0.995))
    frame_rms = _frame_rms(mono, sample_rate)
    frame_db = np.asarray([_dbfs(value) for value in frame_rms], dtype=np.float32)
    silence = float(np.mean(frame_db <= -45.0))
    speech_level = float(np.percentile(frame_db, 80))
    noise_floor = float(np.percentile(frame_db, 20))
    snr_proxy = max(0.0, speech_level - noise_floor)

    duration_score = _clamp(duration / 3.0) * _clamp((35.0 - duration) / 5.0)
    level_score = _clamp(1.0 - abs(_dbfs(rms) + 20.0) / 25.0)
    clipping_score = _clamp(1.0 - clipping / 0.02)
    speech_score = _clamp((1.0 - silence - 0.25) / 0.55)
    snr_score = _clamp((snr_proxy - 6.0) / 24.0)
    acoustic_score = 0.45 * clipping_score + 0.30 * speech_score + 0.25 * snr_score
    diarization_score = _clamp(
        0.65 if diarization_confidence is None else diarization_confidence
    )
    transcription_score = _clamp(
        0.65 if transcription_confidence is None else transcription_confidence
    )
    source_score = 1.0 if human_segment else 0.75
    score = round(
        _clamp(
            0.15 * duration_score
            + 0.15 * level_score
            + 0.25 * acoustic_score
            + 0.25 * diarization_score
            + 0.10 * transcription_score
            + 0.10 * source_score
        ),
        4,
    )

    warnings: list[str] = []
    if overlap:
        warnings.append("overlapping_speech")
    if duration < MIN_SAMPLE_SECONDS:
        warnings.append("too_short")
    if clipping > 0.01:
        warnings.append("clipping")
    if silence > 0.45:
        warnings.append("excess_silence")
    if snr_proxy < 10.0:
        warnings.append("low_snr")
    if _dbfs(rms) < -38.0:
        warnings.append("very_quiet")
    if diarization_confidence is not None and diarization_confidence < 0.55:
        warnings.append("low_speaker_confidence")
    eligible = not overlap and duration >= MIN_SAMPLE_SECONDS and clipping <= 0.05 and silence <= 0.7
    grade = "excellent" if score >= 0.85 else "good" if score >= 0.70 else "fair" if score >= 0.50 else "poor"
    return {
        "score": score,
        "grade": grade,
        "eligible": eligible,
        "recommended": eligible and score >= RECOMMENDED_SCORE,
        "metrics": {
            "scorer_version": SCORER_VERSION,
            "duration_seconds": round(duration, 3),
            "rms_dbfs": round(_dbfs(rms), 2),
            "peak_dbfs": round(_dbfs(peak), 2),
            "clipping_fraction": round(clipping, 6),
            "silence_fraction": round(silence, 4),
            "snr_proxy_db": round(snr_proxy, 2),
            "diarization_confidence": diarization_confidence,
            "transcription_confidence": transcription_confidence,
            "human_segment": human_segment,
            "components": {
                "duration": round(duration_score, 4),
                "level": round(level_score, 4),
                "acoustic": round(acoustic_score, 4),
                "diarization": round(diarization_score, 4),
                "transcription": round(transcription_score, 4),
                "source": round(source_score, 4),
            },
        },
        "warnings": warnings,
    }


def _read_slice(
    path: Path,
    start_ms: int,
    end_ms: int,
    channel_index: int | None,
) -> tuple[np.ndarray, int]:
    with sf.SoundFile(str(path), mode="r") as source:
        if channel_index is not None and not 0 <= channel_index < source.channels:
            raise VoiceTrainingError("source channel is unavailable")
        sample_rate = int(source.samplerate)
        start = max(0, int(start_ms / 1000 * sample_rate))
        end = min(len(source), int(end_ms / 1000 * sample_rate))
        if end <= start:
            raise VoiceTrainingError("source range is empty")
        source.seek(start)
        data = source.read(end - start, dtype="float32", always_2d=True)
    if channel_index is not None:
        data = data[:, channel_index : channel_index + 1]
    else:
        data = data.mean(axis=1, keepdims=True)
    return data, sample_rate


def _canonical_hash(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


async def refresh_candidates(
    session: AsyncSession,
    storage: Storage,
    profile_id: uuid.UUID,
    *,
    actor: str,
    progress=None,
) -> dict:
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise VoiceTrainingError("voice profile not found")
    if profile.global_speaker_id is None:
        raise VoiceTrainingError("voice profile has no linked speaker")

    rows = (
        await session.execute(
            sa.select(Segment, MediaFile, Speaker.label)
            .join(Speaker, Speaker.id == Segment.speaker_id)
            .join(MediaFile, MediaFile.current_revision_id == Segment.revision_id)
            .where(Speaker.global_speaker_id == profile.global_speaker_id)
            .order_by(
                sa.desc(Segment.end_ms - Segment.start_ms),
                Segment.id,
            )
            .limit(MAX_CANDIDATES)
        )
    ).all()
    revision_ids = {segment.revision_id for segment, _media, _label in rows}
    revision_segments = (
        list(
            (
                await session.execute(
                    sa.select(Segment).where(Segment.revision_id.in_(revision_ids))
                )
            ).scalars()
        )
        if revision_ids
        else []
    )
    unsafe_ids = {
        revision_segments[index].id
        for index in overlap_diarization.unsafe_speaker_audio_indexes(revision_segments)
    }
    media_ids = {media.id for _segment, media, _label in rows}
    asset_rows = (
        (
            await session.execute(
                sa.select(Asset)
                .where(
                    Asset.media_file_id.in_(media_ids),
                    Asset.kind == AssetKind.MASTER_WAV,
                )
                .order_by(Asset.created_at.desc(), Asset.id.desc())
            )
        )
        .scalars()
        .all()
        if media_ids
        else []
    )
    master_by_media: dict[uuid.UUID, Asset] = {}
    for asset in asset_rows:
        if asset.media_file_id is not None:
            master_by_media.setdefault(asset.media_file_id, asset)

    await session.execute(
        sa.update(VoiceTrainingSample)
        .where(VoiceTrainingSample.voice_profile_id == profile.id)
        .values(active=False)
    )
    existing = {
        sample.segment_id: sample
        for sample in (
            (
                await session.execute(
                    sa.select(VoiceTrainingSample).where(
                        VoiceTrainingSample.voice_profile_id == profile.id
                    )
                )
            )
            .scalars()
            .all()
        )
        if sample.segment_id is not None
    }
    scored = 0
    for index, (segment, media, speaker_label) in enumerate(rows):
        if progress and (index == 0 or index % 10 == 0):
            await progress(
                min(0.05 + (index / max(len(rows), 1)) * 0.87, 0.92),
                f"scoring voice sample {index + 1} of {len(rows)}",
            )
        end_ms = min(segment.end_ms, segment.start_ms + int(MAX_SAMPLE_SECONDS * 1000))
        asset = master_by_media.get(media.id)
        if asset is None:
            result = {
                "score": 0.0,
                "grade": "poor",
                "eligible": False,
                "recommended": False,
                "metrics": {
                    "scorer_version": SCORER_VERSION,
                    "duration_seconds": round((end_ms - segment.start_ms) / 1000, 3),
                },
                "warnings": ["source_audio_missing"],
            }
        else:
            try:
                data, sample_rate = await asyncio.to_thread(
                    _read_slice,
                    storage.path_for(asset.uri),
                    segment.start_ms,
                    end_ms,
                    segment.channel_index,
                )
                result = score_audio_sample(
                    data,
                    sample_rate,
                    diarization_confidence=segment.confidence,
                    transcription_confidence=segment.transcription_confidence,
                    overlap=segment.id in unsafe_ids,
                    human_segment=segment.source == SegmentSource.HUMAN,
                )
            except (OSError, RuntimeError, VoiceTrainingError, sf.LibsndfileError) as exc:
                result = {
                    "score": 0.0,
                    "grade": "poor",
                    "eligible": False,
                    "recommended": False,
                    "metrics": {
                        "scorer_version": SCORER_VERSION,
                        "duration_seconds": round((end_ms - segment.start_ms) / 1000, 3),
                    },
                    "warnings": ["unreadable_audio", type(exc).__name__],
                }
        snapshot = {
            "segment_id": str(segment.id),
            "source_revision_id": str(segment.revision_id),
            "media_file_id": str(media.id),
            "media_name": media.display_name,
            "speaker_label": speaker_label,
            "source_asset_id": str(asset.id) if asset else None,
            "source_asset_sha256": asset.sha256 if asset else None,
            "start_ms": segment.start_ms,
            "end_ms": end_ms,
            "channel_index": segment.channel_index,
            "segment_source": segment.source.value,
            "diarization_confidence": segment.confidence,
            "transcription_confidence": segment.transcription_confidence,
            "overlap_status": segment.overlap_status,
            "scorer_version": SCORER_VERSION,
        }
        input_hash = _canonical_hash(snapshot)
        sample = existing.get(segment.id)
        if sample is None:
            sample = VoiceTrainingSample(
                voice_profile_id=profile.id,
                global_speaker_id=profile.global_speaker_id,
                segment_id=segment.id,
                source_revision_id=segment.revision_id,
                media_file_id=media.id,
                source_asset_id=asset.id if asset else None,
                start_ms=segment.start_ms,
                end_ms=end_ms,
                channel_index=segment.channel_index,
                quality_score=result["score"],
                quality_grade=result["grade"],
                metrics=result["metrics"],
                warnings=result["warnings"],
                eligible=result["eligible"],
                recommended=result["recommended"],
                selection="auto",
                active=True,
                input_hash=input_hash,
                snapshot=snapshot,
            )
            session.add(sample)
        else:
            sample.global_speaker_id = profile.global_speaker_id
            sample.source_revision_id = segment.revision_id
            sample.media_file_id = media.id
            sample.source_asset_id = asset.id if asset else None
            sample.start_ms = segment.start_ms
            sample.end_ms = end_ms
            sample.channel_index = segment.channel_index
            sample.quality_score = result["score"]
            sample.quality_grade = result["grade"]
            sample.metrics = result["metrics"]
            sample.warnings = result["warnings"]
            sample.eligible = result["eligible"]
            sample.recommended = result["recommended"]
            sample.active = True
            sample.input_hash = input_hash
            sample.snapshot = snapshot
        scored += 1
    await session.flush()
    summary = await training_data_summary(session, profile.id)
    profile.artifacts = {
        **(profile.artifacts or {}),
        "training_data": {
            **summary,
            "scorer_version": SCORER_VERSION,
            "scanned_at": datetime.now(UTC).isoformat(),
        },
    }
    session.add(
        AuditEvent(
            actor=actor,
            action="voice_training_data_scored",
            entity_type="voice_profile",
            entity_id=str(profile.id),
            details={
                "global_speaker_id": str(profile.global_speaker_id),
                "scorer_version": SCORER_VERSION,
                "scored": scored,
                "summary": summary,
            },
        )
    )
    await session.flush()
    return summary


def is_selected(sample: VoiceTrainingSample) -> bool:
    return bool(
        sample.active
        and sample.eligible
        and (
            sample.selection == "included"
            or (sample.selection == "auto" and sample.recommended)
        )
    )


async def training_data_summary(session: AsyncSession, profile_id: uuid.UUID) -> dict:
    samples = list(
        (
            await session.execute(
                sa.select(VoiceTrainingSample).where(
                    VoiceTrainingSample.voice_profile_id == profile_id,
                    VoiceTrainingSample.active.is_(True),
                )
            )
        ).scalars()
    )
    selected = [sample for sample in samples if is_selected(sample)]
    seconds = sum((sample.end_ms - sample.start_ms) / 1000 for sample in selected)
    grades = {
        grade: sum(sample.quality_grade == grade for sample in samples)
        for grade in ("excellent", "good", "fair", "poor")
    }
    return {
        "candidate_count": len(samples),
        "eligible_count": sum(sample.eligible for sample in samples),
        "recommended_count": sum(sample.recommended for sample in samples),
        "selected_count": len(selected),
        "selected_seconds": round(seconds, 2),
        "average_selected_score": round(
            sum(sample.quality_score for sample in selected) / len(selected), 4
        )
        if selected
        else None,
        "grade_counts": grades,
        "ready_to_train": seconds >= MIN_TRAINING_SECONDS,
        "ready_for_reference": seconds >= MIN_REFERENCE_SECONDS,
        "scorer_version": SCORER_VERSION,
    }


async def list_training_data(session: AsyncSession, profile_id: uuid.UUID) -> tuple[list, dict]:
    samples = list(
        (
            await session.execute(
                sa.select(VoiceTrainingSample)
                .where(
                    VoiceTrainingSample.voice_profile_id == profile_id,
                    VoiceTrainingSample.active.is_(True),
                )
                .order_by(
                    sa.desc(VoiceTrainingSample.quality_score),
                    VoiceTrainingSample.start_ms,
                    VoiceTrainingSample.id,
                )
            )
        ).scalars()
    )
    return samples, await training_data_summary(session, profile_id)


async def curate_sample(
    session: AsyncSession,
    sample: VoiceTrainingSample,
    *,
    selection: str,
    note: str,
    actor: str,
) -> VoiceTrainingSample:
    if selection not in {"auto", "included", "excluded"}:
        raise VoiceTrainingError("selection must be auto, included, or excluded")
    if selection == "included" and (not sample.active or not sample.eligible):
        raise VoiceTrainingError("ineligible or stale samples cannot be included")
    previous = sample.selection
    sample.selection = selection
    sample.curation_note = note.strip()
    sample.curated_by = actor
    sample.curated_at = datetime.now(UTC)
    session.add(
        AuditEvent(
            actor=actor,
            action="voice_training_sample_curated",
            entity_type="voice_training_sample",
            entity_id=str(sample.id),
            details={
                "voice_profile_id": str(sample.voice_profile_id),
                "previous_selection": previous,
                "selection": selection,
                "quality_score": sample.quality_score,
                "eligible": sample.eligible,
                "note": sample.curation_note,
            },
        )
    )
    await session.flush()
    return sample


async def build_plan(
    session: AsyncSession,
    profile_id: uuid.UUID,
    *,
    purpose: str,
) -> dict:
    if purpose not in {"training", "reference"}:
        raise VoiceTrainingError("purpose must be training or reference")
    profile = await session.get(VoiceProfile, profile_id)
    if profile is None:
        raise VoiceTrainingError("voice profile not found")
    if profile.global_speaker_id is None:
        raise VoiceTrainingError("voice profile has no linked speaker")
    samples = list(
        (
            await session.execute(
                sa.select(VoiceTrainingSample)
                .where(
                    VoiceTrainingSample.voice_profile_id == profile.id,
                    VoiceTrainingSample.active.is_(True),
                )
                .order_by(
                    sa.case((VoiceTrainingSample.selection == "included", 0), else_=1),
                    sa.desc(VoiceTrainingSample.quality_score),
                    VoiceTrainingSample.id,
                )
            )
        ).scalars()
    )
    selected = [sample for sample in samples if is_selected(sample)]
    if not samples:
        raise VoiceTrainingError("score training candidates before continuing")
    minimum = MIN_TRAINING_SECONDS if purpose == "training" else MIN_REFERENCE_SECONDS
    maximum = MAX_TRAINING_SECONDS if purpose == "training" else MAX_REFERENCE_SECONDS
    plan_samples: list[dict] = []
    total = 0.0
    for sample in selected:
        remaining = maximum - total
        if remaining <= 0:
            break
        duration = (sample.end_ms - sample.start_ms) / 1000
        take = min(duration, remaining)
        if take <= 0:
            continue
        snapshot = dict(sample.snapshot or {})
        item = {
            "sample_id": str(sample.id),
            "sample_updated_at": sample.updated_at.isoformat(),
            "selection": sample.selection,
            "input_hash": sample.input_hash,
            "source_asset_id": str(sample.source_asset_id)
            if sample.source_asset_id
            else None,
            "source_asset_sha256": snapshot.get("source_asset_sha256"),
            "media_file_id": str(sample.media_file_id) if sample.media_file_id else None,
            "media_name": snapshot.get("media_name"),
            "segment_id": str(sample.segment_id) if sample.segment_id else None,
            "start_ms": sample.start_ms,
            "end_ms": sample.start_ms + int(take * 1000),
            "channel_index": sample.channel_index,
            "quality_score": sample.quality_score,
            "quality_grade": sample.quality_grade,
            "warnings": sample.warnings,
        }
        plan_samples.append(item)
        total += take
    if total < minimum:
        raise VoiceTrainingError(
            f"selected training evidence has {total:.1f}s; {purpose} requires at least "
            f"{minimum:.0f}s"
        )
    payload = {
        "schema_version": 1,
        "scorer_version": SCORER_VERSION,
        "purpose": purpose,
        "voice_profile_id": str(profile.id),
        "global_speaker_id": str(profile.global_speaker_id),
        "samples": plan_samples,
        "sample_count": len(plan_samples),
        "total_seconds": round(total, 3),
        "average_quality_score": round(
            sum(item["quality_score"] for item in plan_samples) / len(plan_samples),
            4,
        ),
    }
    return {**payload, "input_hash": _canonical_hash(payload)}


@overload
async def validate_plan(
    session: AsyncSession,
    storage: Storage,
    plan: dict,
    *,
    purpose: str,
    verify_content: bool = True,
    resolve_paths: Literal[True] = True,
) -> list[tuple[Path, int, int, int | None, Asset]]: ...


@overload
async def validate_plan(
    session: AsyncSession,
    storage: Storage,
    plan: dict,
    *,
    purpose: str,
    verify_content: bool = True,
    resolve_paths: Literal[False],
) -> list[tuple[None, int, int, int | None, Asset]]: ...


async def validate_plan(
    session: AsyncSession,
    storage: Storage,
    plan: dict,
    *,
    purpose: str,
    verify_content: bool = True,
    resolve_paths: bool = True,
) -> list[tuple[Path | None, int, int, int | None, Asset]]:
    if plan.get("schema_version") != 1 or plan.get("purpose") != purpose:
        raise VoiceTrainingError("voice training plan schema or purpose changed")
    expected_hash = plan.get("input_hash")
    payload = {key: value for key, value in plan.items() if key != "input_hash"}
    if not isinstance(expected_hash, str) or _canonical_hash(payload) != expected_hash:
        raise VoiceTrainingError("voice training plan hash is invalid")

    parsed_items: list[tuple[dict, uuid.UUID, uuid.UUID]] = []
    for item in plan.get("samples") or []:
        try:
            parsed_items.append(
                (
                    item,
                    uuid.UUID(item["sample_id"]),
                    uuid.UUID(item["source_asset_id"]),
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise VoiceTrainingError("voice training plan contains invalid identifiers") from exc
    if len(parsed_items) != int(plan.get("sample_count", -1)):
        raise VoiceTrainingError("voice training plan sample count changed")

    sample_ids = {sample_id for _item, sample_id, _asset_id in parsed_items}
    asset_ids = {asset_id for _item, _sample_id, asset_id in parsed_items}
    samples = {
        sample.id: sample
        for sample in (
            await session.execute(
                sa.select(VoiceTrainingSample).where(VoiceTrainingSample.id.in_(sample_ids))
            )
        ).scalars()
    }
    assets = {
        asset.id: asset
        for asset in (
            await session.execute(sa.select(Asset).where(Asset.id.in_(asset_ids)))
        ).scalars()
    }

    materialized: list[tuple[Path | None, int, int, int | None, Asset]] = []
    available_assets: dict[uuid.UUID, bool] = {}
    verified_assets: dict[uuid.UUID, bool] = {}
    asset_paths: dict[uuid.UUID, Path] = {}
    for item, sample_id, asset_id in parsed_items:
        sample = samples.get(sample_id)
        if (
            sample is None
            or not is_selected(sample)
            or sample.input_hash != item.get("input_hash")
            or sample.updated_at.isoformat() != item.get("sample_updated_at")
            or str(sample.source_asset_id) != str(asset_id)
        ):
            raise VoiceTrainingError(
                "voice training curation changed after the job was requested; review and retry"
            )
        asset = assets.get(asset_id)
        if (
            asset is None
            or asset.sha256 != item.get("source_asset_sha256")
            or asset.kind != AssetKind.MASTER_WAV
        ):
            raise VoiceTrainingError("a frozen voice training source is missing or changed")
        if asset.id not in available_assets:
            available_assets[asset.id] = await asyncio.to_thread(storage.exists, asset.uri)
        if not available_assets[asset.id]:
            raise VoiceTrainingError("a frozen voice training source is missing or changed")
        if verify_content and asset.id not in verified_assets:
            verified_assets[asset.id] = await asyncio.to_thread(
                storage.verify,
                asset.uri,
                asset.sha256,
            )
        if verify_content and not verified_assets[asset.id]:
            raise VoiceTrainingError("a frozen voice training source is missing or changed")
        if resolve_paths and asset.id not in asset_paths:
            asset_paths[asset.id] = await asyncio.to_thread(storage.path_for, asset.uri)
        materialized.append(
            (
                asset_paths.get(asset.id),
                int(item["start_ms"]),
                int(item["end_ms"]),
                item.get("channel_index"),
                asset,
            )
        )
    return materialized


async def write_plan_dataset(
    session: AsyncSession,
    storage: Storage,
    plan: dict,
    out_dir: Path,
    *,
    purpose: str,
) -> tuple[float, list[Asset]]:
    """Materialize only the frozen, still-selected source ranges into WAV slices."""
    materialized = await validate_plan(session, storage, plan, purpose=purpose)
    out_dir.mkdir(parents=True, exist_ok=True)
    total = 0.0
    parents: dict[uuid.UUID, Asset] = {}
    for index, (path, start_ms, end_ms, channel_index, asset) in enumerate(materialized):
        data, sample_rate = await asyncio.to_thread(
            _read_slice,
            path,
            start_ms,
            end_ms,
            channel_index,
        )
        await asyncio.to_thread(
            dsp.write_wav,
            out_dir / f"slice_{index:04d}.wav",
            data,
            sample_rate,
        )
        total += data.shape[0] / sample_rate
        parents[asset.id] = asset
    return round(total, 3), list(parents.values())
