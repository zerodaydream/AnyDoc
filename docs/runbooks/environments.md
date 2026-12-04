# Environments

Each environment is one folder, `env/<name>/`, holding a git-ignored `.env` (mode `600`). `EVERYDOC_ENV=<name>` picks
it, and `dev` is the default. Any folder under `env/` is a valid name, so a new environment needs no code change.

| Env | Env file | APP_ENV (Sentry tag) | Files bucket | Backups bucket |
|---|---|---|---|---|
| dev | `env/dev/.env` | `local` | `everydoc-dev` | `everydoc-dev-backups` |
| demo | `env/demo/.env` | `demo` | `everydoc-demo` | `everydoc-demo-backups` |
| prod | `env/prod/.env` | `production` | `everydoc-prod` | `everydoc-prod-backups` |

- Each bucket has its own R2 key ("Workers R2 Storage Bucket Item Write", scoped to that one bucket). A dev key can't
  reach demo or prod, and a files key can't reach the backups.
- Sentry has one project per side (`everydoc-server`, `everydoc-frontend`). The environment tag (`APP_ENV`,
  `VITE_SENTRY_ENVIRONMENT`) tells environments apart, and Sentry adds a new environment on its first event.

## Add or refresh an environment
1. Create a Cloudflare API token once (dashboard > My Profile > API Tokens > Create Custom Token) with these account
   permissions:
   - Workers R2 Storage: Edit
   - Account API Tokens: Edit

   Keep the token in your shell only. Never put it in an env file.
2. Easiest: `uv run python -m scripts.provision_env --ui`. It opens a small page on `127.0.0.1` with dev, demo and
   prod presets. Paste the token and press Provision. The token is sent once and is never saved. Or, from a shell:

   ```bash
   export CLOUDFLARE_API_TOKEN=...   # account token from step 1
   uv run python -m scripts.provision_env staging --template prod --share-from dev --app-env staging
   ```

   - The script creates `env/staging/.env` from the template when it is missing.
   - It creates both buckets. A bucket that exists already is kept.
   - It creates one key per bucket and checks a write, read and delete with each key.
   - It writes the `R2_*`, `BACKUP_R2_*`, `STORAGE_BACKEND` and `VITE_SENTRY_ENVIRONMENT` keys.
   - It copies the Sentry DSNs from the `--share-from` env when they are empty.
   - It prints key ids only, never the secrets.
3. Fill in the rest of the new `.env` (database, auth, model keys). Then run
   `EVERYDOC_ENV=staging uv run python -m backend.migrate`.

Running the script again does nothing to keys already set. Pass `--rotate` to create new keys, then revoke the old
token in Cloudflare > R2 > Manage API tokens.

## Start an environment clean
This deletes all data, permanently. Google Drive files are not touched.

1. Drop and recreate the database:

   ```bash
   docker compose exec -T postgres psql -U everydoc -d postgres -c "DROP DATABASE <db> WITH (FORCE)" -c "CREATE DATABASE <db> OWNER everydoc"
   ```

2. Migrate the new database: `EVERYDOC_ENV=<env> uv run python -m backend.migrate`.
3. Empty the files bucket in the Cloudflare dashboard (R2 > bucket > Settings > Delete objects).
