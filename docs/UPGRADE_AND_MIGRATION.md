# Upgrade checks, migration dry runs, and rollback

Database changes are the highest-risk part of an upgrade. Identity Media Studio ships an
automated integrity check, a dry-run procedure, and a rollback path so an operator can
verify a release before touching production data.

## Automated migration check (no database required)

`studio-migrate-check` analyzes the migration history in the release without connecting to
any database, so it is safe to run in CI and immediately before every upgrade:

```text
studio-migrate-check
```

It fails (non-zero exit) when the history is not a single linear chain — more than one
head, more than one base, or a duplicate revision id. Divergent heads are the most common
way a bad merge produces an un-appliable upgrade; this check catches it before deployment.

List exactly which revisions a running deployment still needs:

```text
studio-migrate-check --pending <current_db_revision>   # from `alembic current`
studio-migrate-check --pending                         # fresh/empty database
```

## Dry runs

Render the complete upgrade SQL offline without a database:

```text
studio-migrate-check --sql <current_db_revision> head
```

The repository's data migrations are set-based SQL and are included in the generated
artifact. Offline rendering proves the range compiles, but cannot prove how production
data will interact with those statements. Perform an online dry run against a
**disposable clone**, never production:

1. Restore the latest verified backup into a throwaway database (see
   [Storage and recovery](STORAGE_AND_RECOVERY.md)).
2. Point `STUDIO_ALEMBIC_URL` at the clone and run `alembic upgrade head`.
3. Confirm `alembic current` reports the new head and the application starts and passes
   readiness against the clone.
4. Discard the clone. Only then schedule the production upgrade.

CI also creates a uniquely named disposable PostgreSQL database at revision
`20260722_000011`, seeds two legacy audio files with local/S3 URIs, content and engine
provenance, probe metadata, a canonical legacy speaker, and cross-file segment evidence,
then upgrades it to head. The test proves URI/hash/custom metadata preservation, typed
stream/rendition creation, canonical identity migration, and media-scoped speaker
repair. This protects the known historical path; a production clone is still required
because only it contains the deployment's complete data shapes and volumes.

## Upgrade and rollback

1. Snapshot first: take a coordinated PostgreSQL + asset backup and record the current
   revision from `alembic current`.
2. Apply: `alembic upgrade head`.
3. Verify: `studio-migrate-check` passes, `GET /api/v1/health/ready` returns `ready`, and
   the critical journeys work.

If an upgrade must be reversed:

- **Schema-reversible revisions** provide a `downgrade`. Roll back one step at a time with
  `alembic downgrade -1` (or `alembic downgrade <revision>` to a known-good revision),
  then redeploy the matching application version. Generate the downgrade SQL for review
  first with `alembic downgrade <target> --sql` when the range supports offline rendering.
- **Data migrations are not always losslessly reversible.** When a `downgrade` cannot
  restore the exact prior state, do not force it: restore the pre-upgrade backup recorded
  in step 1 and redeploy the previous application version. Restoring the snapshot is the
  authoritative rollback for irreversible data changes.

Never edit an already-applied migration in place; add a new revision. Keep the application
version and its migration head deployed together — a newer schema with older code, or the
reverse, is unsupported.
