# Runbooks

Operating EveryDoc in production: one Linux host running `docker-compose.prod.yml`, reached only through Cloudflare
Tunnel. Files are in R2, auth is Supabase, and the database is Postgres in the stack.

| Runbook | When |
|---|---|
| [first-deploy.md](first-deploy.md) | A new server, from nothing to a working site |
| [update-and-rollback.md](update-and-rollback.md) | Shipping a new release, or going back to the last one |
| [restore.md](restore.md) | Restoring the database from a backup, and the monthly restore drill |
| [rotate-keys.md](rotate-keys.md) | Replacing a secret (routine, or after a leak) |
| [incident.md](incident.md) | The site is down, slow, or something looks wrong |
| [environments.md](environments.md) | Adding an environment (buckets, keys, env file), or starting one clean |
| [demo.md](demo.md) | The demo on one 4 vCPU / 8 GB server: swap, the demo override, measuring memory |

## Conventions
Every command runs on the server from the repo folder (`/opt/everydoc`), as the deploy user. Define this alias once
(for example in `~/.bashrc`):

```bash
alias dc='docker compose -f /opt/everydoc/docker-compose.prod.yml --env-file /opt/everydoc/env/prod/.env'
```

- `env/prod/.env` holds every secret. It is never committed, and its mode is `600`. Template: `env/prod/.env.example`.
- `IMAGE_TAG` in `env/prod/.env` is the release that is running: a short git commit. Images are tagged with it, so the
  previous release's images stay on the host for a rollback.
- With `APP_ENV=production`, `migrate`, `api` and `worker` refuse to start on dev defaults or unsafe settings
  (`backend/core/prod_checks.py`). `dc logs migrate` lists each problem by setting name.
- Logs: `dc logs -f --since 30m api worker`. Each container keeps at most 100 MB of logs (5 × 20 MB).

## What holds state
| Where | What | Backed up |
|---|---|---|
| `pgdata` volume | All app data: users, documents, chunks, chats, plans | Daily `pg_dump` to the R2 backup bucket |
| R2 docs bucket | Original files and derived files (content-addressed, immutable) | No: R2's own durability only |
| Supabase | Sign-in identities and passwords | By Supabase |
| `hfcache`, `models`, `clamav_db` | Model and signature caches | No: fetched again when missing |
| `handoff` | Uploads waiting for the worker (an hour at most) | No |
