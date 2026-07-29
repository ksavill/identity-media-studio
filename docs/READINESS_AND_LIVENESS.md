# Readiness and liveness

Identity Media Studio separates process health from the ability to accept new work.

## Endpoints

`GET /api/v1/health/live` is a liveness probe. It returns the application version, event
loop lag, and database pool occupancy, but it does not fail because an external
dependency is temporarily unavailable.

`GET /api/v1/health/ready` is a readiness probe. It returns:

- `200` with `status: ready` when required dependencies are available;
- `503` with `status: not_ready` when at least one required dependency fails;
- per-dependency status and probe latency;
- every registered engine's stable ID, capability, and ready/unavailable state;
- a capability map indicating whether at least one registered implementation is ready.

No authentication is required so container and cluster orchestrators can probe a private
service endpoint. The response omits credentials, setup guidance, paths, exception text,
provider quotas, and other sensitive configuration.

## Required dependency checks

- Database: executes a real query and resolves encrypted/configured provider settings.
- Storage: local mode validates its store, temporary, and quarantine roots; S3 mode
  validates its work cache and calls `HeadBucket`.
- Media runtime: verifies configured FFmpeg and FFprobe executables are discoverable.

Registered model engines are independently inspected using the same provider-neutral
status contract used by routing. Their absence is reported but does not make the API
unready, because deployments may intentionally enable only a subset of capabilities.
Actual processing continues to fail closed when no evaluated eligible provider can serve
the requested capability.

## Orchestration

Use liveness for process restart decisions and readiness for service traffic/startup
gating. The supplied Compose profile checks readiness every 15 seconds and waits for API
readiness before starting the worker. In a clustered deployment, keep these probes on a
private management network.
