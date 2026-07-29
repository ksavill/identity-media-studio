# Observability

Studio exposes an administrator operations snapshot and Prometheus metrics for:

- queued, running, retried, failed, and stuck jobs;
- worker heartbeat and lane utilization;
- provider readiness, routing failures, rate budgets, and circuit state;
- storage growth, orphan estimates, integrity, reclaim candidates, and free space;
- backup freshness and restore evidence;
- database connections, slow-query summaries, index signals, and migration state;
- notification delivery and webhook retries;
- authentication, quota, emergency, destructive, and access security events.

Metrics and operations responses omit SQL text, query parameters, bearer tokens,
filesystem paths, secrets, media content, transcript text, comments, and identity
evidence.

Health endpoints are intentionally smaller:

```text
GET /healthz   process liveness
GET /readyz    required dependency readiness
GET /metrics   Prometheus exposition
```

Use the operations page for investigation and Prometheus/Grafana for alerting and
history.
