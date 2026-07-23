# API and MCP access

Administrators manage integrations from **Administration → Developer & API**.

## REST schema

- Interactive OpenAPI UI: `/docs`
- Complete OpenAPI 3 schema: `/openapi.json`
- Versioned REST base: `/api/v1`

The schema can be opened or downloaded directly from the Developer & API page.

## API tokens

Create a named token in the UI and copy the secret immediately. Studio stores only its
SHA-256 digest, so the secret cannot be recovered later. Tokens can be revoked at any time
and their last-used time is shown in the UI.

Tokens support these scopes:

- `projects:read` — inspect projects and project resources.
- `projects:write` — create and update project resources.
- `processing:write` — queue processing jobs.

They deliberately cannot manage users, provider credentials, engine settings, or other
tokens. REST clients send `Authorization: Bearer <token>`.

## MCP

Studio exposes a stateless MCP Streamable HTTP endpoint at `/mcp`. Use a Studio API token
as its bearer credential. A typical client entry is:

```json
{
  "mcpServers": {
    "studio": {
      "url": "http://localhost:8100/mcp",
      "headers": {
        "Authorization": "Bearer <STUDIO_API_TOKEN>"
      }
    }
  }
}
```

The server exposes `list_projects`, `get_project`, `create_project`, `update_project`, and
`delete_project`. Deletion requires the agent to provide the project's current name as a
second confirmation argument. Scope failures and validation errors are returned as MCP
tool errors rather than silent partial operations.

## Processing provider defaults

**Administration → System settings → Processing defaults** controls the live job path:

- Transcription chooses local faster-whisper or the OpenAI transcription API.
- Diarization chooses local pyannote or OpenAI's fused diarize-and-transcribe API.

The fused OpenAI path applies when the project's pipeline includes transcription. A
diarization-only pipeline remains local because the OpenAI provider returns diarization
and transcription together.
