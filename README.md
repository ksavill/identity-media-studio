# Identity Media Studio

**Build a trusted identity layer across the media you control.**

Identity Media Studio is a self-hosted, audio-first workspace for turning recordings into
searchable, editable, and reusable identity-aware media. It separates vocals, determines
who spoke when, transcribes speech, connects the same speaker across files, and creates
consent-gated voice assets with a complete provenance trail.

The product starts with voice because audio has an immediate, end-to-end workflow today.
Its direction is broader: one studio for managing identity across **audio, photos, and
video**.

> **Product status:** audio identity workflows are implemented now. Video files can be
> ingested for their audio tracks, but native visual analysis is not yet implemented.
> Photo and full video identity workflows are planned future capabilities.

## From raw media to reusable identity

```text
Ingest → Isolate → Diarize → Transcribe → Identify → Review → Create → Export
```

- **Understand recordings:** isolate speech, detect speakers, and generate searchable
  transcripts.
- **Recognize recurring people:** connect speaker appearances across recordings and
  projects in a workspace-wide identity registry.
- **Keep humans in control:** review speaker lanes and transcripts in a waveform editor,
  correct segments, and restore earlier revisions.
- **Create responsibly:** train or import RVC voice models only after recording consent,
  then use them for offline or realtime voice conversion.
- **Retain the evidence:** store derived assets by content hash with engine, parameter,
  parent, job, and revision provenance.
- **Run on your infrastructure:** use the bundled local GPU engines by default, with
  OpenAI available as an optional provider for selected workflows.

## Media support

| Media | Support today | Product direction |
| --- | --- | --- |
| **Audio** | End-to-end ingestion, separation, diarization, transcription, identity matching, editing, voice conversion, search, and export. | Deeper identity-aware creation and delivery workflows. |
| **Video** | Upload a video and process its audio track. By default, audio is extracted in the browser; the original video can optionally be retained. Video frames are not analyzed or edited. | Native visual processing, time-aligned identity appearances, and unified audio/visual review. |
| **Photos** | Not currently ingested or analyzed. | Photo ingestion, identity association, review, search, and cross-media organization. |

The photo and native-video items above describe the roadmap, not released features.

## What works today

### Identity-aware audio processing

- Resumable audio and video uploads with live progress and a configurable 20 GiB default
  limit.
- Optional vocal/instrumental separation using Mel-Band RoFormer.
- Local speaker diarization with pyannote, including automatic or fixed speaker counts.
- Local transcription with faster-whisper, language selection, and transcript search.
- Optional OpenAI transcription or fused diarization-and-transcription.
- Project-specific processing pipelines for repeatable multi-file workflows.

### Speaker identities, not just labels

- File-local speaker detection backed by a workspace-wide speaker registry.
- WeSpeaker embeddings and pgvector similarity search for matching recurring speakers.
- Candidate review plus manual link, detach, merge, and split workflows.
- Appearance history and representative audio across projects and recordings.
- Speaker audio exports across one file or an identity's complete workspace history.

### Human review and delivery

- Waveform-based segment editor with speaker lanes, transcript editing, and QA feedback.
- Immutable segment revisions with restore support instead of destructive overwrites.
- Project and workspace search across media, transcripts, and speakers.
- Per-speaker ZIP exports containing concatenated WAV audio, JSON, CSV, RTTM, and a
  provenance manifest. Export formats can be selected per job.

### Consent-gated voice creation

- Promote a known speaker into a voice profile or upload reference audio directly.
- Train a native RVC model or import a validated `.pth` model with an optional FAISS
  `.index`.
- Record self, written, or owned-content consent before a profile can be used.
- Replace one speaker in a reviewed recording while preserving the rest of the mix.
- Stream a microphone through a ready RVC profile on the **Realtime** page.
- Use **Voice Lab** to convert an uploaded audio/video source without creating a project.
- Optionally generate a carrier performance from a script with OpenAI
  `gpt-4o-mini-tts`, then convert it through the same RVC pipeline.

### Built for teams and automation

- Administrator and member accounts with forced password changes and account disabling.
- Persistent CPU/GPU job lanes, progress events, retry handling, and worker heartbeats.
- Interactive OpenAPI documentation, scoped API tokens, and versioned REST endpoints.
- An authenticated MCP endpoint for project discovery and management.

See [API and MCP access](docs/API_AND_MCP.md) for endpoint, token, scope, and client
configuration details.

