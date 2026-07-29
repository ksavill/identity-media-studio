# Local browser capture

Studio records podcasts, interviews, meetings, camera video, screen video, and voice
notes through the browser and links the finished recording to ordinary project media.

## Session lifecycle

Capture sessions move through:

```text
draft → recording ↔ paused → stopped → uploading → completed
```

Failure and abandonment states are explicit. Every event includes the expected session
version, so stale browser tabs cannot overwrite newer progress.

A session stores its title, kind, participant labels, source topology, capture settings,
bounded client information, monotonic byte/chunk/duration statistics, and the final
media link.

## Sources

Supported source combinations are:

- microphone;
- camera with optional microphone;
- display with optional microphone and system audio.

System audio requires display capture. Camera and display video are mutually exclusive
in the current browser recorder.

## Recovery and upload

The browser persists chunks locally while recording. Heartbeats only increase chunk,
byte, and duration counters. After stop, the ordinary resumable-upload protocol accepts
the recording.

If an upload is canceled or interrupted, the session returns to `stopped` and may start
a new upload. A stale upload cancellation cannot disturb a newer active upload. Once
completed, the session is linked to exactly one media file and retains the media hash
and size in its technical statistics.

The resulting media follows the same ingest, analysis, search, editor, and output
workflows as an uploaded file.
