# Identity Media Studio TypeScript SDK

The supported browser/Node.js client for the versioned Identity Media Studio REST API.
It preserves bearer authentication, bounded error messages, request IDs, and durable
idempotency keys for mutations.

```ts
import { IdentityMediaStudioClient } from '@identity-media-studio/sdk'

const studio = new IdentityMediaStudioClient({
  baseUrl: 'https://studio.example',
  token: process.env.STUDIO_API_TOKEN!,
})

const projects = await studio.listProjects()
const run = await studio.runWorkflowRecipe('recipe-uuid', {
  targetMediaId: 'media-uuid',
  idempotencyKey: 'daily-archive-2026-07-24',
})
```

Grant the token only the scopes required by the methods you call. Supply a stable
idempotency key when retrying a logical mutation across process restarts.
