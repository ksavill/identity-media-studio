# Face replacement

> **Release status: unavailable.** The request, provenance, review, and compositing
> workflow is implemented, but the production engine registry currently contains no
> replacement adapter. Stub adapters are test-only.

Once a production adapter is installed and evaluated, face replacement follows the
direct local workflow below.

## Inputs

A request binds:

- a source photo-face or video-face-track observation;
- a different target canonical identity;
- a confirmed target reference;
- bounded generation parameters, use context, and visible disclosure text;
- optional immutable editor sequence, revision, and clip bindings;
- optional parent request and correction reason.

Preview validates source geometry, target reference integrity, provider readiness, media
kind support, revision lineage, and editor bindings. It returns a deterministic input
hash, provider selection, warnings, and blockers.

Creation stores the frozen request in `ready` state. Execution queues the replacement
job immediately.

## Outputs

The worker limits replacement to the selected face region or track range, preserves
video audio packets, embeds visible synthetic-media disclosure, validates the result,
and stores:

- the full output;
- a bounded review preview;
- source, target, provider, parameter, and revision lineage;
- content-credential evidence when configured;
- a signed integrity manifest;
- an editorial review thread for post-generation quality findings.

Corrections create a child request with a new fingerprint and explicit link to the
parent output. The emergency-disable action remains available to administrators and
disables replacement providers while canceling queued or running replacement jobs.
