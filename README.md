# Identity Media Studio

Identity Media Studio is a local workspace for organizing people and their appearances
across audio, photos, and video. It combines media ingestion, speaker and face analysis,
canonical identities, transcript workflows, voice tools, search, review, and a
frame-native browser editor in one self-hosted application.

## Local operating model

Studio treats operator-provided media, identity references, and requested transformations
as ready for use. Supported workflows execute directly. The application stores technical
lineage, output manifests, editorial review activity, and operational audit events.

This boundary is intentional. Deployment owners remain responsible for deciding what
may be loaded into their local instance.

## Capabilities

Release maturity is tracked separately from runtime dependency readiness. See the
[capability status matrix](docs/CAPABILITY_STATUS.md) for the production, beta, partial,
and unavailable boundaries.

- Upload audio, images, and video into content-addressed local or S3-compatible storage.
- Run diarization, transcription, translation, restoration, loudness, event detection,
  face analysis, video face tracking, and semantic indexing when an evaluated provider
  has been promoted for that deployment.
- Build canonical identities from speaker and visual observations, references,
  corrections, aliases, external IDs, merges, and splits.
- Search projects, media, transcripts, captions, metadata, identities, and appearances.
- Curate voice profiles, train, import, or export portable RVC model bundles, compare voice models, render batches,
  create multilingual dubs, and generate synthetic-audio disclosures.
- Create photo treatments, tracked video redactions, appearance reports and reels, and
  external review links. Face replacement orchestration is present, but no production
  replacement engine is currently registered.
- Edit video on an immutable rational-frame timeline with captions, scopes, effects,
  interchange, technical validation, and signed provenance.
- Record browser capture sessions with resumable uploads and crash recovery.
- Operate through the React application, REST API, MCP endpoint, CLI, and SDKs.

Editorial review remains available for assignments, comments, annotations, identity
confirmation, corrections, and quality checks. Review state describes work performed;
it does not block processing.

## Quick start

### Prerequisites

- Docker with Docker Compose
- 32 GiB available to Docker for the default bounded API, worker, database, and scanner stack
- An NVIDIA GPU available to Docker for the complete local ML and RVC stack
- A Hugging Face token for optional local pyannote diarization
- An OpenAI API key only for optional OpenAI workflows

For pyannote, accept the model terms once for
[speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1)
and [segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0).

### Start Studio

```powershell
Copy-Item .env.example .env
# Compose refuses to start until these two blank values are replaced.
# Generate STUDIO_SECRET_KEY with:
python -c "import secrets; print(secrets.token_urlsafe(48))"
# Set a separate, unique STUDIO_INITIAL_ADMIN_PASSWORD (16+ characters), then:
docker compose up --build -d
docker compose logs -f worker
```

Open [http://localhost:8100](http://localhost:8100).

The stack starts PostgreSQL with pgvector, applies migrations, serves the FastAPI API and
React application, and runs the job worker and realtime service. Media is stored in the
`studio-data` volume, model downloads in `model-cache`, and PostgreSQL data in `dbdata`.

An empty database is seeded with the username or email identifier and one-time
password that you set in `.env`. The default username is:

```text
Username: admin
```

Change the password immediately. The API binds only to loopback by default. A shared
installation must explicitly set `STUDIO_API_BIND_ADDRESS`, `STUDIO_ALLOWED_HOSTS`,
`STUDIO_ENVIRONMENT=prod`, and the network allow/trusted-proxy controls. Put a reverse
proxy in front with an independent request-body limit.

Set `HF_AUTH_TOKEN` or `HF_TOKEN` for local diarization. Set `OPENAI_API_KEY` only for
OpenAI transcription, fused diarization/transcription, or Voice Lab script mode.
Provider readiness, evaluation evidence, routing, rate budgets, and cache controls are
available under **Administration → Model providers**.

## Typical workflow

1. Create a project and upload audio, photos, or video.
2. Analyze the relevant modality.
3. Confirm identity evidence or leave observations unknown.
4. Search, review, redact, edit, translate, dub, or transform the media.
5. Queue the requested work directly and inspect its job status.
6. Download the result with its source, provider, revision, validation, and integrity
   provenance.

## Legacy import

The idempotent importer copies V2 or V3 audio into content-addressed storage, queues
normal ingestion, and preserves available speaker mappings, RTTM data, and transcripts.

```powershell
cd backend

uv run python -m studio.tools.import_legacy v2 G:/path/to/v2/projects
uv run python -m studio.tools.import_legacy v3 postgresql+asyncpg://user:pass@host/db
uv run python -m studio.tools.import_legacy v3 <source-url> --tenant-id <uuid> --storage-root <path>
```

For current media folders, use `studio-bulk-ingest` once or in watched-folder mode.

## Repository layout

```text
backend/    FastAPI application, job worker, engines, migrations, and tests
frontend/   React and TypeScript single-page application
sdk/        Python and TypeScript clients
docs/       Focused workflow and operations documentation
compose.yml PostgreSQL, API/UI, worker, storage, and model cache
```

User guides (also served in-app via the Help drawer and to agents over MCP resources):

- [Getting started](docs/user/getting-started.md)
- [People, voices, and projects](docs/user/concepts-people-and-voices.md)
- [Glossary](docs/user/glossary.md)
- [Cloning and using a voice](docs/user/cloning-a-voice.md)
- [What Studio can do](docs/user/what-studio-can-do.md)

Developer and operations references:

- [API and MCP](docs/API_AND_MCP.md)
- [Storage and recovery](docs/STORAGE_AND_RECOVERY.md)
- [Upload security](docs/UPLOAD_SECURITY.md)
- [Observability](docs/OBSERVABILITY.md)
- [Video editor](docs/VIDEO_EDITOR.md)
- [Local capture](docs/LIVE_CAPTURE.md)
- [Upgrade and migration](docs/UPGRADE_AND_MIGRATION.md)

## Development

Backend checks use Python 3.11–3.13, `uv`, PostgreSQL with pgvector, and FFmpeg:

```powershell
docker compose up -d db
cd backend
uv sync
uv run alembic upgrade head
uv run ruff check src tests
uv run pytest -q
```

Frontend checks use Node.js 22:

```powershell
cd frontend
npm ci
npm test
npm run build
```

Third-party RVC and Applio attribution is recorded in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
