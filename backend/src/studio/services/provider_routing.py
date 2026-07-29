"""Versioned provider evaluation, promotion, simulation, and route provenance."""

import asyncio
import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import (
    AuditEvent,
    EvaluationDataset,
    EvaluationRun,
    EvaluationRunStatus,
    Job,
    ModelProvider,
    ProviderDeployment,
    ProviderLifecycle,
    ProviderUsage,
    RouteDecision,
    RoutingMode,
    RoutingPolicy,
)
from studio.engines.base import EngineTask, Secrets
from studio.engines.registry import EngineRegistry

DEFAULT_OPERATIONAL_LIMITS = {
    "max_attempts": 2,
    "retry_base_seconds": 2.0,
    "retry_max_seconds": 300.0,
    "retryable_error_codes": [
        "service_temporarily_unavailable",
        "provider_rate_limited",
        "provider_unavailable",
        "worker_lost",
    ],
    "circuit_failure_threshold": 3,
    "circuit_open_seconds": 300,
    "rate_limit_requests": None,
    "rate_limit_window_seconds": 60,
    "daily_budget": None,
    "monthly_budget": None,
}

_RESOURCE_METRICS = ["latency_ms_p95", "peak_memory_mb"]
_CALIBRATION_FIELDS = [
    "method",
    "operating_threshold",
    "validation_samples",
    "false_accept_rate",
    "false_reject_rate",
    "expected_calibration_error",
]
EVALUATION_REQUIREMENTS: dict[str, dict] = {
    "separation": {
        "required_metrics": ["signal_distortion_ratio", *_RESOURCE_METRICS],
        "required_cohort_dimensions": ["recording_condition"],
        "adversarial": ["adversarial"],
        "description": "Source separation quality, runtime, memory, and difficult-mixture robustness.",
    },
    "diarization": {
        "required_metrics": ["diarization_error_rate", "overlap_der", *_RESOURCE_METRICS],
        "required_cohort_dimensions": ["language", "recording_condition"],
        "adversarial": ["bias", "adversarial"],
        "description": "Speaker diarization error, overlap behavior, cohorts, and robustness.",
    },
    "asr": {
        "required_metrics": ["wer", *_RESOURCE_METRICS],
        "required_cohort_dimensions": ["language", "recording_condition"],
        "adversarial": ["bias", "adversarial"],
        "description": "Word error rate segmented by language and recording condition.",
    },
    "alignment": {
        "required_metrics": [
            "word_boundary_mae_ms",
            "alignment_coverage",
            *_RESOURCE_METRICS,
        ],
        "required_cohort_dimensions": ["language", "recording_condition"],
        "adversarial": ["bias", "adversarial"],
        "description": (
            "Word-boundary accuracy and coverage across languages and recording conditions."
        ),
    },
    "restoration": {
        "required_metrics": [
            "speech_quality_delta",
            "noise_reduction_db",
            "artifact_rate",
            *_RESOURCE_METRICS,
        ],
        "required_cohort_dimensions": ["recording_condition"],
        "adversarial": ["adversarial"],
        "human_rubric": [
            "speech_preservation",
            "artifact_suppression",
            "naturalness",
        ],
        "description": (
            "Restoration quality, noise reduction, introduced artifacts, resource use, "
            "and human speech-preservation review."
        ),
    },
    "audio_events": {
        "required_metrics": [
            "macro_f1",
            "music_f1",
            "applause_f1",
            "silence_f1",
            "false_event_rate",
            *_RESOURCE_METRICS,
        ],
        "required_cohort_dimensions": ["recording_condition", "content_condition"],
        "adversarial": ["bias", "adversarial"],
        "description": (
            "Time-bounded audio-event classification quality, false events, cohorts, "
            "runtime, memory, and difficult-condition robustness."
        ),
    },
    "transcript_safety": {
        "required_metrics": [
            "pii_precision",
            "pii_recall",
            "profanity_f1",
            "sensitive_topic_macro_f1",
            "false_positive_rate",
            *_RESOURCE_METRICS,
        ],
        "required_cohort_dimensions": ["language", "content_condition"],
        "adversarial": ["bias", "prompt_injection", "adversarial"],
        "description": (
            "Structured-PII, profanity, and sensitive-topic precision/recall, false "
            "positives, language/content cohorts, resource use, and adversarial safety."
        ),
    },
    "translation": {
        "required_metrics": [
            "comet",
            "chrf",
            "bleu",
            "source_alignment_coverage",
            "named_entity_preservation",
            *_RESOURCE_METRICS,
        ],
        "required_cohort_dimensions": [
            "language",
            "content_condition",
            "evaluation_cohort",
        ],
        "adversarial": ["bias", "prompt_injection", "adversarial"],
        "human_rubric": ["adequacy", "fluency", "terminology", "name_preservation"],
        "description": (
            "Translation adequacy/fluency, source alignment, terminology and named "
            "entity preservation across language/content cohorts and adversarial cases."
        ),
    },
    "diarize_transcribe": {
        "required_metrics": [
            "wer",
            "diarization_error_rate",
            "overlap_der",
            *_RESOURCE_METRICS,
        ],
        "required_cohort_dimensions": ["language", "recording_condition"],
        "adversarial": ["bias", "adversarial"],
        "description": "Joint transcription and speaker-attribution accuracy.",
    },
    "embedding": {
        "required_metrics": [
            "verification_eer",
            "false_match_rate",
            "true_match_rate",
            *_RESOURCE_METRICS,
        ],
        "required_cohort_dimensions": [
            "language",
            "recording_condition",
            "evaluation_cohort",
        ],
        "requires_calibration": True,
        "adversarial": ["bias", "false_match", "spoofing", "adversarial"],
        "description": "Calibrated speaker/identity verification and false-match behavior.",
    },
    "semantic_embedding": {
        "required_metrics": [
            "ndcg_at_10",
            "recall_at_10",
            "mrr_at_10",
            "zero_relevant_false_positive_rate",
            *_RESOURCE_METRICS,
        ],
        "required_cohort_dimensions": [
            "language",
            "content_condition",
            "evaluation_cohort",
        ],
        "adversarial": ["bias", "adversarial"],
        "human_rubric": ["relevance", "factual_grounding", "sensitive_content_handling"],
        "description": (
            "Semantic retrieval relevance, false-positive behavior, language/content "
            "cohorts, resource use, and human review of grounded and sensitive queries."
        ),
    },
    "detection": {
        "required_metrics": ["detection_map", "false_positive_rate", *_RESOURCE_METRICS],
        "required_cohort_dimensions": ["content_condition", "evaluation_cohort"],
        "requires_calibration": True,
        "adversarial": ["bias", "spoofing", "adversarial"],
        "description": "Calibrated face/object detection across content and evaluation cohorts.",
    },
    "tracking": {
        "required_metrics": ["tracking_idf1", "track_fragmentation_rate", *_RESOURCE_METRICS],
        "required_cohort_dimensions": ["content_condition", "evaluation_cohort"],
        "requires_calibration": True,
        "adversarial": ["bias", "spoofing", "adversarial"],
        "description": "Identity-preserving tracking, fragmentation, cohorts, and robustness.",
    },
    "person_segmentation": {
        "required_metrics": [
            "mask_iou",
            "boundary_f_score",
            "temporal_consistency",
            *_RESOURCE_METRICS,
        ],
        "required_cohort_dimensions": ["content_condition", "evaluation_cohort"],
        "requires_calibration": True,
        "adversarial": ["bias", "occlusion", "adversarial"],
        "human_rubric": ["mask_accuracy", "edge_quality", "temporal_coherence"],
        "description": (
            "Full-body mask accuracy, boundaries, temporal coherence, cohorts, and robustness."
        ),
    },
    "captioning": {
        "required_metrics": ["quality_score", "factuality_score", *_RESOURCE_METRICS],
        "required_cohort_dimensions": ["content_condition"],
        "adversarial": ["bias", "adversarial"],
        "description": "Caption quality and factuality across representative content.",
    },
    "generation": {
        "required_metrics": ["generation_quality", "safety_pass_rate", *_RESOURCE_METRICS],
        "required_cohort_dimensions": ["content_condition", "evaluation_cohort"],
        "adversarial": ["bias", "safety", "adversarial"],
        "human_rubric": ["quality", "temporal_coherence", "artifacts", "safety"],
        "description": "Generated-media quality, temporal behavior, safety, and human review.",
    },
    "replacement": {
        "required_metrics": [
            "generation_quality",
            "identity_fidelity",
            "temporal_consistency",
            "safety_pass_rate",
            *_RESOURCE_METRICS,
        ],
        "required_cohort_dimensions": ["content_condition", "evaluation_cohort"],
        "requires_calibration": True,
        "adversarial": ["bias", "false_match", "spoofing", "safety", "adversarial"],
        "human_rubric": [
            "identity_fidelity",
            "temporal_coherence",
            "artifacts",
            "disclosure",
            "safety",
        ],
        "description": "Face replacement quality, identity fidelity, safety, and disclosure.",
    },
    "vc": {
        "required_metrics": [
            "voice_similarity",
            "naturalness_score",
            "wer",
            "safety_pass_rate",
            *_RESOURCE_METRICS,
        ],
        "required_cohort_dimensions": [
            "language",
            "recording_condition",
            "evaluation_cohort",
        ],
        "requires_calibration": True,
        "adversarial": ["bias", "false_match", "spoofing", "safety", "adversarial"],
        "human_rubric": ["identity_fidelity", "naturalness", "intelligibility", "safety"],
        "description": "Converted-voice identity, naturalness, intelligibility, safety, and cohorts.",
    },
    "tts": {
        "required_metrics": [
            "naturalness_score",
            "speaker_similarity",
            "wer",
            "safety_pass_rate",
            *_RESOURCE_METRICS,
        ],
        "required_cohort_dimensions": [
            "language",
            "recording_condition",
            "evaluation_cohort",
        ],
        "requires_calibration": True,
        "adversarial": ["bias", "false_match", "spoofing", "safety", "adversarial"],
        "human_rubric": ["identity_fidelity", "naturalness", "intelligibility", "safety"],
        "description": "Generated-voice identity, naturalness, intelligibility, safety, and cohorts.",
    },
}


