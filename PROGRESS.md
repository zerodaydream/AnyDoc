# Progress

Read this first every session. Update it last. Dated logs from before 2026-12-04: `docs/HISTORY.md`.

## Current state (2026-12-05)
All work is committed on branch `feature/refinements-for-release` (81 commits ahead of `main`, not merged).

**Formats (milestones).** Each one has extraction, a viewer, citations and tests. Details: `docs/HISTORY.md`, ADRs,
`docs/TECHNOLOGY_EVALUATION.md`.
- M0 research and plan · M1 PDF · M3 TXT/Markdown · M4 DOCX · M5 CSV · M6 XLSX · M7 JSON/JSONL · M8 XML · M9 PPTX ·
  M10 images and scanned PDFs (OCR and vision) · M11 audio (transcription and speakers) · M12 video. All done.
- **M2 (evaluation): blocked.** It needs the owner's evaluation documents in `eval/data/`. Live eval baselines for
  M3–M9 wait on it. Evals for M10–M12 were skipped at the owner's request.
- Never tried on real files: real PPTX decks, scans, recordings and videos (the owner is preparing samples).

**Product features beyond the formats.** Chat with streaming and citations, follow-up questions, web search tool,
Gemini and Groq model picker, transcript corrections, share links (sources or Pro document links), profile page,
live dictation (owner-tested with a real microphone), help page, EveryDoc brand.

**M-Prod (production hardening), 10 parts:**
1. Linux readiness: done.
2. Supabase auth: done (D23).
3. Free/Pro plans and quotas: done (`docs/SUBSCRIPTION.md`). No payment provider yet (Razorpay first, later).
4. a) R2 storage: done (D24); not tried against a real bucket. b) Tenant isolation tests and Postgres RLS: done
   (D32).
5. ClamAV malware scan: done (D34); live-checked with EICAR.
6. Rate limits: done (D33).
7. Retention and account deletion: done (D33). Retention is off by default (`RETENTION_ENABLED`).
8. a) OpenTelemetry: done (D26). b) Sentry: done (D35); live-checked (org `everydoc-ai`, projects
   `everydoc-server` and `everydoc-frontend`). c) Redaction policy: `docs/OBSERVABILITY.md`.
9. Deploy configs, runbooks, backups: done (D36). Waiting on the owner: a real R2 backup run, and the first deploy
   on Oracle.
10. Load and large-file tests: not started.

## Demo on 8 GB (2026-12-05, owner's request)
- `docker-compose.demo.yml` sits on top of the prod stack. It uses project `everydoc-demo` and reads `env/demo/.env`
  (via `!override`, which needs Compose 2.24.4+). It sets `WORKER_CONCURRENCY=1` and `MAX_VIDEO_MB=100`, sizes
  Postgres for 8 GB (with `shm_size` 256m), and caps memory per service. The caps are first guesses.
- `scripts/ops/measure_stack.sh` samples `docker stats` and prints each container's peak memory and CPU.
- Runbook: `docs/runbooks/demo.md` (swap, settings, start, measure, then set the limits).
- Checked: `docker compose config` merges as intended (demo env file, concurrency 1, caps, Sentry tag `demo` in the
  browser). The script was run on a test container.
- Not verified: the stack running on 8 GB, the real peaks, and whether a job killed by a memory cap is retried.
- Owner to do: add `PUBLIC_HOST`, `IMAGE_TAG` and a 48-hex `POSTGRES_PASSWORD` to `env/demo/.env`. Set
  `CLIENT_IP_HEADER` to `cf-connecting-ip` (the stack overrides it anyway).

## Ask about a selection (2026-12-05, owner's request, Pro; ADR-0017)
- Drag over text in any viewer, or draw an area on a PDF page, image, slide or video frame. A floating
  "Ask about this" button by the pointer (Enter or click) puts the selection on the composer as a chip. The next
  question is sent with it; the bubble shows it after. Free accounts see a Pro badge, which opens the plans page.
- Backend: `AskIn.selection` (`backend/answering/selection.py`), with a Pro gate (`Limits.ask_selection`). The
  selected text picks the blocks it covers, which go first (`selected="true"`, `<reader_selection>`). The rest of
  the document supports them. An area with under 40 chars of text is read by vision (`vision.read_region`) and
  cites the area itself (`fixed_location`). `messages.selection` is in migration 0020. The picture is never stored.
- Owner decisions: vision for text-less areas, selection first with the document as support, floating button,
  one region, Pro only.
- Tests: `backend/tests/test_selection.py` (7 tests) and `frontend/web/src/features/selection/selection.test.tsx`
  (8 tests). Full suites: backend 822 passed; frontend 374 passed. `tsc`, `eslint`, `ruff` and `vite build` are
  clean. mypy shows only the 2 old `test_dictation.py` errors.
- Already failing before this work: `test_config.py::test_env_examples_list_every_secret` finds 1 env example and
  wants ≥ 2.
- Not verified: real browsers (drag, CSS highlight, crop from pdf.js canvas and video), a real vision model on a real
  crop, PDF zoom while an area is outlined (pdf.js may drop the outline).

## Part 9, done (2026-12-05)
- From the repo audit (2026-12-04):
  - nginx body limit raised to 520m;
  - the image's cache folders are owned by `app` and the compose volumes mount there;
  - `.dockerignore` trimmed;
  - one npm lockfile;
  - viewer CSS split per format;
  - this file shortened.
- `docker-compose.prod.yml`: one host, no published ports, behind Cloudflare Tunnel (`cloudflared`).
  - One backend image per `IMAGE_TAG` (the git commit), so a rollback is the old tag.
  - Log caps, health checks, `restart: unless-stopped`.
  - Template: `env/prod/.env.example`.
