# ADR 0002 — Media, streams, renditions, and assets

- Status: accepted
- Date: 2026-07-23

## Context

An uploaded container can carry audio, video, captions, timecode, data, and metadata.
The same source can also have proxies, thumbnails, crops, analyses, timelines, and final
outputs. An audio-file-shaped record cannot preserve those relationships.

## Decision

`MediaFile` represents the retained source item and its privacy/classification state.
`MediaStream` catalogs typed streams without changing the source. `MediaRendition`
describes a usable view or transform over media. `Asset` is an immutable stored blob with
content hash, type, sensitivity, producer, parents, parameters, route, and integrity
metadata.

Originals are never edited. Timeline decisions, observations, and transformation
manifests reference assets and ranges. Provenance records and generated outputs use the
same storage abstraction but require authenticated access and fresh delivery checks.

## Consequences

- Ingest is idempotent by source hash within project scope.
- Browser proxies never replace archival originals.
- A stored output without parent/producer lineage is invalid.
- Rendition invalidation does not delete or alter its source.
- Media privacy modes govern metadata copied into searchable state and derived output.
