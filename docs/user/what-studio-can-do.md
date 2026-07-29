---
slug: what-studio-can-do
title: What Studio can do
audience: user
routes:
  - /settings
  - /
order: 8
---

# What Studio can do

An honest status list of Studio's capabilities, as of 2026-07-27. Each capability carries one of four statuses:

- **Production** — implemented, qualified, and supported as a normal workflow.
- **Beta** — works end to end, but still gathering production qualification evidence.
- **Partial** — a useful piece exists, but the full stated workflow is not complete.
- **Unavailable** — not present in the product today.

Features marked unavailable (for example, face replacement generation) show as **Coming soon** in the app.

## Audio and speech

| Capability | What it means for you | Status |
| --- | --- | --- |
| Speaker diarization | Studio works out who spoke when and gives you editable, revisioned speaker segments. Runs locally, with optional hosted engines. | Production |
| Diarized transcript export | Download transcripts as JSON, CSV, TXT, SRT, or WebVTT, plus RTTM speaker packages. | Production |
| Speaker audio export | Download one WAV per speaker, stitched from their segments, with the evidence that backs it. | Production |

## Voice

| Capability | What it means for you | Status |
| --- | --- | --- |
| Native RVC training and conversion | Train a voice profile from a speaker's clips, export and import portable models, convert files singly or in batches, and measure quality with blind evaluations. Working end to end; release qualification is still in progress. | Beta |
| Realtime voice conversion | Speak into your microphone and hear yourself converted through a ready voice profile live in the browser. One GPU session runs per worker; extra sessions queue. | Beta |
| Realtime voice conversation | A full live back-and-forth conversation with a synthetic voice (listening, taking turns, replying in speech) is not available as a single workflow. | Unavailable |

## Faces and video identity

| Capability | What it means for you | Status |
| --- | --- | --- |
| Photo face detection | Studio finds faces in photos with local, license-clean detectors. Detection works; accuracy evaluation on target material is still to come. | Partial |
| Video face tracking | Faces are tracked across video and fed into the review timeline and export tooling. Tracking works; formal accuracy qualification is incomplete. | Partial |
| Raw face-track export | Download face tracks as portable JSON or CSV with timing, regions, confidence, identity, and provenance. | Production |
| Face replacement | The request, provenance, and review workflow exists, but no production replacement engine is installed — the app shows this as Coming soon. | Unavailable |
| Full-body masks | Person segmentation, matting, and temporal body masks are not implemented. | Unavailable |

## What the statuses mean in practice

Build real workflows on **production** capabilities. Use **beta** capabilities freely, knowing edge cases are still being qualified. Treat **partial** capabilities as assistive — review their output rather than trusting it unattended. Do not plan around **unavailable** capabilities until they leave Coming soon.

This list tracks the deployment's capability manifest, so it reflects what your Studio can actually do — not a roadmap.