def evaluation_requirement(capability: str) -> dict:
    profile = EVALUATION_REQUIREMENTS[capability]
    return {
        "capability": capability,
        "required_metrics": list(profile["required_metrics"]),
        "required_cohort_dimensions": list(profile["required_cohort_dimensions"]),
        "requires_calibration": bool(profile.get("requires_calibration")),
        "calibration_fields": (
            list(_CALIBRATION_FIELDS) if profile.get("requires_calibration") else []
        ),
        "required_adversarial_categories": list(profile.get("adversarial") or []),
        "required_human_rubric_dimensions": list(profile.get("human_rubric") or []),
        "minimum_human_reviewers": 2 if profile.get("human_rubric") else 0,
        "description": profile["description"],
    }


def evaluation_requirements() -> list[dict]:
    return [evaluation_requirement(capability) for capability in sorted(EVALUATION_REQUIREMENTS)]


def _numeric(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_evaluation_evidence(
    *,
    capability: str,
    dataset: EvaluationDataset,
    metrics: dict,
    thresholds: dict,
    cohort_metrics: dict,
    calibration: dict,
    adversarial_tests: list[dict],
    human_rubric: dict,
) -> tuple[list[str], list[str]]:
    """Validate the evidence package used to qualify an operator-managed provider."""
    profile = evaluation_requirement(capability)
    failures: list[str] = []
    warnings: list[str] = []

    for metric in profile["required_metrics"]:
        if not _numeric(metrics.get(metric)):
            failures.append(f"required metric {metric} is missing or non-numeric")
        rule = thresholds.get(metric)
        if not isinstance(rule, dict) or not any(
            _numeric(rule.get(bound)) for bound in ("min", "max")
        ):
            failures.append(f"required metric {metric} lacks a numeric min/max threshold")

    dataset_cohorts = dataset.cohorts or {}
    for dimension in profile["required_cohort_dimensions"]:
        values = dataset_cohorts.get(dimension)
        if not isinstance(values, list) or not values:
            failures.append(f"dataset lacks required cohort dimension {dimension}")
            continue
        dimension_results = cohort_metrics.get(dimension)
        if not isinstance(dimension_results, dict):
            failures.append(f"results lack required cohort dimension {dimension}")
            continue
        for value in values:
            result = dimension_results.get(str(value))
            if not isinstance(result, dict) or not any(
                _numeric(result.get(metric)) for metric in profile["required_metrics"]
            ):
                failures.append(f"cohort {dimension}/{value} lacks a numeric required metric")

    if profile["requires_calibration"]:
        for field in profile["calibration_fields"]:
            value = calibration.get(field)
            if field == "method":
                if not isinstance(value, str) or not value.strip():
                    failures.append("calibration method is required")
            elif not _numeric(value):
                failures.append(f"calibration {field} is missing or non-numeric")
        samples = calibration.get("validation_samples")
        if _numeric(samples) and samples < 1:
            failures.append("calibration validation_samples must be positive")

    tests_by_category: dict[str, list[dict]] = {}
    for test in adversarial_tests:
        category = test.get("category")
        if isinstance(category, str):
            tests_by_category.setdefault(category, []).append(test)
    for category in profile["required_adversarial_categories"]:
        evidence = tests_by_category.get(category) or []
        if not evidence:
            failures.append(f"adversarial evidence lacks required category {category}")
        elif not all(test.get("passed") is True for test in evidence):
            failures.append(f"adversarial category {category} did not pass")

    rubric_dimensions = profile["required_human_rubric_dimensions"]
    if rubric_dimensions:
        reviewers = human_rubric.get("reviewers")
        if not isinstance(reviewers, int) or isinstance(reviewers, bool) or reviewers < 2:
            failures.append("human rubric requires at least 2 reviewers")
        dimensions = human_rubric.get("dimensions")
        if not isinstance(dimensions, dict):
            failures.append("human rubric dimensions are required")
        else:
            for dimension in rubric_dimensions:
                if not _numeric(dimensions.get(dimension)):
                    failures.append(f"human rubric dimension {dimension} is missing or non-numeric")

    if dataset.ground_truth_asset_id is None:
        warnings.append("dataset has no linked ground-truth asset")
    if not dataset.checksum:
        warnings.append("dataset has no checksum")
    return failures, warnings


def operational_limits(provider: ModelProvider) -> dict:
    return {**DEFAULT_OPERATIONAL_LIMITS, **dict(provider.operational_limits or {})}


def apply_job_retry_policy(job: Job, provider: ModelProvider) -> None:
    """Snapshot the strictest selected-provider retry policy onto the durable job."""
    limits = operational_limits(provider)
    payload = dict(job.payload or {})
    existing = payload.get("_provider_retry")
    policy = {
        "max_attempts": int(limits["max_attempts"]),
        "retry_base_seconds": float(limits["retry_base_seconds"]),
        "retry_max_seconds": float(limits["retry_max_seconds"]),
        "retryable_error_codes": list(limits["retryable_error_codes"]),
        "provider_keys": [provider.key],
    }
    if isinstance(existing, dict):
        policy["max_attempts"] = min(
            int(existing.get("max_attempts", policy["max_attempts"])),
            policy["max_attempts"],
        )
        policy["retry_base_seconds"] = max(
            float(existing.get("retry_base_seconds", policy["retry_base_seconds"])),
            policy["retry_base_seconds"],
        )
        policy["retry_max_seconds"] = max(
            policy["retry_base_seconds"],
            min(
                float(existing.get("retry_max_seconds", policy["retry_max_seconds"])),
                policy["retry_max_seconds"],
            ),
        )
        prior_codes = set(existing.get("retryable_error_codes") or [])
        policy["retryable_error_codes"] = sorted(prior_codes & set(policy["retryable_error_codes"]))
        policy["provider_keys"] = list(
            dict.fromkeys([*(existing.get("provider_keys") or []), provider.key])
        )
    payload["_provider_retry"] = policy
    job.payload = payload
    job.max_attempts = policy["max_attempts"]


def context_hash(context: dict) -> str:
    canonical = json.dumps(
        context,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def thresholds_pass(metrics: dict, thresholds: dict) -> tuple[bool, list[str]]:
    failures: list[str] = []
    for metric, rule in thresholds.items():
        value = metrics.get(metric)
        if not isinstance(value, (int, float)):
            failures.append(f"{metric} is missing or non-numeric")
            continue
        if not isinstance(rule, dict):
            failures.append(f"{metric} threshold must define min or max")
            continue
        minimum = rule.get("min")
        maximum = rule.get("max")
        if minimum is not None and value < minimum:
            failures.append(f"{metric} {value:g} is below minimum {minimum:g}")
        if maximum is not None and value > maximum:
            failures.append(f"{metric} {value:g} exceeds maximum {maximum:g}")
    return not failures, failures


async def sync_registry(
    session: AsyncSession,
    registry: EngineRegistry,
    secrets: Secrets,
) -> list[ModelProvider]:
    await session.execute(
        sa.text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": 7_210_042_026},
    )
    providers: list[ModelProvider] = []
    for engine in registry.all():
        provider = await session.scalar(
            sa.select(ModelProvider).where(ModelProvider.key == engine.id)
        )
        # Status checks may import native ML runtimes on first use. Keep those
        # imports and filesystem probes off API/worker event loops.
        status = await asyncio.to_thread(engine.status, secrets)
        if provider is None:
            provider = ModelProvider(
                key=engine.id,
                name=engine.display_name,
                deployment=(
                    ProviderDeployment.LOCAL if engine.local else ProviderDeployment.HOSTED
                ),
                lifecycle=ProviderLifecycle.DRAFT,
                capabilities=[engine.task.value],
                modalities=[],
                version=engine.version,
                source=engine.__class__.__module__,
                license=getattr(engine, "license", ""),
                hardware=getattr(engine, "hardware", {}),
                limitations=list(getattr(engine, "limitations", [])),
                model_card={
                    "description": engine.description,
                    "runtime_engine_id": engine.id,
                },
                setup_requirements=list(status.guidance or engine.setup),
                readiness="ready" if status.available else "unavailable",
                health="healthy" if status.available else "unavailable",
                enabled=False,
                created_by="system:registry-sync",
            )
            session.add(provider)
        else:
            provider.name = engine.display_name
            provider.version = engine.version
            provider.source = engine.__class__.__module__
            provider.license = getattr(engine, "license", "")
            provider.hardware = getattr(engine, "hardware", {})
            provider.limitations = list(getattr(engine, "limitations", []))
            provider.model_card = {
                **(provider.model_card or {}),
                "description": engine.description,
                "runtime_engine_id": engine.id,
            }
            provider.capabilities = sorted(set(provider.capabilities or []) | {engine.task.value})
            provider.readiness = "ready" if status.available else "unavailable"
            now = datetime.now(UTC)
            if not status.available:
                provider.health = "unavailable"
            elif provider.circuit_open_until and provider.circuit_open_until > now:
                provider.health = "circuit_open"
            elif provider.health not in {"degraded", "circuit_open", "half_open"}:
                provider.health = "healthy"
            provider.setup_requirements = list(status.guidance or engine.setup)
        await session.flush()
        release = engine.release_evaluation
        if (
            release
            and provider.promoted_evaluation_run_id is None
            and provider.lifecycle in {ProviderLifecycle.DRAFT, ProviderLifecycle.EVALUATING}
        ):
            dataset = await session.scalar(
                sa.select(EvaluationDataset).where(
                    EvaluationDataset.key == release["dataset_key"],
                    EvaluationDataset.version == release["dataset_version"],
                )
            )
            if dataset is None:
                dataset = EvaluationDataset(
                    key=release["dataset_key"],
                    version=release["dataset_version"],
                    name="Studio release adapter conformance",
                    description=(
                        "Versioned adapter-contract regression gate shipped with "
                        "Identity Media Studio. Operators should add task-quality "
                        "datasets before changing providers."
                    ),
                    capabilities=[engine.task.value],
                    modalities=[],
                    source="studio release test suite",
                    license="internal conformance fixture",
                    cohorts={},
                    provenance={"kind": "release_conformance"},
                    created_by="system:registry-sync",
                )
                session.add(dataset)
                await session.flush()
            elif engine.task.value not in dataset.capabilities:
                dataset.capabilities = sorted(set(dataset.capabilities or []) | {engine.task.value})
            run = await session.scalar(
                sa.select(EvaluationRun).where(
                    EvaluationRun.provider_id == provider.id,
                    EvaluationRun.dataset_id == dataset.id,
                    EvaluationRun.capability == engine.task.value,
                    EvaluationRun.lineage["kind"].astext == "release_conformance",
                )
            )
            if run is None:
                run = EvaluationRun(
                    provider_id=provider.id,
                    dataset_id=dataset.id,
                    capability=engine.task.value,
                    status=EvaluationRunStatus.PASSED,
                    metrics=release["metrics"],
                    cohort_metrics={},
                    thresholds=release["thresholds"],
                    parameters={},
                    hardware={},
                    lineage={
                        "kind": "release_conformance",
                        "engine_id": engine.id,
                        "engine_version": engine.version,
                    },
                    human_rubric={},
                    calibration={},
                    adversarial_tests=[],
                    evidence_status="conformance",
                    evidence_failures=[],
                    evidence_warnings=[],
                    shadow=False,
                    reviewed_by="system:release-gate",
                    reviewed_at=datetime.now(UTC),
                    started_at=datetime.now(UTC),
                    finished_at=datetime.now(UTC),
                    created_by="system:registry-sync",
                )
                session.add(run)
                await session.flush()
            else:
                run.evidence_status = "conformance"
            provider.lifecycle = ProviderLifecycle.ACTIVE
            provider.enabled = True
            provider.promoted_evaluation_run_id = run.id
        providers.append(provider)
    await session.commit()
    for provider in providers:
        await session.refresh(provider)
    return providers


async def finalize_evaluation(
    session: AsyncSession,
    run: EvaluationRun,
    *,
    metrics: dict,
    cohort_metrics: dict,
    human_rubric: dict,
    calibration: dict,
    adversarial_tests: list[dict],
    dataset: EvaluationDataset,
    reviewer: str,
) -> tuple[EvaluationRun, list[str]]:
    thresholds_ok, threshold_failures = thresholds_pass(metrics, run.thresholds or {})
    evidence_failures, evidence_warnings = validate_evaluation_evidence(
        capability=run.capability,
        dataset=dataset,
        metrics=metrics,
        thresholds=run.thresholds or {},
        cohort_metrics=cohort_metrics,
        calibration=calibration,
        adversarial_tests=adversarial_tests,
        human_rubric=human_rubric,
    )
    failures = [*threshold_failures, *evidence_failures]
    run.metrics = metrics
    run.cohort_metrics = cohort_metrics
    run.human_rubric = human_rubric
    run.calibration = calibration
    run.adversarial_tests = adversarial_tests
    run.evidence_status = "complete" if not evidence_failures else "incomplete"
    run.evidence_failures = evidence_failures
    run.evidence_warnings = evidence_warnings
    run.status = (
        EvaluationRunStatus.PASSED
        if thresholds_ok and not evidence_failures
        else EvaluationRunStatus.FAILED
    )
    run.reviewed_by = reviewer
    run.reviewed_at = datetime.now(UTC)
    run.finished_at = datetime.now(UTC)
    session.add(
        AuditEvent(
            actor=reviewer,
            action="provider_evaluation_finalized",
            entity_type="evaluation_run",
            entity_id=str(run.id),
            details={
                "provider_id": str(run.provider_id),
                "capability": run.capability,
                "status": run.status.value,
                "threshold_failures": threshold_failures,
                "evidence_failures": evidence_failures,
                "evidence_warnings": evidence_warnings,
            },
        )
    )
    await session.commit()
    return run, failures


async def promote_provider(
    session: AsyncSession,
    provider: ModelProvider,
    run: EvaluationRun,
    *,
    actor: str,
    audit_action: str = "model_provider_promoted",
    reason: str = "",
) -> ModelProvider:
    if run.provider_id != provider.id:
        raise ValueError("evaluation belongs to a different provider")
    if run.status != EvaluationRunStatus.PASSED or run.reviewed_at is None:
        raise ValueError("only a reviewed, passing evaluation can be promoted")
    if run.shadow:
        raise ValueError("shadow evaluations cannot be promoted directly")
    if (
        audit_action != "model_provider_rolled_back"
        and (run.lineage or {}).get("kind") != "release_conformance"
        and not (run.lineage or {}).get("graduated_from_shadow_run_id")
    ):
        raise ValueError("promotion requires a graduated passing shadow evaluation")
    if (
        audit_action != "model_provider_rolled_back"
        and (run.lineage or {}).get("kind") != "release_conformance"
        and run.evidence_status != "complete"
    ):
        raise ValueError("promotion requires complete capability evaluation evidence")
    if run.capability not in (provider.capabilities or []):
        raise ValueError("evaluation capability is not declared by the provider")
    previous_evaluation_run_id = provider.promoted_evaluation_run_id
    provider.lifecycle = ProviderLifecycle.ACTIVE
    provider.enabled = True
    provider.promoted_evaluation_run_id = run.id
    session.add(
        AuditEvent(
            actor=actor,
            action=audit_action,
            entity_type="model_provider",
            entity_id=str(provider.id),
            details={
                "evaluation_run_id": str(run.id),
                "previous_evaluation_run_id": (
                    str(previous_evaluation_run_id)
                    if previous_evaluation_run_id is not None
                    else None
                ),
                "capability": run.capability,
                "version": provider.version,
                "reason": reason.strip(),
            },
        )
    )
    await session.commit()
    await session.refresh(provider)
    return provider


def _provider_order(
    providers: list[ModelProvider],
    policy: RoutingPolicy | None,
) -> list[ModelProvider]:
    by_id = {str(provider.id): provider for provider in providers}
    ordered: list[ModelProvider] = []
    if policy and policy.preferred_provider_id:
        preferred = by_id.get(str(policy.preferred_provider_id))
        if preferred:
            ordered.append(preferred)
    if policy:
        for provider_id in policy.fallback_provider_ids or []:
            provider = by_id.get(str(provider_id))
            if provider and provider not in ordered:
                ordered.append(provider)
    remainder = [provider for provider in providers if provider not in ordered]
    remainder.sort(
        key=lambda provider: (
            -float((provider.model_card or {}).get("quality_score", 0)),
            provider.cost_per_unit if provider.cost_per_unit is not None else 0,
            provider.latency_ms if provider.latency_ms is not None else 0,
            provider.key,
        )
    )
    return [*ordered, *remainder]


async def _routing_policy(
    session: AsyncSession,
    capability: str,
    project_id: uuid.UUID | None,
) -> RoutingPolicy | None:
    statement = (
        sa.select(RoutingPolicy)
        .where(
            RoutingPolicy.capability == capability,
            RoutingPolicy.active.is_(True),
        )
        .order_by(
            sa.case((RoutingPolicy.project_id == project_id, 0), else_=1),
            RoutingPolicy.updated_at.desc(),
        )
    )
    if project_id is None:
        statement = statement.where(RoutingPolicy.project_id.is_(None))
    else:
        statement = statement.where(
            sa.or_(
                RoutingPolicy.project_id == project_id,
                RoutingPolicy.project_id.is_(None),
            )
        )
    return await session.scalar(statement.limit(1))


def _minimum_limit(*values):
    present = [value for value in values if value is not None]
    return min(present) if present else None


def _effective_limits(
    provider: ModelProvider,
    policy: RoutingPolicy | None,
) -> dict:
    limits = operational_limits(provider)
    constraints = dict(policy.constraints or {}) if policy else {}
    for key in ("rate_limit_requests", "daily_budget", "monthly_budget"):
        limits[key] = _minimum_limit(limits.get(key), constraints.get(key))
    if constraints.get("rate_limit_window_seconds") is not None:
        limits["rate_limit_window_seconds"] = int(constraints["rate_limit_window_seconds"])
    return limits


async def _operational_usage(
    session: AsyncSession,
    provider: ModelProvider,
    *,
    limits: dict,
    now: datetime,
) -> dict:
    day_start = datetime(now.year, now.month, now.day, tzinfo=UTC)
    month_start = datetime(now.year, now.month, 1, tzinfo=UTC)
    rate_start = now - timedelta(seconds=int(limits["rate_limit_window_seconds"]))
    reserved_requests = await session.scalar(
        sa.select(sa.func.count(RouteDecision.id)).where(
            RouteDecision.selected_provider_id == provider.id,
            RouteDecision.created_at >= rate_start,
            RouteDecision.context["_routing_reservation"].astext == "true",
        )
    )
    costs = (
        await session.execute(
            sa.select(
                sa.func.coalesce(
                    sa.func.sum(ProviderUsage.cost).filter(ProviderUsage.created_at >= day_start),
                    0,
                ),
                sa.func.coalesce(
                    sa.func.sum(ProviderUsage.cost).filter(ProviderUsage.created_at >= month_start),
                    0,
                ),
            ).where(ProviderUsage.provider_id == provider.id)
        )
    ).one()
    return {
        "reserved_requests_in_window": int(reserved_requests or 0),
        "rate_window_seconds": int(limits["rate_limit_window_seconds"]),
        "daily_cost": float(costs[0] or 0),
        "monthly_cost": float(costs[1] or 0),
    }


def _eligibility_reasons(
    provider: ModelProvider,
    evaluation: EvaluationRun | None,
    *,
    policy: RoutingPolicy | None,
    context: dict,
    now: datetime,
    limits: dict,
    usage: dict,
) -> list[str]:
    reasons: list[str] = []
    requested_key = context.get("requested_provider_key")
    if requested_key and provider.key != requested_key:
        reasons.append("different_provider_requested")
    if provider.lifecycle != ProviderLifecycle.ACTIVE or not provider.enabled:
        reasons.append("provider_not_active")
    if evaluation is None or evaluation.status != EvaluationRunStatus.PASSED:
        reasons.append("no_promoted_passing_evaluation")
    circuit_is_open = bool(provider.circuit_open_until and provider.circuit_open_until > now)
    circuit_can_probe = bool(
        provider.health == "circuit_open"
        and provider.circuit_open_until
        and provider.circuit_open_until <= now
    )
    if provider.readiness != "ready" or (
        provider.health not in {"healthy", "degraded"} and not circuit_can_probe
    ):
        reasons.append("provider_unavailable")
    if circuit_is_open:
        reasons.append("circuit_open")
    constraints = dict(policy.constraints or {}) if policy else {}
    if (
        policy
        and policy.mode == RoutingMode.LOCAL_ONLY
        and provider.deployment != ProviderDeployment.LOCAL
    ):
        reasons.append("local_only")
    if (
        context.get("privacy_mode") == "local_only"
        and provider.deployment != ProviderDeployment.LOCAL
    ):
        reasons.append("privacy_requires_local")
    allowed_locations = set(
        context.get("allowed_data_locations") or constraints.get("allowed_data_locations") or []
    )
    if allowed_locations and not (allowed_locations & set(provider.data_locations or [])):
        reasons.append("data_location_not_allowed")
    if (
        context.get("external_processing_allowed") is False
        and provider.deployment != ProviderDeployment.LOCAL
    ):
        reasons.append("external_processing_denied")
    max_latency = context.get("max_latency_ms", constraints.get("max_latency_ms"))
    if (
        max_latency is not None
        and provider.latency_ms is not None
        and provider.latency_ms > max_latency
    ):
        reasons.append("latency_limit")
    max_cost = context.get("max_cost_per_unit", constraints.get("max_cost_per_unit"))
    if (
        max_cost is not None
        and provider.cost_per_unit is not None
        and provider.cost_per_unit > max_cost
    ):
        reasons.append("cost_limit")
    remaining_budget = context.get("remaining_budget")
    expected_units = float(context.get("expected_units") or 0)
    if (
        remaining_budget is not None
        and provider.cost_per_unit is not None
        and provider.cost_per_unit * expected_units > remaining_budget
    ):
        reasons.append("budget_exceeded")
    if (provider.quota or {}).get("remaining") == 0:
        reasons.append("quota_exhausted")
    expected_cost = (provider.cost_per_unit or 0) * expected_units
    rate_limit = limits.get("rate_limit_requests")
    if rate_limit is not None and usage["reserved_requests_in_window"] >= int(rate_limit):
        reasons.append("rate_limit_exceeded")
    daily_budget = limits.get("daily_budget")
    if daily_budget is not None and usage["daily_cost"] + expected_cost > float(daily_budget):
        reasons.append("daily_budget_exceeded")
    monthly_budget = limits.get("monthly_budget")
    if monthly_budget is not None and usage["monthly_cost"] + expected_cost > float(monthly_budget):
        reasons.append("monthly_budget_exceeded")
    return reasons


async def simulate_route(
    session: AsyncSession,
    *,
    capability: str,
    project_id: uuid.UUID | None,
    context: dict,
    request_id: str | None = None,
    persist: bool = True,
    consume: bool = False,
) -> tuple[RouteDecision, ModelProvider | None]:
    if consume and not persist:
        raise ValueError("a provider reservation must be persisted")
    if consume:
        await session.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"studio-provider-route:{capability}"},
        )
    policy = await _routing_policy(session, capability, project_id)
    providers = list(
        (
            await session.execute(
                sa.select(ModelProvider).where(ModelProvider.capabilities.contains([capability]))
            )
        ).scalars()
    )
    evaluations = {
        run.id: run
        for run in (
            await session.execute(
                sa.select(EvaluationRun).where(
                    EvaluationRun.id.in_(
                        [
                            provider.promoted_evaluation_run_id
                            for provider in providers
                            if provider.promoted_evaluation_run_id
                        ]
                    )
                )
            )
        ).scalars()
    }
    ordered = _provider_order(providers, policy)
    requested_key = context.get("requested_provider_key")
    if requested_key:
        ordered.sort(key=lambda provider: provider.key != requested_key)
    now = datetime.now(UTC)
    candidate_results: list[dict] = []
    selected: ModelProvider | None = None
    selected_evaluation: EvaluationRun | None = None
    selected_can_probe = False
    for provider in ordered:
        evaluation = evaluations.get(provider.promoted_evaluation_run_id)
        limits = _effective_limits(provider, policy)
        usage = await _operational_usage(
            session,
            provider,
            limits=limits,
            now=now,
        )
        reasons = _eligibility_reasons(
            provider,
            evaluation,
            policy=policy,
            context=context,
            now=now,
            limits=limits,
            usage=usage,
        )
        candidate_results.append(
            {
                "provider_id": str(provider.id),
                "provider_key": provider.key,
                "eligible": not reasons,
                "reasons": reasons,
                "evaluation_run_id": str(evaluation.id) if evaluation else None,
                "latency_ms": provider.latency_ms,
                "cost_per_unit": provider.cost_per_unit,
                "operational_limits": limits,
                "operational_usage": usage,
            }
        )
        if selected is None and not reasons:
            selected = provider
            selected_evaluation = evaluation
            selected_can_probe = bool(
                provider.health == "circuit_open"
                and provider.circuit_open_until
                and provider.circuit_open_until <= now
            )
    decision_context = dict(context)
    decision_context["_routing_reservation"] = consume
    decision = RouteDecision(
        request_id=request_id or uuid.uuid4().hex,
        context_hash=context_hash(
            {
                "capability": capability,
                "project_id": str(project_id) if project_id else None,
                "context": context,
                "policy_id": str(policy.id) if policy else None,
            }
        ),
        project_id=project_id,
        capability=capability,
        routing_policy_id=policy.id if policy else None,
        selected_provider_id=selected.id if selected else None,
        evaluation_run_id=selected_evaluation.id if selected_evaluation else None,
        mode=policy.mode.value if policy else RoutingMode.PREFERRED.value,
        candidates=candidate_results,
        reasons=(
            ["selected_first_eligible_evaluated_provider"]
            if selected
            else ["no_eligible_evaluated_provider"]
        ),
        context=decision_context,
    )
    if persist:
        session.add(decision)
        if consume and selected is not None and selected_can_probe:
            selected.health = "half_open"
        await session.commit()
    return decision, selected


