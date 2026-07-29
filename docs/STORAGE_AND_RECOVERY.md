# Storage and recovery

Studio stores media as content-addressed assets and keeps PostgreSQL as the catalog and
workflow source of truth.

## Backends

The local backend stores objects beneath the configured data root. The S3-compatible
backend uses private buckets, verified checksums, bounded presigned uploads, quarantine,
and restore operations. Browser clients never receive object-store credentials.

Assets retain project/media bindings, kind, checksum, size, parent lineage, provider and
job provenance, and bounded metadata. Non-regenerable outputs are retained. Regenerable
proxy and cache assets may be reclaimed by the configured lifecycle only when old,
unreferenced, and not legally held.

## Verification

Storage verification checks URI shape, object existence, size, and SHA-256 integrity.
Direct uploads remain pending until the server verifies their bytes. Corrupt or missing
objects are reported without exposing filesystem paths or credentials.

## Backup

`studio-backup` coordinates:

- a PostgreSQL dump;
- a manifest of referenced objects and checksums;
- encrypted backup packaging;
- restore-time schema and object verification.

Keep the backup passphrase outside the backup archive. Test restores into an empty
target on a regular schedule.

Backups are encrypted by default and fail closed when the passphrase is absent:

```bash
export STUDIO_BACKUP_PASSPHRASE='a unique value from your secret manager'
studio-backup create /secure-backups/studio.backup
studio-backup verify /secure-backups/studio.backup --encrypted
```

`--no-encrypt` exists only for an explicitly accepted plaintext workflow.

## Compose volumes

The default stack uses:

```text
studio-data  uploaded and generated assets
model-cache  downloaded model artifacts
dbdata       PostgreSQL data
```

These volumes are outside the repository checkout. Back up both PostgreSQL and media
objects; neither is sufficient alone.
