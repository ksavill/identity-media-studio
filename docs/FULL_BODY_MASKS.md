# Full-body mask vertical

> **Release status: unavailable.** Studio now defines a provider-neutral person-mask
> engine contract, but no production segmentation adapter, job, persistence model, or
> editor workflow is registered.

The first vertical is person masking and redaction, not generative body replacement.
It establishes the temporal evidence and rendering behavior that later transformations
would need.

## Engine boundary

`PersonSegmentationEngine` returns person tracks containing bounded mask keyframes.
Initial adapters must emit one of:

- `normalized_polygon`: ordered 0..1 points relative to the analyzed frame;
- `coco_rle`: a COCO-compatible run-length mask with declared frame dimensions.

Every keyframe includes source-media start/end milliseconds, bounds, confidence, and
bounded provider attributes. Face boxes are not accepted as body masks.

## Planned persistence and interchange

The stored artifact will use
`identity-media-studio.person-mask-tracks.v1` with:

- immutable source asset, checksum, provider, model version, and parameters;
- track and keyframe IDs with explicit gaps;
- normalized and source-frame geometry;
- optional identity-observation association without embedding disclosure;
- correction revisions that never overwrite provider evidence;
- JSON, polygon CSV, alpha-video, and PNG-sequence delivery.

## Editor increment

The review timeline should add selectable person-mask lanes and a video overlay with:

- mask visibility, color, opacity, feather, and edge inspection;
- track split, merge, range exclusion, and keyframe correction;
- redaction modes that consume the same immutable mask revision;
- technical QA for holes, edge flicker, drift, and missing frames.

## Promotion gates

A production adapter remains disabled until evaluation covers person recall, mask IoU,
boundary quality, identity switches, occlusion recovery, small/brief people, motion,
lighting cohorts, latency, and peak GPU memory. A real-video render/export scenario must
run in CI or a release qualification environment; stub engines do not qualify it.
