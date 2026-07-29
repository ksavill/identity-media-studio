# ADR 0004 — Content-addressed storage backends

- Status: accepted
- Date: 2026-07-23

## Context

Workstation installs need simple local paths; shared deployments need object storage.
Allowing feature code to depend on either layout makes migration, integrity, and
recovery unsafe.

## Decision

Feature code uses the `Storage` contract for content-addressed put, open/path materialize,
existence, verification, iteration, quarantine, and deletion behavior. Local and
S3-compatible backends share object keys derived from checksums. Database `Asset`
lineage, not bucket listing, is the reference authority.

Browser-to-object uploads use a verified staging/finalization flow. Destructive cleanup
is reference-aware and two-step: preview, recoverable quarantine, then separately
confirmed permanent deletion. Backups coordinate database and asset manifests with
checksums and optional encryption.

## Consequences

- No handler constructs a backend-specific object path.
- Content hash and size are verified before an upload becomes a source asset.
- Orphan detection never treats a listing difference as immediate deletion authority.
- Asset metadata remains intact across backends and restore.
- A storage backend is unsupported until it passes contract and live qualification
  tests.
