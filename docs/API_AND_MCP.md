# API and MCP

Studio exposes the same local workspace through REST, MCP, the CLI, and the SDKs. Media
and identity operations run directly under the authenticated local principal.

## REST

The API is served below `/api/v1`. Major resource families include:

- projects, templates, workflow recipes, capture sessions, and media uploads;
- media details, assets, processing jobs, segments, captions, and translations;
- identities, observations, references, assertions, corrections, speakers, and voices;
- search, semantic indexing, similarity results, feedback, and collections;
- photo analysis, video tracks, redactions, appearance reports, and appearance reels;
- edit projects, timeline revisions, interchange, renders, and render batches;
- dubbing, voice lab, voice training, model comparison, and face replacement;
- external review links, notifications, storage, operations, providers, and evaluations;
- developer tokens, service accounts, webhooks, audit events, and system settings.

OpenAPI remains the authoritative request and response contract:

```text
GET /openapi.json
GET /docs
```

### RVC model export

Ready native or legacy-compatible RVC profiles can be exported as portable,
checksum-verified bundles:

```http
GET /api/v1/voice-profiles/{profile_id}/export
```

The archive contains the exact `.pth` weight, its optional `.index`, a compatibility
manifest, and SHA-256 checksums. It excludes training and reference recordings as well
as server storage paths. See [RVC_MODEL_EXPORT.md](RVC_MODEL_EXPORT.md) for the bundle
contract and re-import instructions.

### Direct job execution

Processing endpoints validate technical prerequisites, create a durable job, and return
its current state. A queued job is not evidence that it succeeded; clients should poll
the returned job or subscribe to the event stream.

Representative calls:

```http
POST /api/v1/media/{media_id}/process
POST /api/v1/dubbing-renders/{render_id}/execute
POST /api/v1/face-replacements/{request_id}/execute
POST /api/v1/edit-sequences/{sequence_id}/render
GET  /api/v1/jobs/{job_id}
```

Request creation and execution may be separate when the intermediate object freezes
inputs for reproducibility. Both steps return without a separate workflow.

### Search

`GET /api/v1/search/v2` returns ranked projects, media, transcript evidence, identities,
appearances, allow-listed metadata, current captions, and technical provenance.
Supported filters include project, result kind, media kind, modality, model, confidence,
duration, identity scope, and date bounds. Results use query-bound cursors.

Semantic indexing is explicit:

```http
POST /api/v1/search/v2/semantic-index
```

Hybrid retrieval combines lexical and evaluated embedding signals while enforcing
identity visibility. Search feedback tokens are actor-bound, expiring, and
tamper-evident.

### Editorial review

Review threads, annotations, comments, mentions, and identity assertions are ordinary
editorial records. They communicate human findings and support correction workflows.
They do not gate processing jobs.

### Developer tokens

Personal and service-account tokens are created through `/api/v1/developer`. Secrets are
shown once and stored only as digests. Available scopes are:

```text
projects:read       projects:write
media:read          media:write
processing:write    rendering:write
identities:read     identities:review     identities:admin
audit:read          audit:admin
storage:read        storage:admin
models:read         models:admin
automation:read     automation:write
```

Use the narrowest set required for the client. Token revocation is immediate.

### Idempotency

Mutating REST calls that advertise idempotency accept:

```http
Idempotency-Key: <stable caller-generated value>
```

Replaying the same key and input returns the original result. Reusing a key with
different input returns a conflict.

## MCP

MCP is served at `/mcp` over JSON-RPC. It supports initialization, tool discovery, and
tool calls using the same bearer tokens and scopes as REST.

The current bounded tool surface includes:

- `list_projects`, `get_project`, `create_project`, `update_project`,
  `delete_project`;
- `search_studio`;
- `list_jobs`, `get_job_status`, `queue_media_process`;
- `list_identities`, `list_identity_observations`,
  `review_identity_observation`.

Read tools declare read-only annotations. Mutating tools require an exact confirmation
string and an idempotency key where defined. MCP results never include bearer secrets,
raw embeddings, private query material, or local filesystem paths.

Example initialization:

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "initialize",
  "params": {
    "protocolVersion": "2025-06-18",
    "capabilities": {}
  }
}
```

Example direct processing call:

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "method": "tools/call",
  "params": {
    "name": "queue_media_process",
    "arguments": {
      "media_id": "00000000-0000-0000-0000-000000000000",
      "preset": "transcribe",
      "parameters": {"engine": "stub-asr"},
      "confirmation": "queue-processing",
      "idempotency_key": "example-process-0001"
    }
  }
}
```

## SDK and CLI

The Python and TypeScript SDKs wrap the REST surface. The CLI uses the same bearer-token
contract and emits safe errors without exposing credentials. See [SDK.md](SDK.md) for
package examples.
