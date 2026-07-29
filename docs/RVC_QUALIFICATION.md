# Native RVC qualification

Native RVC is a beta capability until a release has both technical evidence and declared
voice-quality evidence. Unit tests and stub engines do not qualify a model runtime.

Run the technical qualification command on the target GPU with representative, non-silent
speech inputs:

```powershell
cd backend
uv run studio-rvc-qualify voice.pth samples/*.wav `
  --index voice.index `
  --repeats 3 `
  --report rvc-benchmark-output/qualification.json
```

The command performs a cold run and at least one warm run, validates every generated WAV,
and fails when:

- warm conversion is slower than the configured real-time-factor threshold;
- output duration drifts beyond the configured limit;
- output contains non-finite samples, excessive clipping, or effective silence.

The JSON report records cold and warm throughput, device, model loads, duration evidence,
RMS, peak, clipping, silence, and DC offset. Generated media and reports remain ignored
local artifacts unless deliberately attached to an evaluation record.

Technical qualification does not measure whether a voice is good. Production promotion
also requires a versioned evaluation dataset covering declared voices, languages, pitch
ranges, recording conditions, and carrier styles, with:

- speaker-similarity evidence;
- intelligibility or word-error evidence;
- artifact and preference review;
- long-form stability;
- realtime continuity, queueing, and browser end-to-end latency;
- peak GPU memory and concurrent-session behavior.

## Voice-quality evidence workflow

Voice Lab's **Blind model comparisons** workflow accepts one exact carrier, 2–4 models,
an optional reference transcript, and required release-cohort labels. Each converted
candidate records:

- WER from the configured, promoted ASR provider when a reference transcript is supplied;
- cosine similarity to the target profile's reference audio from the configured,
  promoted speaker-embedding provider;
- technical output statistics and model/input fingerprints;
- two-or-more-reviewer blind ratings for naturalness, intelligibility, identity,
  artifact freedom, and timing.

The reference transcript is retained in queued work only until dispatch, then replaced
with a redaction marker. Durable evidence contains its SHA-256 fingerprint and evaluator
identity, not the transcript or ASR hypothesis. Model identities stay hidden until the
reviewer saves a blind rating and performs an audited reveal.

After reveal, **Export provider evidence JSON** produces a fingerprinted contribution
for the provider evaluation workflow. The UI separately lists evidence that remains
outside that comparison—safety pass rate, p95 latency/peak memory, long-form stability,
and browser end-to-end streaming—so a blind comparison cannot silently promote RVC.

The Realtime page reports worker audio-pipeline latency separately from WebSocket network
RTT. Browser capture and playback buffers remain outside the worker measurement.

Run framed sidecar qualification separately:

```powershell
studio-rvc-stream-qualify voice.pth sample.wav `
  --index voice.index `
  --block-ms 250 `
  --report rvc-stream-qualification.json
```

This checks fixed-size output blocks, p95 processing versus the block deadline, late-block
fraction, boundary discontinuities, clipping, and effective silence. It exercises the
same managed SOLA sidecar as the WebSocket worker but does not claim browser or network
latency.

## Current retained evidence

[`evidence/rvc-guanguanV1-2026-07-27.json`](evidence/rvc-guanguanV1-2026-07-27.json)
is a passing RTX 3090/CUDA technical run for the fingerprinted `guanguanV1` model and
index from the deployed Compose worker image. Its three-run result has a 0.036 p95 warm
real-time factor, 224.6 ms whole-file
p95 latency for the 6.2-second fixture, 1,180.9 MB peak PyTorch CUDA allocation, zero
duration drift, and no clipping or non-finite output. The memory value excludes
non-PyTorch allocations. The source is one synthetic utterance, so this closes the
runtime smoke gate but not the representative voice-quality, cohort, concurrent-load,
or browser-streaming gates above.

[`evidence/rvc-stream-guanguanV1-2026-07-27.json`](evidence/rvc-stream-guanguanV1-2026-07-27.json)
is the matching deployed 48 kHz framed-sidecar run: 25 250-ms blocks, 89.1 ms p95
processing, no late blocks, a 0.0021 maximum boundary jump, and no clipping. One worker currently
admits one active GPU owner; additional realtime sessions queue rather than sharing GPU
inference concurrently.