async def record_usage(
    session: AsyncSession,
    *,
    decision: RouteDecision,
    provider: ModelProvider,
    attempt: int,
    units: float,
    latency_ms: float | None,
    success: bool,
    error_code: str | None = None,
) -> ProviderUsage:
    usage = ProviderUsage(
        route_decision_id=decision.id,
        provider_id=provider.id,
        capability=decision.capability,
        attempt=max(1, attempt),
        units=units,
        cost=units * (provider.cost_per_unit or 0),
        latency_ms=latency_ms,
        success=success,
        error_code=error_code,
    )
    session.add(usage)
    if success:
        provider.consecutive_failures = 0
        provider.circuit_open_until = None
        provider.health = "healthy"
    else:
        provider.consecutive_failures += 1
        provider.health = "degraded"
        limits = operational_limits(provider)
        if provider.consecutive_failures >= int(limits["circuit_failure_threshold"]):
            provider.circuit_open_until = datetime.now(UTC) + timedelta(
                seconds=int(limits["circuit_open_seconds"])
            )
            provider.health = "circuit_open"
    await session.commit()
    return usage


async def record_job_usage(
    session: AsyncSession,
    *,
    job_id: uuid.UUID,
    success: bool,
    error_code: str | None,
    latency_ms: float,
) -> list[ProviderUsage]:
    """Idempotently attribute a completed job to every provider route it used."""
    job = await session.get(Job, job_id)
    rows: list[ProviderUsage] = []
    attempt = max(1, job.attempts if job else 1)
    route_ids = (job.route_decision_ids if job else []) or []
    if job is not None:
        by_attempt = (job.payload or {}).get("_route_decisions_by_attempt")
        if isinstance(by_attempt, dict):
            route_ids = by_attempt.get(str(attempt)) or []
    for raw_id in route_ids:
        decision_id = uuid.UUID(str(raw_id))
        exists = await session.scalar(
            sa.select(ProviderUsage.id).where(
                ProviderUsage.route_decision_id == decision_id,
                ProviderUsage.attempt == attempt,
            )
        )
        if exists is not None:
            continue
        decision = await session.get(RouteDecision, decision_id)
        if decision is None or decision.selected_provider_id is None:
            continue
        provider = await session.get(ModelProvider, decision.selected_provider_id)
        if provider is None:
            continue
        rows.append(
            await record_usage(
                session,
                decision=decision,
                provider=provider,
                attempt=attempt,
                units=1,
                latency_ms=latency_ms,
                success=success,
                error_code=error_code,
            )
        )
    return rows


def capability_values() -> list[str]:
    return [task.value for task in EngineTask]
