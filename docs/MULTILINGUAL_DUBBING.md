# Multilingual dubbing

Studio creates source-aligned multilingual dubs from a translated transcript and ready
voice profiles.

## Inputs

A dubbing request binds:

- one translated-transcript asset and its source revision;
- a source speaker to ready voice-profile assignment for every translated speaker;
- target language, carrier voice, background mode, gains, instructions, and bounded
  speech controls;
- the current pronunciation dictionary snapshot.

Preflight validates alignment, speaker coverage, source/background availability, voice
profile readiness, duration bounds, provider availability, and the pronunciation
snapshot. It returns a deterministic input hash.

## Direct execution

```http
POST /api/v1/media/{media_id}/dubbing/preflight
POST /api/v1/media/{media_id}/dubbing-renders
POST /api/v1/dubbing-renders/{render_id}/execute
```

Creation freezes the plan. Execution queues the job immediately when the frozen inputs
remain valid. Dictionary edits made later do not alter the saved plan.

The worker:

1. verifies the source revision, translation, profiles, and frozen hash;
2. applies pronunciation substitutions without changing stored transcript text;
3. synthesizes target-language carrier speech;
4. converts each segment through its assigned voice profile;
5. fits segment timing and mixes the selected background mode;
6. embeds synthetic-audio disclosure evidence;
7. stores a dubbed-audio or dubbed-media asset with technical provenance.

Output metadata includes translation and source checksums, voice assignments, providers,
speech controls, pronunciation fingerprint, per-segment evidence, peak management,
duration, and synthetic-audio verification data.
