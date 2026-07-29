# Word timestamps and acoustic alignment

Identity Media Studio keeps word timing as immutable evidence on each transcript
revision. The evidence supports exact word seeking, caption preparation, confidence
review, API export, and future transcript-driven editing without treating machine output
as a silent correction to human work.

## Two timing sources

- `faster-whisper` requests native word timestamps on every local transcription. Each
  word records its absolute media `start_ms` and `end_ms`, optional confidence,
  `alignment: model_timestamp`, and the provider ID.
- An operator may opt into a second acoustic forced-alignment pass. The bundled
  `torchaudio-mms-forced-alignment` adapter aligns already-produced English transcript
  words against the proxy audio and replaces the model timestamps with
  `alignment: forced_alignment` evidence.

Forced alignment is optional because its acoustic model is large, can require a first-run
download, and adds inference time. It is available on both one-off transcription and
saved project pipeline defaults. Provider selection remains interchangeable through the
normal **Settings → Engines → Alignment** default and the existing evaluated-provider
routing controls. Operator-managed alignment providers must report word-boundary mean
absolute error, aligned-word coverage, latency, and peak memory across declared language
and recording-condition cohorts before promotion.

The local adapter follows the high-level tokenizer/aligner contract in the
[TorchAudio forced-alignment pipeline](https://docs.pytorch.org/audio/2.6.0/tutorials/forced_alignment_for_multilingual_data_tutorial.html).
The repository pins Torch and TorchAudio 2.6.0. The adapter currently accepts English;
future language support must add deliberate, evaluated normalization and romanization
rather than silently stripping unsupported writing systems.

## Persistence and API shape

Migration `20260724_000047` adds a non-null JSONB `segments.words` snapshot. Every word
contains:

```json
{
  "text": "example",
  "start_ms": 1210,
  "end_ms": 1580,
  "confidence": 0.93,
  "alignment": "forced_alignment",
  "engine_id": "torchaudio-mms-forced-alignment"
}
```

The server rejects empty or oversized words, control characters, invalid or non-finite
confidence, unsupported alignment methods, unordered starts, timing outside the parent
segment, and more than 5,000 words per segment. Transcript JSON includes structured word
arrays; CSV stores each array as compact JSON. Transcript assets also record the word
count and contributing alignment provider IDs in provenance metadata.

The reading transcript highlights the active word and makes every timed word a
keyboard-focusable exact seek target. Older revisions and providers without word timing
continue to use segment-level seeking.

## Revision and human-edit rules

Word evidence belongs to one immutable segment revision:

1. Transcription produces a new revision with model timestamps.
2. If requested, forced alignment refines those drafts before the same revision is
   committed.
3. Speaker-only relabeling or revision restoration preserves word evidence.
4. A manual save preserves word evidence only when the segment's start, end, and text
   are exactly unchanged.
5. Changing text or timing drops the stale word evidence for that segment. A reviewer
   must explicitly re-transcribe or re-align; the system never stretches old timing to
   fit new words.

This fail-clear behavior also prevents a human correction from inheriting an obsolete
machine confidence score.

## Operational limits and failure behavior

- A forced-alignment job is capped at 1,000 transcript segments and 120 seconds per
  segment.
- Empty transcript segments produce no word evidence.
- An unavailable, unpromoted, or explicitly requested unknown alignment provider fails
  through the standard provider-selection path; it does not silently fall back.
- The bundled provider uses CUDA when `alignment_device=auto` and CUDA is available,
  otherwise CPU. `alignment_device` can explicitly select a supported Torch device.
- The first model load downloads and caches the MMS acoustic model. Production
  deployments should pre-warm and pin the model cache under their normal supply-chain
  controls.
- A forced-alignment failure leaves the job failed and creates no partial revision or
  transcript asset.

## Validation

Focused tests cover bounded serialization, invalid ranges, token-to-word span collapse,
TorchAudio grouped-word spans with duration-weighted confidence, absolute
`faster-whisper` timestamps, midpoint assignment into diarized speakers, stub provider
routing, immutable persistence, export, and preservation on speaker-only revision edits.
The migration and PostgreSQL integration path must run before deployment:

```powershell
cd backend
uv run alembic upgrade head
$env:PYTHONPATH = (Resolve-Path 'src').Path
uv run python -m pytest tests/test_pipeline_flow.py -q
```
