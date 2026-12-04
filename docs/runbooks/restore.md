# Restore the database

## How backups work
- The worker runs `pg_dump` (custom format, compressed) every day at 02:47 UTC (`backend/workers/queue.py`). That is
  before the 03:17 maintenance job, which deletes data.
- Each dump goes to `backups/everydoc-<APP_ENV>-<UTC time>.dump` in `BACKUP_R2_BUCKET`. The upload is signed with
  its SHA-256, so R2 refuses corrupted bytes. Afterwards the store is listed again to check the dump's size.
- Old dumps are deleted only after a good upload: those older than `BACKUP_KEEP_DAYS` (14), but never the newest
  `BACKUP_KEEP_MIN` (3). Other environments' dumps in the same bucket are never touched.
- A failed backup logs `backup_failed` and reaches Sentry. The next run is the next day; run one by hand if needed.
- Not in the dump: the files in R2, Supabase identities, and Postgres roles (the restore creates `everydoc_app`).

Commands (`dc` alias: [README.md](README.md)):
```bash
dc run --rm --no-deps worker python -m backend.backup list
dc run --rm --no-deps worker python -m backend.backup run
```

## Restore into a fresh database, then swap
This never overwrites the live database until the last step, and the old one is kept.

```bash
cd /opt/everydoc && source <(grep ^POSTGRES_PASSWORD env/prod/.env)
dc stop cloudflared api worker                    # site offline; nothing writes from here on
dc exec postgres createdb -U everydoc everydoc_restored
dc run --rm --no-deps worker python -m backend.backup restore <dump name or latest> \
    --target "postgresql://everydoc:$POSTGRES_PASSWORD@postgres:5432/everydoc_restored"
```
The restore runs in one transaction: it either all lands or nothing does. It prints the schema revision and row
counts (`users`, `documents`, `document_versions`, `chunks`, `messages`). Check that they look right, then swap:

```bash
dc exec postgres psql -U everydoc -d postgres -c "ALTER DATABASE everydoc RENAME TO everydoc_before_restore"
dc exec postgres psql -U everydoc -d postgres -c "ALTER DATABASE everydoc_restored RENAME TO everydoc"
dc up -d                                           # migrate brings an older dump up to the current schema
```
Keep `everydoc_before_restore` until the site has been checked, then remove it:
`dc exec postgres dropdb -U everydoc everydoc_before_restore`.

**In place, when no second copy fits on the disk:** pass `--clean` and target the live database. The app schema is
dropped and replaced in the same single transaction. Stop `api` and `worker` first.

## Restore onto a new server
Follow [first-deploy.md](first-deploy.md) up to `env/prod/.env`, using the same R2 and backup settings. Then:
```bash
dc up -d postgres
dc run --rm --no-deps worker python -m backend.backup restore latest   # empty database: no --clean needed
dc up -d
```

## Monthly restore drill
A backup is only proved by restoring it. Once a month, and after any change to backups:
```bash
dc exec postgres createdb -U everydoc everydoc_drill
dc run --rm --no-deps worker python -m backend.backup restore latest \
    --target "postgresql://everydoc:$POSTGRES_PASSWORD@postgres:5432/everydoc_drill"
dc exec postgres dropdb -U everydoc everydoc_drill
```
Write the date and the printed counts in the ops log. The site stays up during the drill.

## Tried
On 2026-12-05, the dev database (26 documents, 397 chunks) was dumped with the production image's `pg_dump` 17.12 and
restored into a fresh database. Row counts, the 16 RLS policies (all forced), `everydoc_app` grants and pgvector were
the same. A second restore without `--clean` was refused, and one with `--clean` succeeded. The R2 upload path is
tested against an in-process S3 fake, and **has not yet been run against a real bucket**.
