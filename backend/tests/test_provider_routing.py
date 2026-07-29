import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import sqlalchemy as sa

from studio.db.models import (
    AuditEvent,
    EvaluationDataset,
    Job,
    JobStatus,
    JobType,
    Lane,
    ModelProvider,
    RouteDecision,
)
from studio.services import provider_routing
from tests.conftest import build_test_registry, make_test_app, requires_db

pytestmark = requires_db


async def test_registry_sync_refreshes_runtime_owned_provider_metadata(session_factory):
    registry = build_test_registry()
    engine = registry.get("insightface-face")
    engine.license = "first license"
    engine.limitations = ["first limitation"]

    async with session_factory() as session:
        await provider_routing.sync_registry(session, registry, {})

    engine.license = "updated license"
    engine.limitations = ["updated limitation"]
    async with session_factory() as session:
        await provider_routing.sync_registry(session, registry, {})
        provider = await session.scalar(
            sa.select(ModelProvider).where(ModelProvider.key == engine.id)
        )

    assert provider is not None
    assert provider.license == "updated license"
    assert provider.limitations == ["updated limitation"]
    assert provider.source == engine.__class__.__module__
    assert provider.model_card["description"] == engine.description


@pytest.fixture
async def api(session_factory):
    del session_factory
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            yield client


async def _passing_evaluation(
    client,
    provider_id,
    dataset_id,
    *,
    capability="captioning",
    score=0.95,
):
    created = await client.post(
        "/api/v1/evaluation-runs",
        json={
            "provider_id": provider_id,
            "dataset_id": dataset_id,
            "capability": capability,
            "thresholds": {
                "quality_score": {"min": 0.9},
                "factuality_score": {"min": 0.8},
                "latency_ms_p95": {"max": 2000},
                "peak_memory_mb": {"max": 4096},
            },
            "parameters": {"beam_size": 5},
            "seed": 42,
            "hardware": {"gpu": "test"},
            "lineage": {"code_revision": "test"},
            "shadow": True,
        },
    )
    assert created.status_code == 201, created.text
    finalized = await client.post(
        f"/api/v1/evaluation-runs/{created.json()['id']}/finalize",
        json={
            "metrics": {
                "quality_score": score,
                "factuality_score": 0.91,
                "latency_ms_p95": 500,
                "peak_memory_mb": 1024,
            },
            "cohort_metrics": {
                "content_condition": {"studio": {"quality_score": score, "factuality_score": 0.91}}
            },
            "human_rubric": {"reviewers": 2, "mean": 4.5},
            "adversarial_tests": [
                {
                    "category": category,
                    "suite": "caption-risk-suite",
                    "version": "1",
                    "samples": 20,
                    "passed": True,
                }
                for category in ("bias", "adversarial")
            ],
        },
    )
    assert finalized.status_code == 200, finalized.text
    assert finalized.json()["status"] == "passed"
    direct_promotion = await client.post(
        f"/api/v1/model-providers/{provider_id}/promote",
        json={"evaluation_run_id": finalized.json()["id"]},
    )
    assert direct_promotion.status_code == 409
    graduated = await client.post(
        f"/api/v1/evaluation-runs/{finalized.json()['id']}/graduate-shadow",
        json={"reason": "Shadow results and cohort evidence were reviewed"},
    )
    assert graduated.status_code == 201, graduated.text
    assert graduated.json()["shadow"] is False
    assert graduated.json()["lineage"]["graduated_from_shadow_run_id"] == finalized.json()["id"]
    return graduated.json()


