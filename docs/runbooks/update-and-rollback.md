# Update and roll back

## Update to a new release
```bash
cd /opt/everydoc
dc run --rm --no-deps worker python -m backend.backup run   # a fresh backup from before the release
grep ^IMAGE_TAG env/prod/.env                                    # note the current tag: the rollback target
git fetch && git checkout <release commit>
git diff <old commit> -- env/prod/.env.example                   # new settings? add them to env/prod/.env
sed -i "s/^IMAGE_TAG=.*/IMAGE_TAG=$(git rev-parse --short HEAD)/" env/prod/.env
dc up -d --build                                             # migrate runs first; api and worker restart after it
dc ps && dc logs --since 5m migrate api worker
```
Then check: the site loads, an existing document opens, and a question gets an answer.

Expect a short outage while `api` restarts, from about 30 s up to 2 min for the model check and warm-up. Jobs in
flight are retried by the worker (procrastinate).

If the release adds a migration, read it first (`migrations/versions/`). A migration that drops or rewrites data
cannot be undone by a rollback. Only the backup taken in the first step can undo it.

## Roll back
Images for each tag stay on the host, so a rollback needs no build.

**No migration in the bad release:**
```bash
git checkout <old commit>
sed -i "s/^IMAGE_TAG=.*/IMAGE_TAG=<old tag>/" env/prod/.env
dc up -d
```

**The bad release ran a migration:** first take the schema back with the *new* image, which knows the new revision.
Then switch:
```bash
dc run --rm --no-deps api alembic downgrade <old head revision>   # e.g. 0019_retention_ratelimits
# then the three commands above
```
If the downgrade fails, or the migration dropped data, restore the pre-update backup ([restore.md](restore.md)).

## Housekeeping
Old images use disk (~4.5 GB each for the backend). Keep the current tag and the one before it:
```bash
docker image ls everydoc-backend
docker image rm everydoc-backend:<old tag> everydoc-web:<old tag>
```
