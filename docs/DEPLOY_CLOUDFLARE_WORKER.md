# Deploy the web app to a Cloudflare Worker

The Worker serves the built React app and passes `/api/*` to the backend. The backend (Python, Postgres, workers)
runs elsewhere, from `infrastructure/docker/backend.Dockerfile`. Evidence and limits: `docs/TECHNOLOGY_EVALUATION.md` D26.

## Workers Builds (Cloudflare dashboard, connect GitHub repo)

| Setting | Value |
| --- | --- |
| Project name | `anydoc` (must match `name` in `frontend/web/wrangler.jsonc`) |
| Root directory | `frontend/web` |
| Build command | `npm ci && npm run build` |
| Deploy command | `npx wrangler deploy` |
| Preview command | `npx wrangler preview` |

No build variables are needed: the app reads its Supabase settings from the backend at runtime.

## After the first deploy

1. Worker > Settings > Variables: add `API_ORIGIN` = the backend's public https origin (no trailing path).
   `keep_vars: true` stops later deploys from overriding it.
2. Supabase > Auth > URL configuration: add the Worker URL (or custom domain) to the redirect URLs.
3. Backend: run uvicorn with `--proxy-headers --forwarded-allow-ips '*'` only if the backend is reachable from the
   Worker alone; otherwise client IPs (share-link rate limits) are the Worker's.

## Limits to know

- Request body: 100 MB on Free/Pro domains. Larger uploads fail at Cloudflare before reaching the backend.
- Answers stream (SSE) through the Worker; not yet tested on a live deploy.

## Local check

```
cd frontend/web && npm run build && npx wrangler deploy --dry-run
```