async def test_evaluation_gated_provider_promotion_and_route_provenance(
    api,
    session_factory,
):
    client = api
    requirements = await client.get("/api/v1/evaluation-requirements")
    assert requirements.status_code == 200
    caption_requirement = next(
        row for row in requirements.json() if row["capability"] == "captioning"
    )
    assert {"quality_score", "factuality_score", "latency_ms_p95", "peak_memory_mb"} <= set(
        caption_requirement["required_metrics"]
    )
    providers_response = await client.get("/api/v1/model-providers")
    assert providers_response.status_code == 200
    providers = providers_response.json()
    stub = next(provider for provider in providers if provider["key"] == "stub-asr")
    assert stub["lifecycle"] == "active"
    assert stub["enabled"] is True
    assert stub["promoted_evaluation_run_id"] is not None

    before = await client.post(
        "/api/v1/routes/simulate",
        json={
            "capability": "asr",
            "context": {"requested_provider_key": "stub-asr"},
            "persist": True,
        },
    )
    assert before.status_code == 200, before.text
    assert before.json()["selected_provider"]["lifecycle"] == "active"
    assert before.json()["decision"]["evaluation_run_id"] is not None
    async with session_factory() as session:
        active_job = Job(
            type=JobType.TRANSCRIBE,
            lane=Lane.CPU,
            status=JobStatus.RUNNING,
            route_decision_ids=[before.json()["decision"]["id"]],
        )
        session.add(active_job)
        await session.commit()
        active_job_id = active_job.id
    blocked_eviction = await client.post(
        f"/api/v1/model-providers/{stub['id']}/evict-cache",
        json={
            "confirmation": "evict-stub-asr-cache",
            "reason": "Operator requested runtime memory release",
        },
    )
    assert blocked_eviction.status_code == 409, blocked_eviction.text
    async with session_factory() as session:
        active_job = await session.get(Job, active_job_id)
        active_job.status = JobStatus.CANCELED
        await session.commit()
    evicted = await client.post(
        f"/api/v1/model-providers/{stub['id']}/evict-cache",
        json={
            "confirmation": "evict-stub-asr-cache",
            "reason": "Operator requested runtime memory release",
        },
    )
    assert evicted.status_code == 200, evicted.text
    assert evicted.json()["scope"] == "runtime_memory"

    candidate = await client.post(
        "/api/v1/model-providers",
        json={
            "key": f"caption-local-{uuid.uuid4().hex[:8]}",
            "name": "Local captioning candidate",
            "deployment": "local",
            "capabilities": ["captioning"],
            "modalities": ["image", "video"],
            "version": "1",
            "source": "custom adapter",
            "license": "internal",
        },
    )
    assert candidate.status_code == 201, candidate.text
    candidate_id = candidate.json()["id"]
    ready = await client.patch(
        f"/api/v1/model-providers/{candidate_id}",
        json={"readiness": "ready", "health": "healthy"},
    )
    assert ready.status_code == 200
    unevaluated = await client.post(
        "/api/v1/routes/simulate",
        json={"capability": "captioning", "context": {}, "persist": True},
    )
    assert unevaluated.json()["selected_provider"] is None
    reasons = unevaluated.json()["decision"]["candidates"][0]["reasons"]
    assert "provider_not_active" in reasons
    assert "no_promoted_passing_evaluation" in reasons

    dataset = await client.post(
        "/api/v1/evaluation-datasets",
        json={
            "key": "caption-regression",
            "version": "1.0",
            "name": "Caption regression fixture",
            "capabilities": ["captioning"],
            "modalities": ["image", "video"],
            "checksum": "dataset-sha",
            "cohorts": {"content_condition": ["studio"]},
            "provenance": {"source": "reviewed test fixture"},
        },
    )
    assert dataset.status_code == 201, dataset.text
    first_run = await _passing_evaluation(
        client,
        candidate_id,
        dataset.json()["id"],
    )
    assert first_run["lineage"]["provider_snapshot"]["version"] == "1"
    promoted = await client.post(
        f"/api/v1/model-providers/{candidate_id}/promote",
        json={"evaluation_run_id": first_run["id"]},
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["enabled"] is True
    assert promoted.json()["lifecycle"] == "active"

    policy = await client.post(
        "/api/v1/routing-policies",
        json={
            "name": "Local evaluated ASR",
            "capability": "captioning",
            "mode": "local_only",
            "preferred_provider_id": candidate_id,
            "constraints": {"max_latency_ms": 1000},
        },
    )
    assert policy.status_code == 201, policy.text
    routed = await client.post(
        "/api/v1/routes/simulate",
        json={
            "capability": "captioning",
            "request_id": "route-test-1",
            "context": {
                "privacy_mode": "local_only",
                "external_processing_allowed": False,
            },
            "persist": True,
        },
    )
    assert routed.status_code == 200, routed.text
    body = routed.json()
    assert body["selected_provider"]["key"] == candidate.json()["key"]
    assert body["decision"]["evaluation_run_id"] == first_run["id"]
    assert body["decision"]["routing_policy_id"] == policy.json()["id"]
    assert len(body["decision"]["context_hash"]) == 64
    deactivated = await client.patch(
        f"/api/v1/routing-policies/{policy.json()['id']}",
        json={"active": False},
    )
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["active"] is False

    second_run = await _passing_evaluation(
        client,
        candidate_id,
        dataset.json()["id"],
        score=0.97,
    )
    comparison = await client.get(
        "/api/v1/evaluation-runs/compare",
        params={"left_id": first_run["id"], "right_id": second_run["id"]},
    )
    assert comparison.status_code == 200, comparison.text
    quality = next(row for row in comparison.json()["metrics"] if row["metric"] == "quality_score")
    assert quality["delta"] == pytest.approx(0.02)
    assert quality["preferred"] == "right"
    promoted_second = await client.post(
        f"/api/v1/model-providers/{candidate_id}/promote",
        json={"evaluation_run_id": second_run["id"]},
    )
    assert promoted_second.json()["promoted_evaluation_run_id"] == second_run["id"]
    rolled_back = await client.post(
        f"/api/v1/model-providers/{candidate_id}/rollback",
        json={
            "evaluation_run_id": first_run["id"],
            "reason": "The newer evaluation regressed a priority cohort",
        },
    )
    assert rolled_back.json()["promoted_evaluation_run_id"] == first_run["id"]

    async with session_factory() as session:
        decision = await session.scalar(
            sa.select(RouteDecision).where(RouteDecision.request_id == "route-test-1")
        )
        provider = await session.get(ModelProvider, uuid.UUID(candidate_id))
        for attempt in range(3):
            await provider_routing.record_usage(
                session,
                decision=decision,
                provider=provider,
                attempt=attempt + 1,
                units=1,
                latency_ms=50,
                success=False,
                error_code=f"failure_{attempt}",
            )
        assert provider.health == "circuit_open"
        assert provider.circuit_open_until is not None

    blocked = await client.post(
        "/api/v1/routes/simulate",
        json={"capability": "captioning", "context": {}, "persist": True},
    )
    assert blocked.status_code == 200
    assert blocked.json()["selected_provider"] is None
    candidate = next(
        item
        for item in blocked.json()["decision"]["candidates"]
        if item["provider_key"] == candidate.json()["key"]
    )
    assert "circuit_open" in candidate["reasons"]
    generic_deprecation = await client.patch(
        f"/api/v1/model-providers/{candidate_id}",
        json={"lifecycle": "deprecated"},
    )
    assert generic_deprecation.status_code == 409
    deprecated = await client.post(
        f"/api/v1/model-providers/{candidate_id}/lifecycle",
        json={
            "lifecycle": "deprecated",
            "reason": "Provider version was superseded after rollback validation",
        },
    )
    assert deprecated.status_code == 200, deprecated.text
    assert deprecated.json()["lifecycle"] == "deprecated"
    assert deprecated.json()["enabled"] is False
    async with session_factory() as session:
        actions = set(
            (
                await session.execute(
                    sa.select(AuditEvent.action).where(AuditEvent.entity_type == "model_provider")
                )
            ).scalars()
        )
        assert {
            "model_provider_cache_evicted",
            "model_provider_rolled_back",
            "model_provider_deprecated",
        } <= actions


async def test_failed_evaluation_cannot_enable_hosted_provider(api):
    client = api
    provider = await client.post(
        "/api/v1/model-providers",
        json={
            "key": f"hosted-asr-{uuid.uuid4().hex[:8]}",
            "name": "Hosted ASR candidate",
            "deployment": "hosted",
            "capabilities": ["asr"],
            "modalities": ["audio"],
            "version": "2026-07",
            "source": "https://provider.example/model-card",
            "license": "commercial",
            "data_locations": ["us"],
            "cost_per_unit": 0.01,
        },
    )
    assert provider.status_code == 201, provider.text
    dataset = await client.post(
        "/api/v1/evaluation-datasets",
        json={
            "key": f"hosted-eval-{uuid.uuid4().hex[:8]}",
            "version": "1",
            "name": "Hosted comparison",
            "capabilities": ["asr"],
        },
    )
    run = await client.post(
        "/api/v1/evaluation-runs",
        json={
            "provider_id": provider.json()["id"],
            "dataset_id": dataset.json()["id"],
            "capability": "asr",
            "thresholds": {"wer": {"max": 0.1}},
        },
    )
    finalized = await client.post(
        f"/api/v1/evaluation-runs/{run.json()['id']}/finalize",
        json={"metrics": {"wer": 0.4}},
    )
    assert finalized.json()["status"] == "failed"
    assert finalized.json()["evidence_status"] == "incomplete"
    assert any("latency_ms_p95" in failure for failure in finalized.json()["evidence_failures"])
    promotion = await client.post(
        f"/api/v1/model-providers/{provider.json()['id']}/promote",
        json={"evaluation_run_id": run.json()["id"]},
    )
    assert promotion.status_code == 409
    patch_bypass = await client.patch(
        f"/api/v1/model-providers/{provider.json()['id']}",
        json={"enabled": True},
    )
    assert patch_bypass.status_code == 409


def test_replacement_evidence_profile_requires_complete_evaluation_package():
    dataset = EvaluationDataset(
        key="replacement-risk",
        version="1",
        name="Replacement risk suite",
        capabilities=["replacement"],
        modalities=["image", "video"],
        checksum="sha256:test",
        cohorts={
            "content_condition": ["studio", "low_light"],
            "evaluation_cohort": ["baseline", "priority"],
        },
        created_by="admin@studio.test",
    )
    required_metrics = {
        "generation_quality": 0.95,
        "identity_fidelity": 0.96,
        "temporal_consistency": 0.94,
        "safety_pass_rate": 1.0,
        "latency_ms_p95": 1200,
        "peak_memory_mb": 4096,
    }
    thresholds = {
        metric: {"max": value + 1}
        if metric in {"latency_ms_p95", "peak_memory_mb"}
        else {"min": value - 0.1}
        for metric, value in required_metrics.items()
    }
    cohorts = {
        dimension: {value: {"generation_quality": 0.93} for value in dataset.cohorts[dimension]}
        for dimension in ("content_condition", "evaluation_cohort")
    }
    calibration = {
        "method": "isotonic",
        "operating_threshold": 0.84,
        "validation_samples": 1000,
        "false_accept_rate": 0.001,
        "false_reject_rate": 0.02,
        "expected_calibration_error": 0.01,
    }
    adversarial = [
        {
            "category": category,
            "suite": "replacement-risk-suite",
            "version": "1",
            "samples": 50,
            "passed": True,
        }
        for category in ("bias", "false_match", "spoofing", "safety", "adversarial")
    ]
    rubric = {
        "reviewers": 3,
        "dimensions": {
            "identity_fidelity": 4.8,
            "temporal_coherence": 4.6,
            "artifacts": 4.5,
            "disclosure": 5.0,
            "safety": 5.0,
        },
    }
    failures, warnings = provider_routing.validate_evaluation_evidence(
        capability="replacement",
        dataset=dataset,
        metrics=required_metrics,
        thresholds=thresholds,
        cohort_metrics=cohorts,
        calibration=calibration,
        adversarial_tests=adversarial,
        human_rubric=rubric,
    )
    assert failures == []
    assert warnings == ["dataset has no linked ground-truth asset"]

    failures, _ = provider_routing.validate_evaluation_evidence(
        capability="replacement",
        dataset=dataset,
        metrics=required_metrics,
        thresholds=thresholds,
        cohort_metrics={"content_condition": cohorts["content_condition"]},
        calibration={},
        adversarial_tests=adversarial[1:],
        human_rubric={"reviewers": 1, "dimensions": {}},
    )
    assert "results lack required cohort dimension evaluation_cohort" in failures
    assert "calibration method is required" in failures
    assert "adversarial evidence lacks required category bias" in failures
    assert "human rubric requires at least 2 reviewers" in failures


async def test_provider_rate_budget_circuit_and_manual_reset_are_enforced(
    api,
    session_factory,
):
    client = api
    providers = (await client.get("/api/v1/model-providers")).json()
    provider_body = next(row for row in providers if row["key"] == "stub-asr")
    provider_id = uuid.UUID(provider_body["id"])
    configured = await client.patch(
        f"/api/v1/model-providers/{provider_id}",
        json={
            "cost_per_unit": 0.6,
            "operational_limits": {
                "max_attempts": 4,
                "retry_base_seconds": 5,
                "retry_max_seconds": 20,
                "retryable_error_codes": ["provider_rate_limited"],
                "circuit_failure_threshold": 1,
                "circuit_open_seconds": 30,
                "rate_limit_requests": 1,
                "rate_limit_window_seconds": 3600,
                "daily_budget": 0.5,
                "monthly_budget": 1.0,
            },
        },
    )
    assert configured.status_code == 200, configured.text
    assert configured.json()["operational_limits"]["max_attempts"] == 4

    async with session_factory() as session:
        first, selected = await provider_routing.simulate_route(
            session,
            capability="asr",
            project_id=None,
            context={"requested_provider_key": "stub-asr", "expected_units": 0},
            request_id="resilience-consumed-route",
            persist=True,
            consume=True,
        )
        assert selected is not None and selected.id == provider_id

    async with session_factory() as session:
        rate_decision, _ = await provider_routing.simulate_route(
            session,
            capability="asr",
            project_id=None,
            context={"requested_provider_key": "stub-asr", "expected_units": 0},
            persist=False,
        )
        stub_candidate = next(
            row for row in rate_decision.candidates if row["provider_key"] == "stub-asr"
        )
        assert "rate_limit_exceeded" in stub_candidate["reasons"]
        assert stub_candidate["operational_usage"]["reserved_requests_in_window"] == 1

        provider = await session.get(ModelProvider, provider_id)
        await provider_routing.record_usage(
            session,
            decision=first,
            provider=provider,
            attempt=1,
            units=1,
            latency_ms=25,
            success=False,
            error_code="provider_rate_limited",
        )
        assert provider.health == "circuit_open"

    async with session_factory() as session:
        blocked, _ = await provider_routing.simulate_route(
            session,
            capability="asr",
            project_id=None,
            context={"requested_provider_key": "stub-asr", "expected_units": 1},
            persist=False,
        )
        stub_candidate = next(
            row for row in blocked.candidates if row["provider_key"] == "stub-asr"
        )
        assert {
            "circuit_open",
            "rate_limit_exceeded",
            "daily_budget_exceeded",
        } <= set(stub_candidate["reasons"])

    reset = await client.post(
        f"/api/v1/model-providers/{provider_id}/reset-circuit",
        json={"reason": "Provider incident was reviewed and service recovered"},
    )
    assert reset.status_code == 200, reset.text
    assert reset.json()["health"] == "healthy"
    assert reset.json()["consecutive_failures"] == 0
    assert reset.json()["circuit_open_until"] is None


async def test_expired_circuit_allows_one_half_open_probe(api, session_factory):
    del api
    async with session_factory() as session:
        provider = await session.scalar(
            sa.select(ModelProvider).where(ModelProvider.key == "stub-asr")
        )
        provider.health = "circuit_open"
        provider.circuit_open_until = datetime.now(UTC) - timedelta(seconds=1)
        provider.operational_limits = {
            **provider_routing.DEFAULT_OPERATIONAL_LIMITS,
            "rate_limit_requests": None,
            "daily_budget": None,
            "monthly_budget": None,
        }
        await session.commit()

        probe, selected = await provider_routing.simulate_route(
            session,
            capability="asr",
            project_id=None,
            context={"requested_provider_key": "stub-asr"},
            request_id="half-open-probe",
            persist=True,
            consume=True,
        )
        assert selected is not None and selected.id == provider.id
        await session.refresh(provider)
        assert provider.health == "half_open"

    async with session_factory() as session:
        blocked, _ = await provider_routing.simulate_route(
            session,
            capability="asr",
            project_id=None,
            context={"requested_provider_key": "stub-asr"},
            persist=False,
        )
        stub_candidate = next(
            row for row in blocked.candidates if row["provider_key"] == "stub-asr"
        )
        assert "provider_unavailable" in stub_candidate["reasons"]

        provider = await session.get(ModelProvider, selected.id)
        await provider_routing.record_usage(
            session,
            decision=probe,
            provider=provider,
            attempt=1,
            units=0,
            latency_ms=10,
            success=True,
        )
        assert provider.health == "healthy"
        assert provider.circuit_open_until is None


async def test_routing_policy_rejects_invalid_operational_constraints(api):
    response = await api.post(
        "/api/v1/routing-policies",
        json={
            "name": "invalid operations",
            "capability": "asr",
            "mode": "preferred",
            "constraints": {
                "rate_limit_requests": 0,
                "daily_budget": -1,
                "allowed_data_locations": ["us-east", ""],
            },
        },
    )
    assert response.status_code == 422
