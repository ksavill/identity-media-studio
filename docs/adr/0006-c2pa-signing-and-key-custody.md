# ADR 0006 — C2PA signing, trust, and key custody

- Status: accepted
- Date: 2026-07-24

## Context

An internal HMAC manifest proves integrity inside one Studio deployment but is not a
portable Content Credential. C2PA also distinguishes a well-formed signature from a
credential trusted by the intended validator.

## Decision

Studio integrates the maintained c2pa-rs `c2patool` as an optional claim generator for
JPEG and MP4 outputs. It validates the embedded claim immediately, optionally
requires a configured trust chain, hashes the signed bytes, and then binds the C2PA
result into the internal manifest.

The public assertion exposes a random provenance ID, transformation type, internal
context digest, synthetic flag, and intended public disclosure. Identity, reviewer, and
route evidence stays internal.

Direct certificate/key paths are supported for private qualification. Production should
use the subprocess signing protocol backed by HSM/KMS or a remote signer. Studio never
ships a private key or publicly trusted certificate.

## Consequences

- No output is labeled credentialed unless embedding and post-sign validation succeed.
- Configured trust failure aborts storage and delivery.
- C2PA bytes are finalized before the asset checksum and internal HMAC signature.
- Authenticated stored-asset verification repeats claim, trust, and database checksum
  checks and creates audit evidence.
- Public conformance requires the operator/release product to complete the C2PA
  Conformance Program; functional integration alone is not that claim.
