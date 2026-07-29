# Upload malware scanning and decoder sandboxing

Untrusted uploaded media is treated as hostile input. Two independent controls apply before
Studio ever decodes or stores it: content scanning and decoder sandboxing.

## Malware scanning

Every uploaded primary file and every imported sidecar is streamed to a ClamAV daemon
before it is stored (`studio.services.content_safety.scan_file`, wired into
`media_import` and the media/upload routes). Scanning uses the clamd `INSTREAM` protocol
over a socket, so the file is scanned in memory without handing clamd a host path.

```text
STUDIO_MALWARE_SCAN_MODE=clamd      # disabled | clamd
STUDIO_CLAMD_HOST=127.0.0.1
STUDIO_CLAMD_PORT=3310
STUDIO_MALWARE_SCAN_TIMEOUT_SECONDS=120
STUDIO_CLAMAV_MAX_SCAN_BYTES=21474836480  # bundled Compose clamd limit
```

The bundled Compose profile runs a private `clamav` service and keeps clamd off the host
network. A detected signature fails the upload/import closed; the scan verdict is recorded
in the media/import provenance. Its INSTREAM and aggregate-scan limits match Studio's
default 20 GiB upload cap; deployments that change `STUDIO_UPLOAD_MAX_BYTES` must set
`STUDIO_CLAMAV_MAX_SCAN_BYTES` to an equal or greater value.

ClamAV itself clamps inspection of an individual file to approximately 2 GiB even when
`StreamMaxLength` and `MaxScanSize` are higher. Deployments that accept larger individual
files should enforce a lower application upload cap or use a scanner that supports their
largest accepted object. Local non-Compose development may set `disabled` or point at
another clamd.

## Decoder sandboxing

Media probing and transcoding shell out to FFmpeg/FFprobe, which parse attacker-controlled
container and codec data. On Linux those decoder subprocesses run inside a Bubblewrap
(`bwrap`) sandbox (`studio.media.decoder_sandbox.command`, applied in `studio.media.ffmpeg`)
with no network and no ambient filesystem beyond the specific inputs/outputs and the
runtime's own libraries.

```text
STUDIO_DECODER_SANDBOX_MODE=required   # disabled | auto | required
STUDIO_DECODER_SANDBOX_PATH=bwrap
STUDIO_DECODER_TIMEOUT_SECONDS=600
STUDIO_DECODER_MAX_PROBE_BYTES=10485760
STUDIO_DECODER_MAX_LOG_BYTES=2097152
```

- `required` fails closed if the sandbox cannot be constructed (missing `bwrap`, or a
  non-Linux host); production workers run `required`.
- `auto` keeps non-Linux local development usable by running unsandboxed there while still
  sandboxing on Linux.
- The bundled Compose services use `seccomp=unconfined` because Docker's built-in seccomp
  profile blocks Bubblewrap's unprivileged nested namespace creation. They also set
  `no-new-privileges`; the containers are not privileged and receive no additional
  capabilities. Bubblewrap still removes decoder network access and limits its filesystem.
- Decoder subprocesses are additionally bounded: probe input is capped, output/log bytes are
  capped, and the process is stopped when a streaming limit is exceeded, so a malicious
  decoder cannot exhaust memory or hang the worker.

Both controls are covered by tests (`tests/test_decoder_sandbox.py`, `tests/test_media_import.py`):
the sandbox's no-network / no-ambient-filesystem construction, its fail-closed behavior off
Linux and on missing executables, the bounded-output stop, and that uploads/imports invoke
the scanner.
