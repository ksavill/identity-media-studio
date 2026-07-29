# SDKs

Studio ships Python and TypeScript clients for the local REST API.

Both clients support:

- bearer-token authentication;
- projects, media, uploads, processing, and jobs;
- identities, observations, references, and editorial review;
- search and pagination;
- voice, dubbing, editor, render, and provider resources exposed by the generated
  client surface;
- stable idempotency keys for supported mutations;
- typed API errors without leaking credentials.

Python:

```python
from identity_media_studio import StudioClient

client = StudioClient(
    base_url="http://localhost:8100",
    token="studio_pat_...",
)

projects = client.list_projects()
```

TypeScript:

```ts
import { StudioClient } from "@identity-media-studio/sdk";

const client = new StudioClient({
  baseUrl: "http://localhost:8100",
  token: "studio_pat_...",
});

const projects = await client.listProjects();
```

Use a developer token containing only the scopes needed by the client. Token secrets are
shown once and should be loaded from the environment or a secret store.
