"""Prometheus-compatible API, queue, worker, and dependency metrics."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from studio.api.observability import api_metrics
from studio.core.config import get_settings
from studio.db.models import Job, JobStatus, ModelProvider, ProviderUsage
from studio.services import runtime_telemetry, security_events


def _labels(**values: str) -> str:
    escaped = [
        f'{key}="{value.replace(chr(92), chr(92) * 2).replace(chr(34), chr(92) + chr(34))}"'
        for key, value in sorted(values.items())
    ]
    return "{" + ",".join(escaped) + "}"


def _metric(
    lines: list[str],
    name: str,
    value: int | float,
    **labels: str,
) -> None:
    suffix = _labels(**labels) if labels else ""
    lines.append(f"{name}{suffix} {value}")


async def render_prometheus_metrics(application) -> str:
    lines = [
        "# HELP studio_api_requests_total API responses observed by this process.",
        "# TYPE studio_api_requests_total counter",
        "# HELP studio_api_request_duration_seconds API response duration by method and status class.",
        "# TYPE studio_api_request_duration_seconds summary",
    ]
    for method, status_class, count, duration in api_metrics.snapshot():
        labels = {"method": method, "status_class": status_class}
        _metric(lines, "studio_api_requests_total", count, **labels)
        _metric(lines, "studio_api_request_duration_seconds_count", count, **labels)
        _metric(
            lines,
            "studio_api_request_duration_seconds_sum",
            round(duration, 6),
            **labels,
        )

    pool = application.state.db_engine.sync_engine.pool
    lines.extend(
        [
            "# HELP studio_event_loop_lag_seconds Latest API event-loop scheduling lag.",
            "# TYPE studio_event_loop_lag_seconds gauge",
        ]
    )
    _metric(
        lines,
        "studio_event_loop_lag_seconds",
        round(application.state.event_loop_monitor.latest_ms / 1000, 6),
    )
    lines.extend(
        [
            "# HELP studio_db_pool_connections Database pool occupancy and capacity.",
            "# TYPE studio_db_pool_connections gauge",
        ]
    )
    _metric(
        lines,
        "studio_db_pool_connections",
        pool.checkedout(),
        state="checked_out",
    )
    _metric(
        lines,
        "studio_db_pool_connections",
        pool.size() + pool._max_overflow,
        state="capacity",
    )

    now = datetime.now(UTC)
    hour_ago = now - timedelta(hours=1)
    async with application.state.session_factory() as session:
        status_rows = (
            await session.execute(
                sa.select(
                    Job.status,
                    Job.lane,
                    sa.func.count(Job.id),
                ).group_by(Job.status, Job.lane)
            )
        ).all()
        queued_at = await session.scalar(
            sa.select(sa.func.min(Job.queued_at)).where(
                Job.status == JobStatus.QUEUED
            )
        )
        heartbeat_at = await session.scalar(
            sa.select(sa.func.min(Job.heartbeat_at)).where(
                Job.status == JobStatus.RUNNING
            )
        )
        latency_rows = (
            await session.execute(
                sa.select(
                    Job.lane,
                    sa.func.avg(
                        sa.extract("epoch", Job.started_at - Job.queued_at)
                    ),
                )
                .where(
                    Job.started_at.is_not(None),
                    Job.started_at >= hour_ago,
                )
                .group_by(Job.lane)
            )
        ).all()
        recent_outcomes = (
            await session.execute(
                sa.select(Job.status, sa.func.count(Job.id))
                .where(
                    Job.finished_at.is_not(None),
                    Job.finished_at >= hour_ago,
                )
                .group_by(Job.status)
            )
        ).all()
        retry_rows = (
            await session.execute(
                sa.select(Job.status, sa.func.count(Job.id))
                .where(Job.attempts > 1)
                .group_by(Job.status)
            )
        ).all()
        inference_rows = (
            await session.execute(
                sa.select(
                    ModelProvider.key,
                    ProviderUsage.capability,
                    sa.func.count(ProviderUsage.id),
                    sa.func.avg(ProviderUsage.latency_ms),
                    sa.func.percentile_cont(0.95).within_group(
                        ProviderUsage.latency_ms
                    ),
                )
                .join(
                    ModelProvider,
                    ModelProvider.id == ProviderUsage.provider_id,
                )
                .where(
                    ProviderUsage.created_at >= hour_ago,
                    ProviderUsage.latency_ms.is_not(None),
                )
                .group_by(ModelProvider.key, ProviderUsage.capability)
            )
        ).all()

    lines.extend(
        [
            "# HELP studio_jobs Current durable jobs by status and lane.",
            "# TYPE studio_jobs gauge",
        ]
    )
    for status, lane, count in status_rows:
        _metric(
            lines,
            "studio_jobs",
            int(count),
            status=status.value,
            lane=lane.value,
        )
    lines.extend(
        [
            "# HELP studio_job_oldest_seconds Age of the oldest queued job or running heartbeat.",
            "# TYPE studio_job_oldest_seconds gauge",
        ]
    )
    _metric(
        lines,
        "studio_job_oldest_seconds",
        max(0.0, (now - queued_at).total_seconds()) if queued_at else 0,
        state="queued",
    )
    _metric(
        lines,
        "studio_job_oldest_seconds",
        max(0.0, (now - heartbeat_at).total_seconds()) if heartbeat_at else 0,
        state="running_heartbeat",
    )
    lines.extend(
        [
            "# HELP studio_job_queue_latency_seconds Mean start latency for jobs started in the last hour.",
            "# TYPE studio_job_queue_latency_seconds gauge",
        ]
    )
    for lane, latency in latency_rows:
        _metric(
            lines,
            "studio_job_queue_latency_seconds",
            round(float(latency or 0), 6),
            lane=lane.value,
        )

    outcome_counts = {status.value: int(count) for status, count in recent_outcomes}
    finished = sum(outcome_counts.values())
    failed = outcome_counts.get(JobStatus.FAILED.value, 0)
    lines.extend(
        [
            "# HELP studio_job_outcomes_last_hour Jobs finished in the last hour.",
            "# TYPE studio_job_outcomes_last_hour gauge",
        ]
    )
    for status, count in sorted(outcome_counts.items()):
        _metric(lines, "studio_job_outcomes_last_hour", count, status=status)
    lines.extend(
        [
            "# HELP studio_job_throughput_per_minute Finished job throughput over the last hour.",
            "# TYPE studio_job_throughput_per_minute gauge",
        ]
    )
    _metric(lines, "studio_job_throughput_per_minute", round(finished / 60, 6))
    lines.extend(
        [
            "# HELP studio_job_failure_ratio Failure ratio among jobs finished in the last hour.",
            "# TYPE studio_job_failure_ratio gauge",
        ]
    )
    _metric(
        lines,
        "studio_job_failure_ratio",
        round(failed / finished, 6) if finished else 0,
    )
    lines.extend(
        [
            "# HELP studio_job_retry_outcomes Durable jobs requiring more than one attempt.",
            "# TYPE studio_job_retry_outcomes gauge",
        ]
    )
    for status, count in retry_rows:
        _metric(
            lines,
            "studio_job_retry_outcomes",
            int(count),
            status=status.value,
        )
    lines.extend(
        [
            "# HELP studio_provider_inference_latency_seconds Provider inference latency over the last hour.",
            "# TYPE studio_provider_inference_latency_seconds gauge",
            "# HELP studio_provider_inference_latency_samples Provider inference samples over the last hour.",
            "# TYPE studio_provider_inference_latency_samples gauge",
        ]
    )
    for provider, capability, samples, average_ms, p95_ms in inference_rows:
        labels = {"provider": provider, "capability": capability}
        _metric(
            lines,
            "studio_provider_inference_latency_seconds",
            round(float(average_ms or 0) / 1000, 6),
            statistic="average",
            **labels,
        )
        _metric(
            lines,
            "studio_provider_inference_latency_seconds",
            round(float(p95_ms or 0) / 1000, 6),
            statistic="p95",
            **labels,
        )
        _metric(
            lines,
            "studio_provider_inference_latency_samples",
            int(samples),
            **labels,
        )

    gpu = await asyncio.to_thread(runtime_telemetry.gpu_snapshot)
    lines.extend(
        [
            "# HELP studio_gpu_collector_available Whether nvidia-smi GPU telemetry was collected.",
            "# TYPE studio_gpu_collector_available gauge",
            "# HELP studio_gpu_utilization_ratio Current NVIDIA GPU utilization ratio.",
            "# TYPE studio_gpu_utilization_ratio gauge",
            "# HELP studio_gpu_memory_bytes Current NVIDIA GPU memory use and capacity.",
            "# TYPE studio_gpu_memory_bytes gauge",
            "# HELP studio_gpu_temperature_celsius Current NVIDIA GPU temperature.",
            "# TYPE studio_gpu_temperature_celsius gauge",
        ]
    )
    _metric(
        lines,
        "studio_gpu_collector_available",
        int(gpu.collector_available),
    )
    for device in gpu.devices:
        labels = {
            "gpu": str(device.index),
            "uuid": device.uuid,
            "gpu_name": device.name,
        }
        _metric(
            lines,
            "studio_gpu_utilization_ratio",
            device.utilization_ratio,
            **labels,
        )
        _metric(
            lines,
            "studio_gpu_memory_bytes",
            device.memory_used_bytes,
            state="used",
            **labels,
        )
        _metric(
            lines,
            "studio_gpu_memory_bytes",
            device.memory_total_bytes,
            state="total",
            **labels,
        )
        _metric(
            lines,
            "studio_gpu_temperature_celsius",
            device.temperature_celsius,
            **labels,
        )

    lines.extend(
        [
            "# HELP studio_model_cache_loaded Whether a process-local engine model cache is loaded.",
            "# TYPE studio_model_cache_loaded gauge",
            "# HELP studio_model_cache_entries Current process-local engine model-cache entries.",
            "# TYPE studio_model_cache_entries gauge",
            "# HELP studio_model_cache_capacity Configured process-local engine model-cache capacity.",
            "# TYPE studio_model_cache_capacity gauge",
        ]
    )
    for cache in runtime_telemetry.model_cache_snapshot(application.state.engines):
        labels = {
            "engine": str(cache["engine_id"]),
            "task": str(cache["task"]),
            "policy": str(cache["policy"]),
            "identity": str(cache["identity"] or ""),
        }
        _metric(
            lines,
            "studio_model_cache_loaded",
            int(bool(cache["loaded"])),
            **labels,
        )
        _metric(
            lines,
            "studio_model_cache_entries",
            int(cache["entries"]),
            **labels,
        )
        if cache["capacity"] is not None:
            _metric(
                lines,
                "studio_model_cache_capacity",
                int(cache["capacity"]),
                **labels,
            )
    lines.extend(
        [
            "# HELP studio_operations_snapshot_success Whether the cached operational snapshot succeeded.",
            "# TYPE studio_operations_snapshot_success gauge",
        ]
    )
    try:
        operations = await application.state.operations_status_cache.get(
            application,
            get_settings(),
        )
    except Exception:
        _metric(lines, "studio_operations_snapshot_success", 0)
        return "\n".join(lines) + "\n"

    _metric(lines, "studio_operations_snapshot_success", 1)
    storage = operations["storage"]
    lines.extend(
        [
            "# HELP studio_storage_bytes Current referenced storage by category.",
            "# TYPE studio_storage_bytes gauge",
        ]
    )
    for category, value in (
        ("referenced", storage["physical_referenced_bytes"]),
        ("source", storage["source_bytes"]),
        ("derivative", storage["derivative_bytes"]),
        ("orphan_estimate", storage["orphan_bytes"]),
        ("filesystem_free", storage["filesystem_free_bytes"]),
    ):
        if value is not None:
            _metric(lines, "studio_storage_bytes", value, category=category)
    lines.extend(
        [
            "# HELP studio_storage_growth_bytes Referenced object bytes first seen in a rolling window.",
            "# TYPE studio_storage_growth_bytes gauge",
        ]
    )
    _metric(
        lines,
        "studio_storage_growth_bytes",
        storage["growth_24h_bytes"],
        window="24h",
    )
    _metric(
        lines,
        "studio_storage_growth_bytes",
        storage["growth_7d_bytes"],
        window="7d",
    )
    lines.extend(
        [
            "# HELP studio_storage_objects Current referenced, orphan-estimate, and quarantined object counts.",
            "# TYPE studio_storage_objects gauge",
        ]
    )
    _metric(
        lines,
        "studio_storage_objects",
        storage["physical_referenced_object_count"],
        category="referenced",
    )
    _metric(
        lines,
        "studio_storage_objects",
        storage["orphan_object_count"],
        category="orphan_estimate",
    )
    _metric(
        lines,
        "studio_storage_objects",
        storage["quarantined_object_count"],
        category="quarantined",
    )
    lines.extend(
        [
            "# HELP studio_storage_integrity_assets Referenced assets by integrity status.",
            "# TYPE studio_storage_integrity_assets gauge",
        ]
    )
    for status, count in sorted(storage["integrity"].items()):
        _metric(lines, "studio_storage_integrity_assets", count, status=status)
    if storage["quota_utilization"] is not None:
        lines.extend(
            [
                "# HELP studio_storage_quota_utilization Referenced physical bytes divided by configured quota.",
                "# TYPE studio_storage_quota_utilization gauge",
            ]
        )
        _metric(
            lines,
            "studio_storage_quota_utilization",
            round(storage["quota_utilization"], 6),
        )

    backup = operations["backup"]
    lines.extend(
        [
            "# HELP studio_backup_last_attempt_status Latest coordinated backup outcome.",
            "# TYPE studio_backup_last_attempt_status gauge",
        ]
    )
    _metric(
        lines,
        "studio_backup_last_attempt_status",
        1,
        status=backup["latest_attempt_status"],
    )
    lines.extend(
        [
            "# HELP studio_backup_last_success_age_seconds Age of the latest successful coordinated backup.",
            "# TYPE studio_backup_last_success_age_seconds gauge",
        ]
    )
    if backup["latest_success_age_seconds"] is not None:
        _metric(
            lines,
            "studio_backup_last_success_age_seconds",
            round(backup["latest_success_age_seconds"], 3),
        )
    lines.extend(
        [
            "# HELP studio_engine_capability_available Whether a registered capability has a usable engine.",
            "# TYPE studio_engine_capability_available gauge",
        ]
    )
    engine_tasks = sorted({engine["task"] for engine in operations["engines"]})
    for task in engine_tasks:
        available = any(
            engine["task"] == task and engine["status"] == "ready"
            for engine in operations["engines"]
        )
        _metric(
            lines,
            "studio_engine_capability_available",
            int(available),
            task=task,
        )
    lines.extend(
        [
            "# HELP studio_active_alerts Current derived operational alerts by stable code and severity.",
            "# TYPE studio_active_alerts gauge",
        ]
    )
    for alert in operations["alerts"]:
        _metric(
            lines,
            "studio_active_alerts",
            1,
            code=alert["code"],
            severity=alert["severity"],
        )

    lines.extend(
        [
            "# HELP studio_security_events_last_24h Security-relevant audit events in the last 24h.",
            "# TYPE studio_security_events_last_24h gauge",
            "# HELP studio_security_alerts Active administrative security alerts.",
            "# TYPE studio_security_alerts gauge",
        ]
    )
    try:
        async with application.state.session_factory() as session:
            security = await security_events.review(session)
    except Exception:
        pass
    else:
        for dimension, bucket, count in security_events.metric_counts(security):
            _metric(
                lines,
                "studio_security_events_last_24h",
                count,
                dimension=dimension,
                bucket=bucket,
            )
        for alert in security["alerts"]:
            _metric(lines, "studio_security_alerts", 1, code=alert["code"], severity=alert["severity"])

    lines.extend(
        [
            "# HELP studio_db_monitoring_snapshot_success Whether PostgreSQL monitoring statistics were collected.",
            "# TYPE studio_db_monitoring_snapshot_success gauge",
        ]
    )
    try:
        database = await application.state.database_monitoring_cache.get(application)
    except Exception:
        _metric(lines, "studio_db_monitoring_snapshot_success", 0)
        return "\n".join(lines) + "\n"

    _metric(lines, "studio_db_monitoring_snapshot_success", 1)
    lines.extend(
        [
            "# HELP studio_db_table_estimated_rows PostgreSQL estimated live and dead rows.",
            "# TYPE studio_db_table_estimated_rows gauge",
            "# HELP studio_db_table_dead_tuple_ratio Estimated dead rows divided by live plus dead rows.",
            "# TYPE studio_db_table_dead_tuple_ratio gauge",
            "# HELP studio_db_table_scans_total PostgreSQL table scan counters since statistics reset.",
            "# TYPE studio_db_table_scans_total counter",
        ]
    )
    for table in database["tables"]:
        _metric(
            lines,
            "studio_db_table_estimated_rows",
            table["live_rows"],
            table=table["table"],
            state="live",
        )
        _metric(
            lines,
            "studio_db_table_estimated_rows",
            table["dead_rows"],
            table=table["table"],
            state="dead",
        )
        _metric(
            lines,
            "studio_db_table_dead_tuple_ratio",
            table["dead_tuple_ratio"],
            table=table["table"],
        )
        _metric(
            lines,
            "studio_db_table_scans_total",
            table["sequential_scans"],
            table=table["table"],
            mode="sequential",
        )
        _metric(
            lines,
            "studio_db_table_scans_total",
            table["index_scans"],
            table=table["table"],
            mode="index",
        )
    lines.extend(
        [
            "# HELP studio_db_index_scans_total PostgreSQL index scan counters since statistics reset.",
            "# TYPE studio_db_index_scans_total counter",
            "# HELP studio_db_index_size_bytes Current PostgreSQL index size.",
            "# TYPE studio_db_index_size_bytes gauge",
            "# HELP studio_db_index_valid Whether PostgreSQL reports an index as valid and ready.",
            "# TYPE studio_db_index_valid gauge",
        ]
    )
    for index in database["indexes"]:
        labels = {"table": index["table"], "index": index["index"]}
        _metric(lines, "studio_db_index_scans_total", index["scans"], **labels)
        _metric(lines, "studio_db_index_size_bytes", index["size_bytes"], **labels)
        _metric(
            lines,
            "studio_db_index_valid",
            int(index["valid"] and index["ready"]),
            **labels,
        )
    lines.extend(
        [
            "# HELP studio_db_query_calls_total Calls for top query fingerprints since statistics reset.",
            "# TYPE studio_db_query_calls_total counter",
            "# HELP studio_db_query_exec_seconds_total Execution time for top query fingerprints since statistics reset.",
            "# TYPE studio_db_query_exec_seconds_total counter",
            "# HELP studio_db_query_mean_exec_seconds Mean execution time for top query fingerprints.",
            "# TYPE studio_db_query_mean_exec_seconds gauge",
        ]
    )
    for query in database["queries"]:
        labels = {"query_id": query["query_id"]}
        _metric(lines, "studio_db_query_calls_total", query["calls"], **labels)
        _metric(
            lines,
            "studio_db_query_exec_seconds_total",
            query["total_exec_seconds"],
            **labels,
        )
        _metric(
            lines,
            "studio_db_query_mean_exec_seconds",
            round(query["mean_exec_ms"] / 1000, 9),
            **labels,
        )
    lines.extend(
        [
            "# HELP studio_db_monitoring_issues Current advisory PostgreSQL monitoring issues.",
            "# TYPE studio_db_monitoring_issues gauge",
        ]
    )
    issue_counts: dict[tuple[str, str], int] = {}
    for issue in database["issues"]:
        key = (issue["code"], issue["severity"])
        issue_counts[key] = issue_counts.get(key, 0) + 1
    for (code, severity), count in sorted(issue_counts.items()):
        _metric(
            lines,
            "studio_db_monitoring_issues",
            count,
            code=code,
            severity=severity,
        )
    return "\n".join(lines) + "\n"
