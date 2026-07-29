# Rate limits and processing quotas

Identity Media Studio applies two complementary controls:

1. request limits protect authentication and authenticated API surfaces; and
2. processing quotas bound the durable work a project can submit.

Both controls are enforced in PostgreSQL, so adding API processes does not multiply a
caller's allowance. They are application safeguards, not a substitute for edge
rate-limiting, connection limits, a web application firewall, or upstream denial-of-
service protection.

## Request limits

| Surface | Scope | Default |
| --- | --- | ---: |
| Authenticated API | signed-in user or individual API token | 1,200 / 60 seconds |
| Failed bearer/cookie authentication | direct peer network address | 100 / 15 minutes |
| Sign-in | normalized account | 10 / 15 minutes |
| Sign-in | direct peer network address | 50 / 15 minutes |

The authenticated limit is evaluated after credential verification, so different
personal or service-account tokens have independent scopes. Sign-in consumes both
account and network counters before password verification. A successful sign-in clears
the account counter; the network counter remains in place to constrain distributed
account spraying.

Unknown and invalid account names still run a precomputed scrypt verification. Responses
do not reveal whether an account exists, is disabled, or supplied the wrong password.
Only the first request crossing a sign-in threshold creates an audit event, preventing
an attacker from flooding the audit ledger.

Allowed authenticated responses include:

```text
RateLimit-Limit: 1200
RateLimit-Remaining: 1199
RateLimit-Reset: 1784913600
```

Denied responses use HTTP `429`, include `Retry-After`, and return
`detail.code = "rate_limit_exceeded"`. Limits use deterministic fixed windows rather
than approximate process-local counters.

### Privacy and network topology

Counter keys are namespaced HMAC-SHA-256 digests derived with `STUDIO_SECRET_KEY`.
Studio never writes the raw email, bearer token, or network address to the counter
table. Audit records retain only truncated digests and threshold facts. Rotating the
application secret intentionally creates new counter scopes.

Studio uses the socket peer reported by the ASGI server and does not trust
`X-Forwarded-For`, `Forwarded`, or similar caller-controlled headers. Behind a reverse
proxy, this safely groups traffic under the proxy address unless the deployment
terminates and validates forwarding at its trusted boundary. Apply connection and
request limits at that boundary as the first line of volumetric defense.

Expired fixed-window rows older than 48 hours are deleted at API startup and hourly
thereafter. Cleanup is safe when several API processes run it concurrently.

## Processing quotas

Processing quotas apply to root submissions:

- a new ingest or processing request;
- a workflow step submitted as an independent job; and
- a human-requested retry of a failed job.

Explicit pipeline children and automatic retries of the same durable job are not charged
again. Every root job carries `_submission` metadata identifying that it is a
root, the submitting principal, and the effective limits at submission time. API inputs
cannot request the internal-child exemption.

The defaults are:

| Dimension | Default | Behavior at limit |
| --- | ---: | --- |
| Queued or running roots | 50 per project | `429`, retry after 30 seconds |
| Root submissions | 1,000 per project per UTC day | `429`, retry after UTC reset |

An advisory transaction lock derived from the project ID serializes quota check and
insertion. This prevents concurrent API processes from each observing the same final
slot. Jobs in terminal states release active capacity, while all root submissions remain
part of the UTC-day count.

Administrators can inspect and change overrides in **Project settings → Processing
quotas**, or use:

```text
GET /api/v1/projects/{project_id}/processing-quota
PUT /api/v1/projects/{project_id}/processing-quota
```

Use `null` for an override to inherit the workspace default. The response distinguishes
configured overrides from effective limits and reports current active/daily usage plus
the next UTC reset. Mutations are administrator-only and audited. A denied submission
creates a separate `processing_quota_denied` audit event without payload contents.

## Configuration

```dotenv
STUDIO_API_RATE_LIMIT_REQUESTS=1200
STUDIO_API_RATE_LIMIT_WINDOW_SECONDS=60
STUDIO_AUTH_FAILURE_LIMIT=100
STUDIO_AUTH_FAILURE_WINDOW_SECONDS=900
STUDIO_LOGIN_ACCOUNT_LIMIT=10
STUDIO_LOGIN_NETWORK_LIMIT=50
STUDIO_LOGIN_WINDOW_SECONDS=900
STUDIO_PROCESSING_MAX_ACTIVE_SUBMISSIONS=50
STUDIO_PROCESSING_MAX_DAILY_SUBMISSIONS=1000
```

Configuration bounds reject zero, negative, or unreasonably large values at startup.
Per-project overrides use the same bounds; malformed legacy settings fail safely to the
workspace defaults.

## Deployment and verification

Apply migration `20260724_000048` after `20260724_000047` before starting the new API:

```powershell
cd backend
uv run alembic upgrade head
```

For production verification:

1. make concurrent requests through every API replica and confirm one shared allowance;
2. verify sign-in denial returns the same generic result for known and unknown accounts;
3. fill the final processing slot concurrently and confirm only one root is accepted;
4. confirm a pipeline child does not increment root counts;
5. confirm a manual retry does increment the UTC-day count;
6. inspect audit events and verify no raw account, token, IP address, or job payload is
   present; and
7. verify edge/proxy limits independently of application limits.

PostgreSQL availability is intentionally fail-closed for these checks. If shared
counters or quota locks cannot be evaluated, Studio does not silently fall back to a
per-process allowance.