- `backend/core/prod_checks.py`: with `APP_ENV=production`, migrate, api and worker refuse to start on:
  - a dev or short DB password;
  - non-Supabase auth;
  - non-https URLs or origins;
  - storage other than complete R2;
  - no clamd, no client IP header, a short admin token, or no LLM key.
  - Backups, Sentry, email and plans being off are warnings only.
- `backend/backup/`: daily `pg_dump` at 02:47 UTC (worker periodic task, `BACKUP_ENABLED`) to its own R2 bucket.
  - Each dump is checked after upload. Pruning (14 days, never the newest 3) runs only after a good upload.
  - CLI: `python -m backend.backup run | list | restore <name|latest> [--target] [--clean]`.
  - Restore creates the `everydoc_app` role and runs in one transaction. It refuses a target that has a schema,
    unless `--clean` is passed.
  - The image gains `postgresql-client` 17.
- Restore tried for real in the image: the dev DB was restored into a fresh DB with the same counts, RLS, grants and
  pgvector.
- Runbooks in `docs/runbooks/`: README (conventions, what holds state), first deploy, update and rollback, restore
  (with a monthly drill), rotate keys, incident checklist.
- Not verified: a real R2 upload, the prod stack on Oracle, the tunnel. Cloudflare's 100 MB body cap (Free and Pro)
  will very likely refuse videos over 100 MB through the tunnel, which needs chunked uploads or a plan decision.

## Per-environment buckets (2026-12-05, owner's request)
- `scripts/provision_env.py <env>` sets up an environment:
  - It creates `env/<env>/.env` from a template when the file is missing.
  - It creates the buckets `everydoc-<env>` and `everydoc-<env>-backups` through the Cloudflare REST API.
  - It creates one bucket-scoped key per bucket, checks each key with a write, read and delete, then writes the
    `R2_*`, `BACKUP_R2_*`, `STORAGE_BACKEND=r2` and `VITE_SENTRY_ENVIRONMENT` keys.
  - It copies the Sentry DSNs from another env when they are empty.
  - It needs `CLOUDFLARE_API_TOKEN` in the owner's shell only. Runbook: `docs/runbooks/environments.md`.
  - `--ui` serves `scripts/provision_ui.html` on 127.0.0.1, with dev, demo and prod presets. A per-run secret in the
    URL keeps other local pages out. Smoke-tested: 403 without the secret, bad names refused, a bad token stops at
    the bucket step, and the env file is left unchanged.
- Dev moves from Google Drive to R2. Sentry keeps one project per side, and the environment tag tells envs apart.
- Data wiped (approved): the dev DB `everydoc` (1 user, 26 docs) and the demo DB `everydoc_demo` (1 user, 9 docs)
  were dropped and migrated again to `0019`. The 6 objects in R2 `everydoc-demo` were deleted. Google Drive was not
  touched. The test DBs `everydoc_test`, `everydoc_e2e` and `everydoc_m10e2e` were dropped too (tests recreate
  `everydoc_test`).
- Provisioned all three (owner ran `--ui`): 6 empty buckets, 6 keys. Each key opens its own bucket, and 0 of 30
  attempts against other buckets got in. Dev's storage round trip through `R2Storage` works. Sentry DSNs are in all
  three envs, tagged `local`, `demo` and `production`.
- Owner to do: revoke the old shared key `1ccc39…` and delete the provisioning token. Fill the rest of
  `env/prod/.env` before the first deploy.

## Config standardised (2026-12-05, owner's request)
- Env files live in `env/<name>/`:
  - `env/dev/.env` (was `./.env`) is git-ignored.
  - `env/demo/.env` (was `stack.env` until 2026-12-05, git-ignored) is the demo's only env file: stack and app.
  - Committed templates: `env/dev/.env.example` and `env/prod/.env.example`.
  - `EVERYDOC_ENV=<name>` reads `env/<name>/.env` (default dev). Any folder under `env/` is a valid name.
    `EVERYDOC_ENV_FILE=""` means no file (containers, tests).
- Every `Settings` field is required, with no code defaults:
  - The 117 non-secret keys are in `backend/config.json`, which must exist.
  - The 18 secrets come from the env file or the process environment (empty = off). Templates list them all (tested).
  - A missing key stops startup, naming the keys and never their values.
  - `RATE_LIMITS` in code became `RATE_LIMIT_NAMES` (the names routes use). The table lives only in config.json.
- Tests write their own config at session start: the real `config.json` plus `TEST_CONFIG` overrides in
  `conftest.py`, which hold the old code-default baselines.
- `var/.env.bak-pgpass` deleted (owner's OK).
- Stack-only keys still in `env/dev/.env` (`DEMO_HOST`, `POSTGRES_PASSWORD`, `TUNNEL_TOKEN`,
  `SUPABASE_POSTGRES_DB_PASSWORD`) look like demo leftovers; the owner decides whether to move them.

## Open items (not blocking)
- The owner's accounts and keys: Resend (plus domain verification), an R2 bucket, `SUPABASE_SECRET_KEY` on the
  server, Razorpay later.
- Sentry browser source maps (they need `@sentry/vite-plugin` and a build-time token): unreadable production browser
  stack traces until then.
- Not checked in a real browser: the profile danger zone, the restore screen, "Deletes in N days", and the split
  viewer CSS. There is no Playwright browser or Chrome on this machine.
- mypy: 2 errors already in `backend/tests/test_dictation.py`.
- Uploads over 100 MB through Cloudflare (Free and Pro cap): needs chunked uploads, or a plan change (D36).
- The LangSmith workspace switch "Disable Extended Trace Retention" should be turned on for production.
