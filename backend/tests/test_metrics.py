import uuid
from datetime import UTC, datetime, timedelta

import httpx
import sqlalchemy as sa

from studio.db.models import (
    Job,
    JobStatus,
    JobType,
    Lane,
    ModelProvider,
    ProviderUsage,
    RouteDecision,
)
from studio.services import runtime_telemetry
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


async def test_prometheus_metrics_expose_durable_queue_health(
    session_factory,
    monkeypatch,
):
    now = datetime.now(UTC)
    async with session_factory() as session:
        session.add_all(
            [
                Job(
                    type=JobType.INGEST,
                    status=JobStatus.SUCCEEDED,
                    lane=Lane.CPU,
                    queued_at=now - timedelta(minutes=3),
                    available_at=now - timedelta(minutes=3),
                    started_at=now - timedelta(minutes=2),
                    heartbeat_at=now - timedelta(minutes=1),
                    finished_at=now - timedelta(seconds=30),
                    attempts=2,
                ),
                Job(
                    type=JobType.TRANSCRIBE,
                    status=JobStatus.FAILED,
                    lane=Lane.GPU,
                    queued_at=now - timedelta(minutes=4),
                    available_at=now - timedelta(minutes=4),
                    started_at=now - timedelta(minutes=3),
                    heartbeat_at=now - timedelta(minutes=2),
                    finished_at=now - timedelta(minutes=1),
                    attempts=1,
                ),
                Job(
                    type=JobType.INGEST,
                    status=JobStatus.QUEUED,
                    lane=Lane.CPU,
                    queued_at=now - timedelta(minutes=5),
                    available_at=now - timedelta(minutes=5),
                ),
                Job(
                    type=JobType.TRANSCRIBE,
                    status=JobStatus.RUNNING,
                    lane=Lane.GPU,
                    queued_at=now - timedelta(minutes=4),
                    available_at=now - timedelta(minutes=4),
                    started_at=now - timedelta(minutes=3),
                    heartbeat_at=now - timedelta(minutes=2),
                    attempts=1,
                ),
            ]
        )
        await session.commit()

    application = make_test_app()
    async with application.router.lifespan_context(application):
        monkeypatch.setattr(
            runtime_telemetry,
            "gpu_snapshot",
            lambda: runtime_telemetry.GpuSnapshot(
                collector_available=True,
                devices=(
                    runtime_telemetry.GpuDevice(
                        index=0,
                        uuid="GPU-test",
                        name="Test GPU",
                        utilization_ratio=0.42,
                        memory_used_bytes=2 * 1024**3,
                        memory_total_bytes=8 * 1024**3,
                        temperature_celsius=63,
                    ),
                ),
            ),
        )
        cached_engine = application.state.engines.get("faster-whisper")
        cached_engine._model = object()
        cached_engine._model_size = "small"
        async with application.state.session_factory() as session:
            provider = await session.scalar(
                sa.select(ModelProvider).where(
                    ModelProvider.key == "faster-whisper"
                )
            )
            route = RouteDecision(
                request_id=f"metrics-{uuid.uuid4()}",
                context_hash="a" * 64,
                capability="asr",
                selected_provider_id=provider.id,
                evaluation_run_id=provider.promoted_evaluation_run_id,
                mode="preferred",
                candidates=[],
                reasons=[],
                context={},
            )
            session.add(route)
            await session.flush()
            session.add(
                ProviderUsage(
                    route_decision_id=route.id,
                    provider_id=provider.id,
                    capability="asr",
                    attempt=1,
                    units=1,
                    cost=0,
                    latency_ms=1500,
                    success=True,
                )
            )
            await session.commit()
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            response = await client.get("/api/v1/metrics")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith(
        "text/plain; version=0.0.4"
    )
    body = response.text
    assert 'studio_jobs{lane="cpu",status="queued"} 1' in body
    assert 'studio_jobs{lane="gpu",status="running"} 1' in body
    assert "studio_job_failure_ratio 0.5" in body
    assert "studio_job_throughput_per_minute 0.033333" in body
    assert 'studio_job_retry_outcomes{status="succeeded"} 1' in body
    assert "studio_job_queue_latency_seconds" in body
    assert "studio_job_oldest_seconds" in body
    assert "studio_api_requests_total" in body
    assert "studio_gpu_collector_available 1" in body
    assert (
        'studio_gpu_utilization_ratio{gpu="0",gpu_name="Test GPU",uuid="GPU-test"} 0.42'
        in body
    )
    assert (
        'studio_model_cache_loaded{engine="faster-whisper",identity="small",'
        'policy="lazy",task="asr"} 1'
        in body
    )
    assert (
        'studio_provider_inference_latency_seconds{capability="asr",'
        'provider="faster-whisper",statistic="p95"} 1.5'
        in body
    )