## Local-first architecture

The complete audio workflow can run on your own infrastructure:

| Capability | Default local engine |
| --- | --- |
| Vocal separation | audio-separator / Mel-Band RoFormer |
| Speaker diarization | pyannote |
| Transcription | faster-whisper |
| Speaker embeddings | WeSpeaker |
| Voice training and conversion | Studio-native RVC |
| Vector search | PostgreSQL + pgvector |

OpenAI is optional for transcription and fused diarization/transcription. It is required
only when using Voice Lab's script-to-speech mode. Uploaded-source Voice Lab conversions
use the local RVC path.

Every generated media asset is stored in a content-addressed store with its producing
engine, parameters, parent assets, and job metadata. Segment edits create revisions, voice
use is consent-gated, and renders are audited by default.

## Quick start

### Prerequisites

- Docker with Docker Compose
- An NVIDIA GPU available to Docker for the complete local ML and RVC stack
- A Hugging Face account and token for local pyannote diarization
- An OpenAI API key only if you want the optional OpenAI workflows

For local diarization, accept the model terms once for
[pyannote/speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1)
and [pyannote/segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0).

### Start the studio

```powershell
Copy-Item .env.example .env
# Edit .env before any shared deployment.
docker compose up --build -d
docker compose logs -f worker
```

Open [http://localhost:8100](http://localhost:8100).

The Compose stack starts PostgreSQL with pgvector, applies database migrations, serves the
FastAPI API and React application, and runs the GPU job worker plus realtime WebSocket
service. The first build and first model downloads are large; Docker and the `model-cache`
volume make later starts much faster.

Uploads, generated media, and voice artifacts are stored in the `studio-data` volume.
PostgreSQL data is stored in `dbdata`. These volumes are outside the repository checkout.

### First login

An empty database is seeded with:

```text
Email:    admin@studio.local
Password: change-me-now
```

The default administrator must change that password immediately. Set
`STUDIO_SECRET_KEY`, `STUDIO_INITIAL_ADMIN_EMAIL`, and
`STUDIO_INITIAL_ADMIN_PASSWORD` in `.env` before first startup for any shared deployment.
After login, administrators can manage accounts from **Administration → Users**.

### Configure engines and providers

Set `HF_AUTH_TOKEN` or `HF_TOKEN` in `.env` for local diarization. Set
`OPENAI_API_KEY` only if you want OpenAI transcription, fused
diarization/transcription, or Voice Lab script mode. Provider credentials can also be
stored later in **Administration → System settings**, where the UI reports engine
readiness and missing requirements.

## A typical workflow

1. Create a project and choose its default pipeline.
2. Upload audio, or upload video to work with its audio track.
3. Run vocal isolation, diarization, and optional transcription.
4. Review the waveform, speaker lanes, and transcript; save corrections as a revision.
5. Link recurring speakers to workspace identities and review suggested matches.
6. Search, export per-speaker deliverables, or create a consent-backed voice profile.
7. Use the profile for reviewed renders, Voice Lab, or realtime conversion.

## Legacy data import

The idempotent importer copies V2 or V3 audio into the content-addressed store, queues
normal ingestion, and preserves available speaker mappings, RTTM data, and transcripts.
It reports missing files and skips duplicate audio hashes.

```powershell
cd backend

# V2: directory containing the old project directories
uv run python -m studio.tools.import_legacy v2 G:/path/to/v2/projects

# V3: old database URL; referenced file:// assets must still exist
uv run python -m studio.tools.import_legacy v3 postgresql+asyncpg://user:pass@host/db

# Optional V3 tenant and relative-path support
uv run python -m studio.tools.import_legacy v3 <source-url> --tenant-id <uuid> --storage-root <path>
```

## Repository layout

```text
backend/    FastAPI application, job worker, ML engines, migrations, and tests
frontend/   React + TypeScript single-page application built with Vite
docs/       API and integration documentation
compose.yml PostgreSQL, API/UI, GPU worker, persistent storage, and model cache
```

## Development and validation

Backend checks use Python 3.11–3.13, `uv`, PostgreSQL with pgvector, and FFmpeg:

```powershell
docker compose up -d db
cd backend
uv sync
uv run alembic upgrade head
uv run ruff check src tests
uv run pytest -q
```

Frontend validation uses Node.js 22:

```powershell
cd frontend
npm ci
npm run build
```

Third-party RVC and Applio attribution is recorded in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
