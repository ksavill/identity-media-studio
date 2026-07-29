# Capability status

This is the release-status companion to Studio's runtime readiness screen. Runtime
readiness answers whether dependencies are available on one deployment. This document
answers whether the repository contains a complete, deployment-qualified product
workflow.

The machine-readable source is [`capabilities.json`](capabilities.json). CI verifies its
evidence paths and checks every declared engine task against the production registry.

| Capability | Release status | Current boundary |
| --- | --- | --- |
| Speaker diarization | Production | Local and optional hosted providers; immutable segment revisions. |
| Diarized transcript export | Production | JSON, CSV, TXT, SRT, WebVTT, and speaker-package RTTM. |
| Speaker audio export | Production | Concatenated per-speaker WAV; individual per-segment WAV export is not yet available. |
| Native RVC | Beta | Training, import, portable checksum-verified model export, indexing, batch inference, SOLA streaming, blind review, WER, and speaker-similarity evidence work; representative quality and load qualification remain. |
| Realtime voice conversion | Beta | The sidecar meets its retained 250-ms block deadline evidence; browser end-to-end latency is not yet qualified and each worker admits one GPU session. |
| Realtime voice conversation | Unavailable | No integrated streaming ASR, dialogue, barge-in, or response-speech session. |
| Photo face detection | Partial | Active local YuNet/SFace adapter is routable; target-corpus accuracy evaluation remains. |
| Video face tracking | Partial | Active local YuNet/SFace tracking, interactive inspection, export, and qualification tooling exist; IDF1 and precision evaluation remain. |
| Raw face-track export | Production | JSON and CSV include tracks, sampled regions, timing, confidence, identity, and provider evidence. |
| Face replacement | Unavailable | Orchestration exists, but no production replacement engine is registered. |
| Full-body masks | Unavailable | Person segmentation, temporal mattes, and mask export are not implemented. |

Statuses are intentionally conservative:

- **Production** means the normal workflow is implemented and release-qualified.
- **Beta** means the real workflow runs end to end but needs more production evidence.
- **Partial** means a useful subset exists without the complete operator workflow.
- **Unavailable** means the capability is not offered by the production application.

Stub engines used by automated tests never qualify a capability as available.
