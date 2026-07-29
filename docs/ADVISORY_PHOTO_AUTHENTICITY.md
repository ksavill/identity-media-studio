# Advisory photo authenticity evidence

Studio records conservative manipulation-review indicators during photo ingest. These
indicators help reviewers decide when source custody or provenance needs closer review;
they are not an authenticity verdict.

## Current evidence

The `advisory_authenticity` object in a photo's source metadata records:

- embedded EXIF/XMP fields or values that name editing software, creator tools,
  derivation, or edit history;
- a decoded image-container versus original filename-extension mismatch;
- the exact bounded method/schema, signal count, reviewer disposition, and limitations.

Evidence is deterministic, privacy-policy aware, capped at 50 signals, and contains only
short field/value excerpts. The media-detail page shows `review recommended`,
`no metadata indicators`, or `inconclusive` with the underlying signal and an explicit
warning against treating it as proof.

## Interpretation

Editing metadata is common in legitimate color, crop, export, newsroom, archive, and
delivery workflows. Renamed files are also common. Conversely, metadata can be absent,
stripped, forged, or rewritten. Therefore:

1. never reject, label, or block media solely from these indicators;
2. compare the retained original, source custody, hashes, capture context, and available
   Content Credentials;
3. escalate material uncertainty to a human reviewer;
4. use an evaluated pixel/liveness/spoof provider only after its version passes Studio's
   quality, bias, adversarial, cohort, and promotion gates.

Studio currently runs no pixel-level manipulation, liveness, deepfake, or spoof
classifier during this check. A clean result does not prove authenticity, and a signal
does not prove manipulation.
