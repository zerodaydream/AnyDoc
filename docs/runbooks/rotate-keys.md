# Rotate keys

The pattern for every key: make the new key, put it in `env/prod/.env`, run `dc up -d` (which recreates the containers
whose settings changed), check, then revoke the old key. After a leak, revoke first and accept the downtime.

| Secret | Where to make a new one | Then |
|---|---|---|
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `TAVILY_API_KEY` | Provider console | `dc up -d`; ask a question |
| `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY` | R2 > Manage API tokens (scope: docs bucket) | `dc up -d`; open a document |
| `BACKUP_R2_*` | Same, scoped to the backup bucket | `dc up -d`; `python -m backend.backup run` |
| `SUPABASE_SECRET_KEY` | Supabase > Project Settings > API keys | `dc up -d`; send an invite |
| `SUPABASE_ANON_KEY` | Same | `dc up -d`: the browser reads it from `/api/auth/config` on next load |
| `ADMIN_TOKEN` | `openssl rand -hex 32` | `dc up -d api` |
| `TUNNEL_TOKEN` | Zero Trust > Tunnels > the tunnel > refresh token | `dc up -d cloudflared` |
| `RESEND_API_KEY` | Resend > API keys | `dc up -d` |
| `SENTRY_DSN` | Sentry > project > Client Keys | `dc up -d`; for `VITE_SENTRY_DSN` also `--build web` |
| `POSTGRES_PASSWORD` | See below | |

## Postgres password
Postgres reads `POSTGRES_PASSWORD` only when the data volume is first created. Changing `env/prod/.env` alone locks the
app out. Change it in the database first:

```bash
NEW=$(openssl rand -hex 24)
dc exec postgres psql -U everydoc -d postgres -c "ALTER USER everydoc PASSWORD '$NEW'"
sed -i "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$NEW/" env/prod/.env
dc up -d
```
In-flight connections keep working until they reconnect. `api` and `worker` are recreated with the new URL.

## After a leak
1. Revoke the leaked key at the provider at once.
2. Make and install the new one as above.
3. Check the provider's usage or audit log for use you don't recognise. For R2, also list the buckets for unknown
   objects.
4. Record it in the incident log ([incident.md](incident.md)).
