"""Portable, bounded video face-track records without biometric embedding disclosure."""

from __future__ import annotations

import csv
import io
import math
import uuid
from typing import Any

from studio.db.models import IdentityObservation, ObservationModality


def _number(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _region(value: Any) -> dict[str, Any]:
    source = value if isinstance(value, dict) else {}
    normalized_source = source.get("normalized")
    normalized = normalized_source if isinstance(normalized_source, dict) else {}
    return {
        "x": max(0, round(_number(source.get("x")))),
        "y": max(0, round(_number(source.get("y")))),
        "width": max(0, round(_number(source.get("width")))),
        "height": max(0, round(_number(source.get("height")))),
        "normalized": {
            "x": _number(normalized.get("x")),
            "y": _number(normalized.get("y")),
            "width": _number(normalized.get("width")),
            "height": _number(normalized.get("height")),
        },
    }


def track_record(
    observation: IdentityObservation,
    *,
    identity_display_name: str | None,
) -> dict[str, Any]:
    if observation.modality != ObservationModality.VIDEO_FACE_TRACK:
        raise ValueError("face-track export accepts only video face-track observations")
    meta = observation.meta if isinstance(observation.meta, dict) else {}
    raw_samples = meta.get("sampled_observations")
    if not isinstance(raw_samples, list) or not raw_samples:
        raw_samples = [
            {
                "start_ms": observation.start_ms,
                "end_ms": observation.end_ms,
                "region": observation.region,
                "confidence": meta.get("track_confidence"),
            }
        ]
    samples = []
    for sample_index, value in enumerate(raw_samples):
        if not isinstance(value, dict):
            continue
        start_ms = int(_number(value.get("start_ms"), _number(observation.start_ms)))
        end_ms = int(_number(value.get("end_ms"), _number(observation.end_ms)))
        samples.append(
            {
                "sample_index": sample_index,
                "start_ms": max(0, start_ms),
                "end_ms": max(max(0, start_ms) + 1, end_ms),
                "region": _region(value.get("region")),
                "confidence": (
                    _number(value.get("confidence"))
                    if value.get("confidence") is not None
                    else None
                ),
                "active_speaker_score": (
                    _number(value.get("active_speaker_score"))
                    if value.get("active_speaker_score") is not None
                    else None
                ),
            }
        )
    attributes = meta.get("attributes")
    safe_attributes = attributes if isinstance(attributes, dict) else {}
    return {
        "observation_id": str(observation.id),
        "identity_id": str(observation.identity_id) if observation.identity_id else None,
        "identity_display_name": identity_display_name,
        "start_ms": observation.start_ms,
        "end_ms": observation.end_ms,
        "representative_region": _region(observation.region),
        "quality_score": (
            _number(observation.quality_score) if observation.quality_score is not None else None
        ),
        "track_confidence": (
            _number(meta.get("track_confidence"))
            if meta.get("track_confidence") is not None
            else None
        ),
        "engine": {
            "id": observation.engine_id,
            "version": observation.engine_version,
        },
        "sampling": {
            "sample_count": len(samples),
            "sample_interval_ms": (
                _number(safe_attributes.get("sample_interval_ms"))
                if safe_attributes.get("sample_interval_ms") is not None
                else None
            ),
            "association_distance": (
                _number(safe_attributes.get("association_distance"))
                if safe_attributes.get("association_distance") is not None
                else None
            ),
        },
        "samples": samples,
    }


def document(media_file_id: uuid.UUID, tracks: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema": "identity-media-studio.video-face-tracks.v1",
        "media_file_id": str(media_file_id),
        "coordinate_systems": {
            "pixel": "source or analysis-proxy pixel coordinates recorded by the provider",
            "normalized": "0..1 coordinates relative to the analyzed frame",
        },
        "track_count": len(tracks),
        "sample_count": sum(len(track["samples"]) for track in tracks),
        "tracks": tracks,
    }


def csv_text(tracks: list[dict[str, Any]]) -> str:
    output = io.StringIO(newline="")
    fields = [
        "observation_id",
        "identity_id",
        "identity_display_name",
        "track_start_ms",
        "track_end_ms",
        "quality_score",
        "track_confidence",
        "engine_id",
        "engine_version",
        "sample_index",
        "sample_start_ms",
        "sample_end_ms",
        "x",
        "y",
        "width",
        "height",
        "normalized_x",
        "normalized_y",
        "normalized_width",
        "normalized_height",
        "confidence",
        "active_speaker_score",
    ]
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for track in tracks:
        for sample in track["samples"]:
            region = sample["region"]
            normalized = region["normalized"]
            writer.writerow(
                {
                    "observation_id": track["observation_id"],
                    "identity_id": track["identity_id"],
                    "identity_display_name": track["identity_display_name"],
                    "track_start_ms": track["start_ms"],
                    "track_end_ms": track["end_ms"],
                    "quality_score": track["quality_score"],
                    "track_confidence": track["track_confidence"],
                    "engine_id": track["engine"]["id"],
                    "engine_version": track["engine"]["version"],
                    "sample_index": sample["sample_index"],
                    "sample_start_ms": sample["start_ms"],
                    "sample_end_ms": sample["end_ms"],
                    "x": region["x"],
                    "y": region["y"],
                    "width": region["width"],
                    "height": region["height"],
                    "normalized_x": normalized["x"],
                    "normalized_y": normalized["y"],
                    "normalized_width": normalized["width"],
                    "normalized_height": normalized["height"],
                    "confidence": sample["confidence"],
                    "active_speaker_score": sample["active_speaker_score"],
                }
            )
    return output.getvalue()
