# Face-track qualification

Running a face tracker successfully is not sufficient evidence for production promotion.
The platform's provider workflow requires identity-preservation, fragmentation, latency,
memory, cohort, calibration, and adversarial evidence.

## Reproducible local metrics

Export predictions from a video's **Export tracks JSON** action. Create a reviewed
ground-truth file with the same
`identity-media-studio.video-face-tracks.v1` schema: one track per real person, normalized
boxes at representative time ranges, and a stable `observation_id` for that track.

Run:

```powershell
studio-face-track-qualify prediction.json ground-truth.json `
  --latency-ms-p95 180 `
  --peak-memory-mb 2200 `
  --report face-track-report.json
```

The evaluator performs one-to-one matching for temporally overlapping samples above the
IoU threshold. It reports detection precision/recall/F1, mean matched IoU, tracking IDF1,
identity switches, track fragmentation rate, and the supplied measured resource values.
A non-passing threshold result exits with status 2.

This report supplies the global tracking and resource metrics expected by the provider
evaluation framework. Promotion still requires:

- a versioned, reviewed dataset with `content_condition` and `evaluation_cohort` coverage;
- per-cohort results;
- documented operating-threshold calibration;
- bias, spoofing, and adversarial test results;
- an evaluation run graduated from shadow status.

Do not mark a detector or tracker production-ready from a single video. Include difficult
lighting, occlusion, profile faces, motion blur, crowded scenes, varied skin tones, and
videos containing no faces.

## Current retained deployment smoke

The preferred model-provenance path is now `opencv-yunet-sface-track`: YuNet's model
directory is MIT-licensed and SFace's model directory is Apache-2.0-licensed. The
adapter downloads the official ONNX files, verifies pinned SHA-256 hashes, and persists
them under the worker model volume. On the real 9.38-second test clip, the post-restart
cached run completed in 3.008 seconds and produced 12 detections across seven tracks.
See `docs/evidence/opencv-face-track-smoke-2026-07-27.json`.

The earlier deployed-worker smoke ran `buffalo_l-track-v2` against the same real 9.38-second,
1920x1080 H.264 clip. The first run downloaded the model pack; after restarting the
worker, the 326 MB pack remained on the persistent model volume and the same inference
completed in 13.623 seconds without a download. It produced eight sampled detections
across seven tracks with finite normalized regions.

See `docs/evidence/insightface-track-smoke-2026-07-27.json` for the machine-readable
record. InsightFace's code is MIT, but its auto-downloaded `buffalo_l` weights are
restricted to non-commercial research unless separately licensed, so it is retained as
an optional research provider rather than the preferred general-use path.

Both records are runtime evidence only. Seven tracks from a small number of detections
suggests likely fragmentation, and neither result has annotated ground truth, IDF1,
precision/recall, cohort, bias, or spoofing results. The capability therefore remains
**partial** and unpromoted.
