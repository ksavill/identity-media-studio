# Browser video editor

Studio’s editor stores immutable, rational-frame timeline revisions and renders them on
the server. The current revision is always explicit; stale writes return a conflict
instead of overwriting newer work.

## Timeline model

A sequence binds a frame-rate numerator and denominator. Video, audio, caption, and
annotation positions are represented in frames. Clips retain source ranges, timeline
positions, enabled state, gain, fades, and bounded effects.

Supported editing operations include blade, trim, ripple delete, roll, slip, slide,
lift, extract, snapping, clip movement, speech muting, chapters, and selected
clip/chapter delivery.

Supported visual and audio effects include:

- transform, crop, opacity, blur, pixelation, and titles;
- volume, pan, fades, and source-frame speech mute;
- captions as burn-in, sidecar WebVTT, or no-caption delivery.

## Review and comparison

Review threads and annotations may target a project, media file, timeline revision,
photo region, or exact frame range. Comments, mentions, assignments, and state changes
are attributed and versioned.

Revision comparison reports structured track, clip, caption, chapter, and effect
changes. Review activity does not block rendering.

## Rendering

```http
POST /api/v1/edit-sequences/{sequence_id}/render
```

The request selects an immutable revision, delivery preset, caption mode, and optional
clip or chapter scope. Once technical preflight passes, Studio queues the render
directly.

Workers reconstruct source bindings from content-addressed assets, execute the declared
effects, validate the media before and after content-credential embedding, and store:

- the output checksum and media probe;
- source asset and clip ranges;
- revision ID and input hash;
- renderer and dependency versions;
- caption and chapter summaries;
- validation evidence and a signed integrity manifest.

Completed render assets can be streamed or downloaded immediately.

## Interchange

Studio supports:

- CMX 3600 EDL import/export;
- FCPXML 1.10 import/export with offline relink mappings.

Imports require the caller’s expected current revision. External sources must be mapped
explicitly and frame geometry must align to the sequence rate.

## Preview behavior

The source monitor shows source media. The program monitor shows the current sequence
revision and its latest valid render. Program preview data is removed when the revision
changes or while availability is rechecked, preventing a stale render from appearing as
the current edit.
