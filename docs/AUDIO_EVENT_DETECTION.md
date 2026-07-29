# Music, silence, applause, and non-speech audio events

Identity Media Studio can create time-bounded review evidence for silence, speech,
music, applause, laughter, noise, animals, vehicles, and other AudioSet sounds. Events
are a separate immutable analysis asset; they do not rewrite the transcript, speaker
segments, captions, or source media.

## Provider and normalization

The shipped `ast-audioset-events` adapter uses
`MIT/ast-finetuned-audioset-10-10-0.4593` through a provider-routed
`audio_events` engine contract. It reads the existing 16 kHz mono analysis proxy in
bounded windows (10 seconds with a 5-second hop by default), retains overlapping
high-confidence labels, and maps raw AudioSet labels into stable Studio categories.

Silence is detected independently in 100 ms RMS frames. This produces exact,
deterministic silence ranges even when the classification model has no useful silence
score. Default silence evidence requires at least one second below -50 dBFS.

Adjacent windows with the same normalized category and raw label merge across a bounded
500 ms gap. The result keeps the maximum confidence and merged-window count. Different
categories remain overlapping: applause over music is valid evidence, not a conflict.
Provider output is clamped to media duration and invalid category, label, confidence, or
time evidence fails the job.

## Output contract

Each `audio_event_analysis` JSON asset contains:

- schema, media/source IDs and exact proxy checksum;
- provider ID/version, parameters, and route-decision provenance;
- media duration and per-category counts; and
- ordered events with start/end milliseconds, stable category, raw model label,
  confidence, model label ID, and window evidence.

The asset is parented to the analysis proxy and cached only for the same provider
version, proxy checksum, and parameters. The Library exposes **Detect music, applause &
silence**. On the media page, every event becomes a keyboard-accessible button that
shows its time/confidence and seeks the active audio player to the event start.

## API, automation, and MCP

Queue through the ordinary media processing endpoint:

```json
POST /api/v1/media/{media_id}/process
{
  "preset": "analyze_audio_events",
  "params": {
    "confidence_threshold": 0.35,
    "window_seconds": 10,
    "hop_seconds": 5,
    "silence_dbfs": -50,
    "minimum_silence_ms": 1000
  }
}
```

Bounds are:

- confidence `0.05..0.95`;
- window `2..30` seconds;
- hop `1..window`;
- silence threshold `-100..-5` dBFS; and
- minimum silence `100..60000` ms.

The same preset is allow-listed for sequential workflow recipes and MCP
`queue_media_process`. MCP retains explicit confirmation, scoped-token, audit, and
idempotency requirements. Retry diagnosis checks both the stored proxy and an eligible
event provider.

The first production run downloads the AST model when the engines extra is installed.
Without Torch/Transformers or model access, readiness reports the missing setup and
routing fails clearly rather than fabricating heuristic music/applause labels.

## Evaluation requirements

Operator-managed event providers require promoted evidence for:

- macro F1;
- music, applause, and silence F1;
- false-event rate;
- p95 latency and peak memory;
- recording/content-condition cohorts; and
- bias/adversarial cases.

The repository release gate proves adapter conformance. Deployments should evaluate
their own interviews, concerts, meetings, archives, crowd recordings, noise conditions,
languages, and threshold tradeoffs before changing routing.

## Verification

Deterministic tests cover raw-label category mapping, overlap-preserving consolidation,
duration clamping, invalid-provider rejection, exact silence boundaries, production
engine registration, and a PostgreSQL API/job/asset/download scenario with a stub
provider. The PostgreSQL scenario must be rerun where the database service is available
before deployment.
