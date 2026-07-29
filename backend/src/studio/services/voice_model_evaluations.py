"""Exact-input blind voice-model comparison, ratings, and aggregate evidence."""

from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from typing import Any

import numpy as np
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import Asset, VoiceProfile

MIN_CANDIDATES = 2
MAX_CANDIDATES = 4
DIMENSIONS = (
    "naturalness",
    "intelligibility",
    "identity_similarity",
    "artifact_freedom",
    "timing",
)
_WORD_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)


class VoiceModelEvaluationError(ValueError):
    pass


def canonical_hash(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


async def model_snapshot(
    session: AsyncSession,
    profile: VoiceProfile,
    *,
    engine_version: str | None = None,
) -> dict:
    references: list[dict] = []
    for value in profile.reference_asset_ids or []:
        try:
            asset = await session.get(Asset, uuid.UUID(str(value)))
        except ValueError:
            asset = None
        references.append(
            {
                "asset_id": str(asset.id) if asset else str(value),
                "sha256": asset.sha256 if asset else None,
            }
        )
    artifacts = dict(profile.artifacts or {})
    payload = {
        "profile_id": str(profile.id),
        "identity_id": str(profile.identity_id) if profile.identity_id else None,
        "global_speaker_id": str(profile.global_speaker_id) if profile.global_speaker_id else None,
        "engine_id": profile.engine_id,
        "engine_version": engine_version,
        "status": profile.status.value,
        "references": references,
        "model": {
            "rvc_model_uri_hash": hashlib.sha256(
                str(artifacts.get("rvc_model_uri") or "").encode()
            ).hexdigest(),
            "rvc_index_uri_hash": hashlib.sha256(
                str(artifacts.get("rvc_index_uri") or "").encode()
            ).hexdigest(),
            "training_plan_hash": artifacts.get("rvc_training_plan_hash"),
            "training_sample_count": artifacts.get("rvc_training_sample_count"),
            "training_average_quality": artifacts.get("rvc_training_average_quality"),
            "training_scorer_version": artifacts.get("rvc_training_scorer_version"),
            "epochs": artifacts.get("rvc_epochs"),
        },
    }
    return {
        **payload,
        "profile_name": profile.name,
        "model_fingerprint": canonical_hash(payload),
    }


async def validate_model_snapshot(
    session: AsyncSession,
    profile: VoiceProfile,
    frozen: dict,
    *,
    engine_version: str | None = None,
) -> None:
    current = await model_snapshot(
        session,
        profile,
        engine_version=engine_version,
    )
    if (
        frozen.get("profile_id") != str(profile.id)
        or frozen.get("model_fingerprint") != current["model_fingerprint"]
    ):
        raise VoiceModelEvaluationError(
            "the compared voice model changed after evaluation dispatch"
        )


def validate_ratings(
    labels: set[str],
    ratings: list[dict],
    preferred_label: str,
) -> list[dict]:
    if len(ratings) != len(labels):
        raise VoiceModelEvaluationError("rate every candidate exactly once")
    seen: set[str] = set()
    normalized: list[dict] = []
    for row in ratings:
        label = str(row.get("label") or "").strip().upper()
        if label not in labels or label in seen:
            raise VoiceModelEvaluationError("rating labels must match every candidate")
        values: dict[str, int] = {}
        for dimension in DIMENSIONS:
            value = row.get(dimension)
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 5:
                raise VoiceModelEvaluationError(f"{dimension} must be an integer from 1 to 5")
            values[dimension] = value
        normalized.append({"label": label, **values})
        seen.add(label)
    preferred = preferred_label.strip().upper()
    if preferred != "TIE" and preferred not in labels:
        raise VoiceModelEvaluationError("preferred_label must be a candidate label or tie")
    return sorted(normalized, key=lambda row: row["label"])


def aggregate_ratings(labels: list[str], rows: list[Any]) -> dict:
    totals = {label: {dimension: [] for dimension in DIMENSIONS} for label in labels}
    preferences = {label: 0 for label in labels}
    preferences["TIE"] = 0
    blind_count = 0
    for row in rows:
        blind_count += bool(row.blind)
        for rating in row.ratings or []:
            label = rating.get("label")
            if label not in totals:
                continue
            for dimension in DIMENSIONS:
                value = rating.get(dimension)
                if isinstance(value, int) and not isinstance(value, bool):
                    totals[label][dimension].append(value)
        preferred = str(row.preferred_label or "").upper()
        if preferred in preferences:
            preferences[preferred] += 1
    candidates = {}
    for label in labels:
        dimensions = {
            dimension: round(sum(values) / len(values), 3) if values else None
            for dimension, values in totals[label].items()
        }
        scored = [value for value in dimensions.values() if value is not None]
        candidates[label] = {
            "dimensions": dimensions,
            "overall": round(sum(scored) / len(scored), 3) if scored else None,
            "preference_count": preferences[label],
        }
    return {
        "rating_count": len(rows),
        "blind_rating_count": blind_count,
        "candidates": candidates,
        "tie_count": preferences["TIE"],
    }


def provider_evidence_contribution(
    *,
    params: dict,
    candidate_metrics: dict[str, dict],
    aggregate: dict,
    revealed: bool,
) -> dict[str, Any]:
    """Describe which VC promotion evidence this blind evaluation actually supplies."""
    missing: list[str] = []
    context = dict(params.get("quality_context") or {})
    for dimension in ("language", "recording_condition", "evaluation_cohort"):
        if not context.get(dimension):
            missing.append(f"cohort:{dimension}")
    if not revealed:
        missing.append("audited_model_reveal")
    if int(aggregate.get("blind_rating_count") or 0) < 2:
        missing.append("minimum_two_blind_reviewers")

    candidates = {}
    aggregate_candidates = dict(aggregate.get("candidates") or {})
    for label, metrics in candidate_metrics.items():
        candidate_missing = []
        if not _finite_metric(metrics.get("wer")):
            candidate_missing.append("wer")
        if not _finite_metric(metrics.get("voice_similarity")):
            candidate_missing.append("voice_similarity")
        human = dict(dict(aggregate_candidates.get(label) or {}).get("dimensions") or {})
        for dimension in DIMENSIONS:
            if not _finite_metric(human.get(dimension)):
                candidate_missing.append(f"human:{dimension}")
        candidates[label] = {
            "complete_for_voice_quality_scope": not candidate_missing,
            "missing": candidate_missing,
            "metrics": {
                "wer": metrics.get("wer"),
                "voice_similarity": metrics.get("voice_similarity"),
                "naturalness_score": human.get("naturalness"),
                "human_dimensions": human,
            },
        }
        missing.extend(f"candidate:{label}:{item}" for item in candidate_missing)
    external_gates = [
        "safety_pass_rate",
        "latency_ms_p95_and_peak_memory_mb",
        "long_form_stability",
        "browser_end_to_end_streaming",
    ]
    return {
        "schema": "identity-media-studio.vc-provider-evidence-contribution.v1",
        "scope": "voice_quality",
        "complete_for_voice_quality_scope": not missing,
        "missing": missing,
        "external_provider_promotion_gates": external_gates,
        "candidates": candidates,
    }


def _finite_metric(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def output_metrics(data: np.ndarray, sample_rate: int) -> dict:
    if sample_rate <= 0 or data.size == 0:
        raise VoiceModelEvaluationError("candidate output audio is empty")
    mono = data.mean(axis=1) if data.ndim == 2 else data
    rms = float(np.sqrt(np.mean(np.square(mono))))
    peak = float(np.max(np.abs(mono)))
    frame = max(1, int(sample_rate * 0.02))
    count = max(1, math.ceil(mono.shape[0] / frame))
    padded = np.pad(mono, (0, count * frame - mono.shape[0]))
    frame_rms = np.sqrt(np.mean(np.square(padded.reshape(count, frame)), axis=1))

    def dbfs(value: float) -> float:
        return 20 * math.log10(max(value, 1e-8))

    return {
        "duration_seconds": round(mono.shape[0] / sample_rate, 4),
        "sample_rate": sample_rate,
        "channels": int(data.shape[1]) if data.ndim == 2 else 1,
        "rms_dbfs": round(dbfs(rms), 3),
        "peak_dbfs": round(dbfs(peak), 3),
        "clipping_fraction": round(float(np.mean(np.abs(mono) >= 0.995)), 8),
        "silence_fraction": round(float(np.mean(frame_rms <= 10 ** (-45 / 20))), 5),
        "scope": "technical_output_evidence_not_perceptual_quality",
    }


def normalized_words(text: str) -> list[str]:
    """Produce a deterministic, language-agnostic word sequence for WER evidence."""
    return [match.group(0).casefold() for match in _WORD_RE.finditer(text)]


def word_error_metrics(reference: str, hypothesis: str) -> dict[str, Any]:
    """Return standard Levenshtein WER and substitution/deletion/insertion counts."""
    reference_words = normalized_words(reference)
    hypothesis_words = normalized_words(hypothesis)
    if not reference_words:
        raise VoiceModelEvaluationError("reference transcript contains no words")

    # Each cell stores cost, substitutions, deletions, and insertions. Two rows keep
    # memory bounded for long evaluation utterances.
    previous = [(index, 0, 0, index) for index in range(len(hypothesis_words) + 1)]
    for reference_index, reference_word in enumerate(reference_words, start=1):
        current = [(reference_index, 0, reference_index, 0)]
        for hypothesis_index, hypothesis_word in enumerate(hypothesis_words, start=1):
            if reference_word == hypothesis_word:
                current.append(previous[hypothesis_index - 1])
                continue
            substitution = previous[hypothesis_index - 1]
            deletion = previous[hypothesis_index]
            insertion = current[hypothesis_index - 1]
            choices = (
                (
                    substitution[0] + 1,
                    substitution[1] + 1,
                    substitution[2],
                    substitution[3],
                ),
                (
                    deletion[0] + 1,
                    deletion[1],
                    deletion[2] + 1,
                    deletion[3],
                ),
                (
                    insertion[0] + 1,
                    insertion[1],
                    insertion[2],
                    insertion[3] + 1,
                ),
            )
            current.append(min(choices))
        previous = current
    errors, substitutions, deletions, insertions = previous[-1]
    return {
        "wer": errors / len(reference_words),
        "word_errors": errors,
        "substitutions": substitutions,
        "deletions": deletions,
        "insertions": insertions,
        "reference_word_count": len(reference_words),
        "hypothesis_word_count": len(hypothesis_words),
    }


def voice_similarity(reference: np.ndarray, candidate: np.ndarray) -> float:
    """Cosine similarity for two finite speaker-embedding vectors."""
    left = np.asarray(reference, dtype=np.float64).reshape(-1)
    right = np.asarray(candidate, dtype=np.float64).reshape(-1)
    if left.size == 0 or left.shape != right.shape:
        raise VoiceModelEvaluationError("speaker embeddings have incompatible dimensions")
    if not np.isfinite(left).all() or not np.isfinite(right).all():
        raise VoiceModelEvaluationError("speaker embeddings contain non-finite values")
    denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
    if denominator <= 0:
        raise VoiceModelEvaluationError("speaker embeddings have zero magnitude")
    return max(-1.0, min(1.0, float(np.dot(left, right) / denominator)))
