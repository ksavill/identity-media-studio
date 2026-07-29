# Transcription confidence and low-confidence review

Identity Media Studio models transcription confidence separately from diarization
confidence. A speaker boundary can be strong while the words are uncertain, and
combining those scores would mislead reviewers.

## Evidence contract

Each segment now has two independent nullable values:

- `confidence` remains speaker/diarization evidence;
- `transcription_confidence` is provider-supplied or deterministically derived ASR
  evidence in the range 0–1.

The database constraint and partial index enforce the range without inventing values for
historical or unsupported providers. Transcript assets and canonical JSON/CSV exports
label both fields explicitly.

Local faster-whisper converts segment average log probability to a bounded probability
for transcript-only output. When aligning words to diarized segments, it averages the
available per-word probabilities assigned to each span. Remote provider adapters accept
a direct confidence value or calculate the geometric mean of token log probabilities
when that evidence is returned. Missing evidence stays `null`.

When transcript-only provider segments are collapsed into the canonical single blob,
Studio computes a text-length-weighted score. A manual speaker rename preserves an exact
span's ASR evidence. Changing text or timing clears it, because a score for the old model
output must not be presented as confidence in a human correction. The segment-save API
derives this preservation server-side and does not accept caller-authored ASR scores.

## Review and automation

The declared low-confidence review threshold is 0.60. The evaluator checks non-empty
scored transcript spans and returns:

- scored and unscored segment counts;
- ordered exact-time issues below threshold;
- the threshold and overall pass state.

Unscored and human-authored text is reported as unscored, not low confidence.

`GET /api/v1/media/{media_id}/transcription-confidence-qa` returns the current revision's
report. Canonical transcript JSON embeds the same object. Every JSON, CSV, TXT, SRT, and
WebVTT response includes `X-Transcription-QA-Passed` and
`X-Transcription-QA-Issue-Count`.

The source editor displays speaker and ASR scores separately. Low-ASR-confidence spans
join the existing synchronized QA queue, where selecting the issue seeks the shared
audio/video playhead and opens the exact canonical text for correction.
