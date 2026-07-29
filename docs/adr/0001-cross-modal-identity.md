# ADR 0001 — Canonical cross-modal identity

- Status: accepted
- Date: 2026-07-23

## Context

File-local speaker labels, photo faces, and video face tracks are observations, not
people. Treating each modality as its own people database creates contradictory names,
assignments, merges, and provenance.

## Decision

`Identity` is the canonical person record. Modality-neutral observations point to an
identity only after an assertion or configured automatic match. Confirmed references are
separate from observations and may be promoted or demoted without destroying evidence.
Embeddings retain model/version/dimension and are compared only when compatible.

Positive, negative, merge, split, and never-match decisions are durable evidence.
Corrections create reversible operations and restore snapshots rather than rewriting
history. Legacy speakers and voice profiles remain compatibility projections of the
canonical graph.

## Consequences

- No visual or audio feature may create a parallel canonical person table.
- A name suggestion is never an identity assignment.
- Cross-modal linkage joins evidence through an identity; it does not pretend voice and
  face embeddings share a vector space.
- Derived indexes and views must respond to corrected assertions.
- Restricted candidate evidence follows canonical identity visibility.
