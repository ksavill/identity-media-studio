# Identity Media Studio Python SDK

The supported synchronous and asynchronous Python client for the versioned Identity
Media Studio REST API. It preserves bearer authentication, bounded error messages,
request IDs, and durable idempotency keys for mutations.

```python
from identity_media_studio import StudioClient

with StudioClient("https://studio.example", token) as studio:
    projects = studio.list_projects()
    run = studio.run_workflow_recipe(
        "recipe-uuid",
        target_media_id="media-uuid",
        idempotency_key="daily-archive-2026-07-24",
    )
```

Use `AsyncStudioClient` in async applications. Grant the token only the scopes required
by the methods you call. Supply a stable idempotency key when retrying a logical
mutation across process restarts.
