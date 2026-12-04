# Progress

Read this first every session. Update it last.

## Current state (2026-12-02)
- M0 — done (research, plan; owner answered clarifications).
- **M1 — Foundation + PDF vertical slice: built and tested, awaiting owner review.**
- M2 — blocked until the owner supplies evaluation documents in `eval/data/`.
- **M3 — TXT/Markdown: built and tested; live Gemini eval baseline still to run.** Owner chose (2026-11-26) to do
  M3 ahead of M2 because M2 is blocked.
- **M4 — DOCX: built and tested, committed on `feature/m4-docx`; live-model eval baseline still to run.**
- **M5 — CSV: built and tested, committed on `feature/m5-csv`; live-model eval baseline still to run.**
- **M6 — XLSX: built and tested, committed on `feature/m6-xlsx` (branched from m5); live-model eval baseline still
  to run.** Owner decisions (2026-11-28): formulas without a saved result are computed (own engine, evidence D14);
  hidden sheets/rows/columns are read and labelled.
- **M7 — JSON / JSON Lines: built and tested, committed on `feature/m7-json` (branched from m6); live-model eval
  baseline still to run.** Owner decisions (2026-11-29): JSON Lines included; comments and trailing commas accepted
  (labelled JSONC); viewer opens as a tree, Raw as a toggle, "make the viewer understand everything clearly".

- **M8 — XML: built and tested on `feature/m7-json`, uncommitted (awaiting owner approval); live-model eval
  baseline still to run.** Owner decisions (2026-11-29): generic XML only; repeated elements are tables; viewer like
  JSON; prose gets a Reading view opened by default.

- **M9 — PPTX: built and tested on `feature/m8-xml`, uncommitted (owner handles git); live-model eval baseline still
  to run; real decks not tried yet (owner preparing samples).** Owner decisions (2026-11-30): no compromise between
  fidelity and exact highlighting; index everything a deck holds; slide viewer with `<` / `>` buttons, "impress me".

- **M10 — Images + scanned PDFs: built and tested on `feature/m10-ocr`, uncommitted (awaiting owner approval); evals
  skipped at the owner's request; real scans and live vision not tried yet.**

- **M11 — Audio: built and tested on `feature/m10-ocr`, uncommitted (awaiting owner approval); evals skipped at the
  owner's request; real recordings not tried yet.** Owner decisions (2026-12-01): speaker labels in M11;
  `.mp3 .wav .m4a .flac .ogg .opus .webm`; evals skipped; "implement it elegantly".

- **M12 — Video: built and tested on `feature/m11-audio-v2`, uncommitted (awaiting owner approval); evals skipped
  at the owner's request; real videos not tried yet.** Owner decisions (2026-12-01, chosen ahead of M2, which stays
  blocked, and M-Prod): speech + on-screen text (OCR of scene frames) + labelled AI vision for frames without text;
  500 MB and 60 min for video, audio lowered to 60 min too; `.mp4 .mov .m4v .webm .mkv`; evals skipped; no MoviePy;
  "implement it elegantly".

- **M-Prod — Production hardening: in progress (started 2026-12-02, ahead of M2; evals still skipped).** Owner
  scope: all 10 parts, one at a time — (1) Linux readiness, (2) real auth (Supabase Auth, D23), (3) tenant isolation
  tests, (4) Cloudflare R2 storage, (5) ClamAV malware scan, (6) app rate limits, (7) retention/deletion, (8) Sentry +
  OpenTelemetry + LangSmith redaction policy, (9) deploy configs/runbooks/backups (deploy-ready only, no cloud spend),
  (10) load + large-file tests. Parts 4b (tenant isolation + RLS), 6 and 7 committed; part 5 (ClamAV) committed; parts 8b + 8c (Sentry,
  redaction policy) committed, live-verified. **Part 1 done and pushed. Part 2 (auth) built and tested,
  uncommitted, awaiting owner review.**

## M-Prod parts 8b + 8c — Sentry error reports, redaction policy (2026-12-04, D35, committed: 722586e, then the live fixes)
- **Policy**: `docs/OBSERVABILITY.md`. It lists, per destination (logs, OTel, LangSmith, Sentry backend and
  browser), what is sent and what never is. It also covers the content-tracing exception, rules for code, retention
  and deletion, regions, and what to do if content leaks.
- **LangSmith enforcement** (`observability/tracing.py`):
  - `TRACE_CONTENT` is honoured only when `APP_ENV=local`. Elsewhere it is ignored and the process logs
    `trace_content_ignored` at start. This matters because `backend/config.json` has `TRACE_CONTENT: true` for dev.
  - `Content` is now dropped at any depth in a shape (it was top level only).
  - A static test checks every `@traced` shape: a text-named value (`question`, `reply`, `filename`, …) must be
    `Content`.
- **Sentry backend** (`observability/errors.py`, `SENTRY_DSN`; off when empty), in the API and the worker:
  - Default and auto integrations are off (`google_genai` would record prompts). Only Logging, Asyncio, Threading,
    Excepthook, Dedupe and Atexit run. Every `data_collection` field is off; no frame variables or source lines.
  - Events carry the exception type, stack frames, our log name and its id extras, request id, role, environment
    and release. Messages, request data, user and other libraries' log text are dropped. Breadcrumbs come only from
    `backend.*` loggers.
  - A crashed request now logs `unhandled_error` inside the request-id middleware, so the report and the logs share
    an id.
  - Bug fix: `migrations/env.py` called `fileConfig()`, which by default disables every logger that already exists.
    Any process running migrations in-process (the tests do) silently lost all `backend.*` logs and their reports.
    Now `disable_existing_loggers=False`.
- **Sentry browser** (`frontend/web/src/lib/errors.ts` + `sentry.ts`, `VITE_SENTRY_DSN` build arg):
  - Loaded lazily only with a DSN (32 KB gzip chunk; none without).
  - No default integrations: global handlers, linked errors and dedupe only.
  - Events are scrubbed the same way, and the page path is tokenised (`/s/:token`).
  - The web Dockerfile and compose pass the `VITE_SENTRY_*` args. Both lockfiles are updated.
- Tests:
  - Backend 785 passed + 1 skipped; frontend 366; ruff, tsc, eslint clean; mypy only the 2 errors already in
    `test_dictation.py`.
  - `test_errors.py` (5): no message, variable, share token or library text; request id on a crash; only the chosen
    integrations run.
  - `test_tracing.py` (+4): content dropped at depth, ignored outside local, the static check, and that the check
    catches a leak.
  - Frontend `errors.test.ts` (2) and `sentry.test.ts` (1, end to end through the SDK with a stubbed fetch).
- **Live (2026-12-04)**: the owner created the org `everydoc-ai`. Through Sentry's agent handoff I installed the
  Sentry CLI (4.0.1, `~/.local/bin`, without its agent skills) and created `everydoc-server` and
  `everydoc-frontend`. Their DSNs are in `.env`, and `vite.config.ts` now reads the root `.env`
  (`envDir: '../..'`; Vite exposes only `VITE_*`).
  - A test error from the running API (`EVERYDOC-SERVER-1`) and a frontend SDK event (`EVERYDOC-FRONTEND-2`)
    arrived with no message, marker or token.
  - Found and fixed live:
    - The `role` tag is now on the global scope.
    - Sentry derived a city from the connecting IP. Now both scrubs send `user: {ip_address: null}`, the browser has
      `dataCollection.userInfo: false`, and both projects have IP scrubbing plus a `$user.geo.**` remove rule.
      Re-checked: `geo: {}`.
- Not verified:
  - The LangSmith EU endpoint.
  - React render errors in a real browser: no Playwright browser or Chrome here.
  - Readable production browser stack traces: no source-map upload yet; it would need `@sentry/vite-plugin` and
    `SENTRY_AUTH_TOKEN`.

## M-Prod part 5 — Malware scan with ClamAV (2026-12-04, D34, committed)
- `backend/moderation/malware.py`: each upload is streamed to clamd (INSTREAM over TCP, our own ~90-line asyncio
  client, no new dependency) in the worker, after it is fetched and before any parser or the sandbox sees it.
  - Clean: reading goes on.
  - `stream: <name> FOUND` → `malware_found`.
  - `Heuristics.Limits.Exceeded…`, a size-limit error, or a file over `CLAMD_STREAM_MAX_MB` → `scan_incomplete`.
  - Both keep nothing, like the moderation refusals (`pipeline.REFUSED`): original deleted, names blanked, audit
    `document.blocked` with `{"reason": code}`, quota given back. The conversation shows the refused-file dialog.
  - Unreachable, timeout or `… ERROR` → retried (`ScannerUnavailable`, a `TransientError`), never skipped.
- Worker retries: `ingest_task` now tells `ingest` when it's the last attempt (procrastinate `job.attempts` reached
  `RETRIES`=4). A transient failure then fails the version with `unavailable` and gives the quota back. This fixes a
  bug: before, an outage that outlasted the retries left the document "queued" forever.
- Shared document links serve only `ready` versions, so never a file still being scanned, or one refused later.
- Reuse of an identical upload's index requires a twin built while scanning was on (`reuse.stamp` includes it).
- Config: `CLAMD_ADDRESS` (empty = off; the worker logs `malware_scan_off` at start), `CLAMD_TIMEOUT_S` 300,
  `CLAMD_STREAM_MAX_MB` 520. A settings check refuses a stream limit below the largest upload.
- Compose: a `clamav` service (`clamav/clamav-debian:1.5`, amd64 + arm64) in profiles `full` and `scan`, port
  127.0.0.1:3310 only, `clamav_db` volume. Its clamd.conf is set through `CLAMD_CONF_*` env: stream and file size
  520M, scan size 1500M, `AlertExceedsMax yes`, `ConcurrentDatabaseReload no`. The full-stack worker gets
  `CLAMD_ADDRESS=clamav:3310`. Native dev: `docker compose --profile scan up -d clamav`, then
  `CLAMD_ADDRESS=127.0.0.1:3310`.
- Tests: `test_malware.py` (19). Covers protocol framing against a fake clamd (multi-chunk), every reply kind, size
  pre-check, errors, silence and unreachable all retried, off mode, the config check, the reuse stamp, an infected
  upload refused before any parsing and keeping nothing, a clean upload scanned then ready, and a scanner outage
  retried then failed cleanly. Plus a share test (non-ready version not served) and a frontend `REFUSED` test.
- Live check 2026-12-04 (ClamAV 1.5.5, signatures 28197, Docker on the M2 with 3.8 GiB): clamd answered PONG
  about 30 s after start, using about 1.0 GiB RAM. The `CLAMD_CONF_*` values were confirmed in the container's
  clamd.conf.
  - EICAR → `malware_found`, both bare (0.64 s) and inside a zip.
  - Clean text, a random 200 MB file (7.3 s, clean) and attention.pdf (2.2 MB) passed. The PDF took 10.3 s on its
    first scan and 0.06–0.29 s after that.
  - 243 API, moderation, PPTX, XLSX, video and share tests passed with every upload going through the live clamd.
    No false refusals.
- Not verified: scan time for a 500 MB real video, large real-world Office files (only generated test files ran),
  RAM during a daily signature reload.

## M-Prod parts 6 + 7 — Rate limits, retention, account deletion (2026-12-04, D33, migration 0019, committed e24336b)
Owner decisions (2026-12-04):
- Warnings by email: an email provider now (Resend).
- Account deletion keeps a 7-day grace period with restore.
- Retention is built but off by default (`RETENTION_ENABLED`).
- The owner tested dictation with a real microphone: works.

**Part 6, rate limits.**
- `security/ratelimit.py` now counts fixed windows in Postgres (an UNLOGGED `rate_limits` table, hashed keys). The
  count is shared by every process.
- `RATE_LIMITS` in config.json LIMITS holds 16 named limits. Routes take `Depends(per_user(name))` or
  `Depends(per_ip(name))`.
- Limited per user: upload, ask, writes, share creation, corrections, avatar, feedback (20/d, replaces the old
  hand-written count), dictation, account.
- Limited per visitor: sign-in, recover, username check, auth session, and public share pages, files and downloads.
- A 429 carries `Retry-After` and `retry_after`.
- `CLIENT_IP_HEADER` sets where the visitor IP comes from. nginx now overwrites `X-Real-IP`, and compose sets
  `CLIENT_IP_HEADER=x-real-ip`. This fixes a bug: before, every visitor behind nginx shared one IP.

**Part 7, retention and deletion.** New package `backend/lifecycle/`.
- `retention.py`:
  - `documents.last_opened_at` is bumped at most daily when a conversation is opened, a question asked or the
    document fetched. Opening clears any warning.
  - One rule, `scheduled()`: Free documents go 90 days after last opening. A paid plan keeps them, plus 30 days
    after it ends. Never sooner than 14 days after the warning.
  - The daily sweep sends one email per owner and marks the documents warned. A failed send isn't marked, so
    nothing is deleted without a warning.
  - After the 14 days the sweep deletes, re-checking first that the document wasn't opened since the scan.
  - The document list shows "Deletes in N days".
- `account.py`:
  - `POST /api/account/delete` with `{"confirm": "delete"}` locks the account (every route answers 423
    `account_pending_deletion`; `/api/me`, sign-in and restore still work), hides its share links, and emails the
    date.
  - `POST /api/account/restore` cancels it.
  - The daily purge deletes the Supabase identity first; a failure means retry next run, with no data touched. Then
    it deletes every row in every table with `owner_id`, generically, so a new table can't be missed, keeping one
    `account.purged` audit row (ids and counts only).
  - Then it removes files no other account uses, and sends a final email.
- `maintenance.py`: a procrastinate periodic task, daily at 03:17 UTC, on a new `maintenance` queue the worker now
  listens to. It runs account purges, retention, expired share links, usage counters over 40 days old (daily) or a
  year old (monthly), and old rate windows. One failing step doesn't stop the others.
- `backend/notify/email.py`: Resend over httpx, with an idempotency key per message. It skips (and logs only the
  kind) without `RESEND_API_KEY`.

**UI.**
- Profile danger zone: Delete account opens a dialog listing what goes; its button stays disabled until "delete" is
  typed.
- Afterwards, and at any sign-in while pending, a restore screen shows the date, Restore account and Sign out.
- `/api/auth/config` sends `deletion_grace_days`.

**Tests.**
- `test_ratelimit.py` (6) and `test_lifecycle.py` (11): the date rule, warn then delete, no delete without a
  warning, paid plans kept, lock/restore, a full purge leaving no rows while sparing another owner's shared file,
  identity-first ordering, the daily sweeps, and step isolation.
- Frontend: dialog, pending screen, gate flow, `deletesIn`.
- Backend 756 passed + 1 skipped; frontend 362; ruff, eslint and tsc clean; mypy --strict clean apart from 2 errors
  already in `test_dictation.py`.
- Migration 0019 applied to the dev DB.

**Not done / not verified.**
- No live Resend send (needs an account, a key and a verified everydocai.com domain).
- No real Supabase user deleted.
- UI not checked in a browser.
- Another tab open during a deletion request gets 423 errors until reload.
- Limiter cost under load is untested (part 10).

## M-Prod part 4b — Tenant isolation tests (2026-12-04, branch `feature/dictation-feature`, committed e72a0e1 + 0e53b31)
- `backend/tests/test_isolation.py` (6 tests):
  - **Table guard:** every table has `owner_id` + `workspace_id` unless it is listed in `UNSCOPED` with a reason
    (invites, users, workspaces, profiles, subscriptions, usage).
  - **Route guard:** every OpenAPI route is either in `FOREIGN_ID` (takes an owner's id) or in `NO_FOREIGN_ID`
    (caller's own account, public token, admin-global). So a new route fails until it is classified.
  - **Matrix:** an intruder calls every `FOREIGN_ID` route, including admin delete with the token, on another
    owner's document, session, question, answer and share. Each reply must equal the reply for a random missing id
    (404, no existence oracle). Foreign ids smuggled into the intruder's own session (`replace_from`, `rewrite_of`,
    feedback, share `message_id`) are refused. The owner's view is unchanged afterwards.
  - **Retrieval:** lexical, vector, closest-blocks and `retrieve` return nothing for another owner's version.
  - **Same bytes from two owners:** one stored file, no index reuse across owners (`find_twin`), and one owner's
    delete keeps the other's file.
  - **Picture as document + avatar:** either delete keeps the other's bytes.
- **Bug fixed (cross-tenant):** storage keys are content hashes shared across owners and tables. But
  `api/profile.py` counted only avatars, `core/purge.py` only versions, and blocked-file deletion in
  `ingestion/pipeline.py` only originals. So removing an avatar deleted another user's identical document file, and
  the reverse. Now one check, `core/purge.py:key_in_use`, covers originals, renditions and avatars and is used by all
  three. The test fails without the fix (verified). A mutation check that drops the owner filter in
  `api/documents.py:_load` is caught by the matrix.
- Backend 736 passed + 1 skipped; ruff clean; mypy --strict clean apart from 2 errors already in `test_dictation.py`.
- Committed as `e72a0e1`.
- **Then RLS (D32, migration 0018, uncommitted):** the database enforces isolation too.
  - Every owner table has RLS enabled and forced. Each transaction runs as `everydoc_app` with the owner's scope.
    No scope sees no rows.
  - `core/db.py` provides `tenant_session` and `system_session`. `session_dep` moved to `security/auth.py` and is
    bound to the caller's principal.
  - Routes with no user (public shares, login, recover, username check, admin invites and plans) use
    `system_session_dep`.
  - Cross-owner work uses `system_session`, allowed only in the modules listed in `test_isolation.py:SYSTEM_SCOPE`.
  - The worker runs `ingest` as the version's owner. `key_in_use` opens its own system session, so it sees every
    owner's references.
  - New tests: RLS is forced on every table; raw SQL without an owner filter sees, changes and deletes nothing, and
    cannot insert in another owner's name; an unscoped session sees nothing; system scope stays inside the allowlist.
  - The `_load` mutation still returns 404 with RLS in place.
  - Migration round trip (downgrade, then upgrade) verified on the test DB.
- **Run `uv run alembic upgrade head`** (0016–0018) on the dev DB. Production: the migration user needs CREATEROLE,
  or an admin creates `everydoc_app` first (D32).
- Backend 739 passed + 1 skipped; ruff clean; mypy --strict clean apart from 2 errors already in `test_dictation.py`.
- Not done: the dictation socket (per-person, stores nothing), `EXPLAIN` of policies on production-size data,
  CREATE ROLE on the real production Postgres.

## Live dictation in the composer (2026-12-04, branch `feature/new-chat-redesign`, uncommitted)
- Mic button beside send. While dictating, the composer shows the live text (read-only), and its bottom row becomes
  a waveform, a timer, ✕ cancel (Esc) and ✓ done (Enter). Done puts the text in the draft without sending it.
- Backend: `WS /api/dictation` (`api/dictation.py`), `transcription/live.py` (Parakeet re-decodes the current phrase
  every 0.3 s; VAD seals phrases; short dictations decoded again whole on stop). Config `DICTATION_*` (AUDIO section).
  Evidence D31. nginx has a WebSocket block; the Vite proxy has `ws: true`.
- Tests: `test_dictation.py` (fake VAD + decoder: phrases, limits, socket protocol, one per person, auth, flag) and
  `DictationBar.test.tsx`. Real-model run measured in D31.
- **Not tried yet:** a real microphone in a browser (owner to try), Safari/Firefox. The design image sent was the
  follow-ups screenshot, so the bar follows the composer's existing style.

## Retrieval + web search review fixes (2026-12-04, branch `feature/new-chat-redesign`, uncommitted)
- **Web search only on the model's own `web_query`:** the raw-question fallback is gone (it sent "what does section 4
  say?" to the web). Prompt narrows `web_query` to general knowledge the document lacks. The web answer model gets
  the follow-up's standalone question, not "and why?".
- **Vector search exact per version:** migration 0017 drops the global HNSW index (pgvector filtered its ~40 candidates
  after the scan, so with many documents a version's chunks were missed). **Run `uv run alembic upgrade head`.**
- **Budget-filled hybrid:** `retrieval_top_k` removed; RRF hits (100 per search) are taken best first until
  `FULL_CONTEXT_TOKEN_BUDGET` is full, then neighbours, then trimmed. Default budget 120k → 30k (config.json,
  .env.example): small docs still go whole, big docs get ~30k tokens of best passages instead of ~4k.
- **Table planner starts with routing** (no longer after routing + retrieval). Tavily reuses one HTTP client.
- Dead fields removed: `Retrieved.ranked_block_ids`, `SearchHit.score`, `WebResult.search_queries` (+ frontend type).
  Chunk/Block lookups in the retriever are now owner-scoped.
- Checked, no change: Tavily `chunks_per_source` works on `basic` depth (docs.tavily.com, read 2026-12-04).
- Not done: eval of the 30k budget (M2 still blocked); `EXPLAIN` on production-size data.

## Follow-up questions + answer fixes (2026-12-04, branch `feature/latex-answers`, uncommitted)
- **Follow-ups replace the suggestion line:** `AnswerOut.followups` (up to 3 questions written as the reader would ask
  them, at most 12 words, answerable from the document) replaces `suggestion`. The engine tidies them (whitespace,
  empties, case-insensitive repeats, 3 max, 160 chars each), streams a `followups` event, and stores them in
  `messages.followups` (JSONB, migration 0016, **not yet applied: run `uv run alembic upgrade head`**). Older rows keep
  their `suggestion`, still shown with the lightbulb. UI (`Followups.tsx`): one stem with a rounded branch and arrow
  to each question, under the latest finished answer only, dotted underline on hover, a click asks it.
- **Equations:** whole equations written inline (relation + `\frac`/`\sum`/`\prod`/`\int`/`\lim`) are boxed as
  displayed math (`isEquation`); prompt says inline is only for symbols and short terms. Closing punctuation after
  `\]` goes inside the box with the citation pills. `\label{…}` is stripped (KaTeX has no cross-references).
- **Links + layout:** bare `http(s)://` addresses in answers become links (`bareUrl`: trailing sentence punctuation
  and unbalanced brackets dropped, host must have a dot). Chat column 70ch → 78ch, padding/gaps tightened.

## Upload screening (2026-12-04, branch `feature/upload-moderation`, committed)
- Owner decisions: screen every upload first, under the hood (no "checking" stage). A refused file keeps nothing, and
  the user sees one dialog. Evidence D28.
- `backend/moderation/`: `samples.py` (format modules make small JPEG samples in the sandbox), `classifier.py`
  (Falconsai ViT int8 ONNX, pinned and checksummed, fetched on first use), `screen.py` (max score >=
  `MODERATION_THRESHOLD` 0.85 raises `InvalidFile("content_blocked")`; logs/traces get the verdict and top score
  only). Config section `MODERATION` (enabled, threshold, max 32 pictures).
- `ExtractResult.pictures` is filled by: image (each frame), PDF (`pdf/pictures.py`: largest images per page, or a
  page render), DOCX/PPTX/XLSX (`ooxml.media_pictures`), video (every kept frame).
- Pipeline: screening runs right after extraction, before vision, renditions and indexing. On block,
  `forget_blocked` deletes the original (unless an identical upload uses it), blanks filename/title/meta, and writes
  audit `document.blocked`. The quota is given back.
- API: blocked documents are hidden from the list, `/file` returns 404, and retry is refused.
- Frontend: `BlockedFileDialog`. When the document has `content_blocked`, the conversation view shows it, and closing
  it deletes the conversation and the document.
- Images-only DOCX/PPTX/XLSX are screened (not refused as empty first). Animated GIF/WebP/APNG: up to 16 later
  frames screened. Model download verified into a fresh dir (checksum OK).
- Tests: backend 711 passed + 1 skipped (12 new in `test_moderation.py`; conftest stubs the classifier as clean).
  Frontend 319 passed. ruff, format, mypy --strict and tsc are clean. Real model checked on benign PDF/DOCX samples
  (scores <= 0.021).
- Not done: text moderation, CSAM hash matching (owner/legal), audio, vector pictures, embedded files. Detection on
  real explicit images is unverified (no int8-vs-reference comparison yet). Threshold calibration is pending. Video
  is screened only after transcode + speech (~20 min on 60 min). Other failed files keep an unscreened original.

## PDF fix: characters outside the BMP (2026-12-04)
- arXiv `main.pdf` failed with `UnicodeEncodeError`. PDFium returns math italic letters (𝑥) as UTF-16 surrogate
  halves. `backend/extraction/pdfium_text.char_at` joins them (a lone half becomes U+FFFD). Used by the PDF extractor
  and `pptx/align.py`. Tests: `test_pdfium_text.py`. Not checked: viewer highlight offsets on lines with such
  characters (Python counts 1, JS counts 2).

## Profile page v1 (2026-12-04, owner: "we will be constructing this slowly")
- Logo (sidebar and phone header) opens a new conversation, like "New conversation".
- Pointer cursor on buttons, menu items, tabs, radios, selects and labels (Tailwind v4 removed it); disabled buttons
  show not-allowed. Base-layer rule in index.css, so `cursor-*` utilities still win.
- Clean URLs: /, /c/<id>, /help, /profile, share links /s/<token>?theme=… (were #/…). index.html rewrites old #/ links
  (sent share links, bookmarks) before anything reads the address; Supabase #access_token returns are untouched.
  nginx and Vite already fall back to index.html. Checked live: paths load, old #/ chat and share links redirect,
  share theme kept.
- Sidebar account row (picture, name, usage) opens `#/profile` (`features/profile/ProfilePage.tsx`, `ui.profile`);
  sign-out icon stays beside it. Page: account card (picture, email, plan + usage, Plans/Upgrade), Contact us form
  (Feedback | Support, 4000 chars), Sign out.
- Profile picture: browser crops to a 256 px square and re-encodes (WebP, PNG on Safari; drops EXIF) →
  `PUT /api/profile/avatar` (≤ 1 MB, PNG/JPEG/WebP by magic bytes; SVG/GIF refused) → storage (R2 in the demo);
  `GET` (cookie auth for `<img>`, nosniff) / `DELETE`; `/api/me.avatar` = version. `Avatar` falls back to the initial.
- `POST /api/feedback` → `feedback` table (owner-scoped, text never logged, 20/day/user). Read with SQL for now (no
  admin screen yet). Migration `0015_profile_feedback` (tables `feedback`, `profiles`); applied to dev + demo DBs.
- Composer no longer shows the file name chip (owner: unnecessary).
- "You can also write to us at …" under the form: `CORE.SUPPORT_EMAIL` in config.json (everydoc.ai@gmail.com), served by
  `/api/auth/config`; empty hides the line.
- Tests: backend 699 + 1 skipped (6 new), frontend 316 (3 new); ruff, mypy --strict, tsc, eslint, build pass.
  Not tried on a phone: picture upload from iPhone Photos (HEIC decode is Safari's).

## Phone drawer fix (2026-12-04)
- Sidebar hide button in the phone drawer toggled the desktop setting, so the drawer never closed (owner: iPhone 16 Pro).
  Now `Sidebar onClose` closes the drawer; 40 px tap target on phones. Drawer slides (300 ms, iOS-style curve) with a
  fading backdrop; desktop collapse uses the same curve and fades its content. Reduced motion: no animation.
  2 new tests (`Sidebar.test.tsx`); 313 vitest, tsc, eslint, build pass. Not tried on a real iPhone.

## Fluid UI scale (2026-12-04)
- 211 app `text-/leading-[Npx]` classes → rem; root font-size fluid (16 → 21 px with window width, raised once at
  owner request); body 0.875rem. Logo drawn in rem; sidebar wordmark 28 → 32.
- Text-like viewers (text, Markdown, JSON, XML, audio/video transcript) draw 100% zoom × the UI scale
  (`viewers/core/useUiScale.ts`); fit-to-width viewers unchanged.
- Composer menus (Thinking, Model) portalled and clamped to the window (were clipped in a narrow chat pane).
- tsc, eslint, 311 vitest, build pass; sign-in screenshot at 1207×935 (root 19.4 px) and 390 px phone (16 px, unchanged).
  Not screenshot (needs sign-in): sidebar, menus, transcript.

## Rebrand: AnyDoc → EveryDoc (2026-12-03, owner decision, uncommitted, branch `feature/rebrand-everydoc`)
- Why: "AnyDocs AI" is taken. Domain `everydocai.com` bought (Cloudflare Registrar). UI name **EveryDoc**; page
  title "EveryDoc AI — …" plus a meta description for search; ids `everydoc` / `EVERYDOC_` (`EVERYDOC_CONFIG_FILE`,
  `EVERYDOC_ENV_FILE`, cookie `everydoc_session`, localStorage `everydoc.*`, OTel `everydoc-api|worker`, LangSmith
  `everydoc-{APP_ENV}`, Python project `everydoc`, compose project / DB / role `everydoc`).
- Kept on purpose: Drive app properties `anydoc_key` / `anydoc_root` (stored on existing Drive files). The repo folder
  is still `AnyDoc/` (Claude memory and graphify are keyed by its path); rename it by hand if wanted.
- Local migration done: Postgres role + DBs renamed (`everydoc`, `everydoc_test`, `everydoc_e2e`, `everydoc_m10e2e`),
  data copied to volume `everydoc_pgdata` (old `anydoc_pgdata` kept as a backup), `~/.cache/anydoc` → `~/.cache/everydoc`,
  `.env` DATABASE_URL and LangSmith ids updated. Browser prefs (theme, model, sidebar) reset once; users sign in again.
- Tests: backend 690 passed + 1 skipped, frontend 311, build ok; ruff, ruff format, mypy --strict clean.
- Outside the repo (owner): Supabase project name + email templates, Google OAuth consent screen app name, GitHub repo
  name, LangSmith project.
- New brand mark from the owner's `docs/brand/everydoc-ai.svg`: `components/Logo.tsx` rewritten (old page + sparkle
  mark, its CSS and `--logo-ink/line/spark` tokens removed), lockup "EveryDoc" in Outfit Light 300 outlines (OFL, no font
  download) with a small "AI" beside it, favicon = same mark
  (ring cut out), new motion (assemble, lens scans while thinking, light sweep while streaming, check stamp when done). See
  DESIGN.md "Brand mark". Checked in Brave, light + dark, all states. Frontend 311 tests pass, `tsc -b` clean.

## M-Prod part 8a — OpenTelemetry traces (2026-12-03, D26, uncommitted, branch `feature/open-telemetry-setup`)
- `backend/observability/otel.py`: `setup_otel(settings, role)` / `shutdown_otel()` in the API lifespan and the
  worker. Exports OTLP/HTTP to `OTEL_EXPORTER_OTLP_ENDPOINT` (base URL; `/v1/traces` added) with
  `OTEL_EXPORTER_OTLP_HEADERS` (secret, `.env`). Off unless `OTEL_ENABLED` and an endpoint are set (OTEL section of
  `config.json`); `OTEL_TRACES_SAMPLER_RATIO` (default 1.0, parent-based). Services `everydoc-api`, `everydoc-worker`.
- Spans: one per API request (`GET /api/…/{template}`, method, route, status, request id; `/api/health` skipped;
  incoming `traceparent` continued) and one per `@traced` step (ingest, retrieval, answer, …), nested. Attributes =
  the step's declared scalar inputs + `trace_metadata`, prefixed `everydoc.`. Never `Content`, raw paths, query strings
  or exception messages (type only). JSON log lines inside a span carry `trace_id` / `span_id`.
- No auto-instrumentation packages (beta, and they record raw URL paths holding share tokens). Streamed answers: the
  request span ends at the headers; the answer's own span covers the stream.
- Tests: `test_otel.py` 12. Smoke: one real export to a local fake OTLP receiver (protobuf decoded). Backend 690
  passed + 1 skipped; ruff, mypy --strict clean.
- Not done: Sentry (part 8b), LangSmith redaction policy doc (8c), OTel metrics (upload success, job duration, queue
  depth, LLM latency), DB/HTTP client spans, a real tracing backend.

## M-Prod part 4a — Cloudflare R2 storage (2026-12-03, D24, uncommitted)
- `backend/storage/r2.py`: `R2Storage` (S3 API over httpx, own SigV4 `sign_v4`), same `Storage` protocol and SHA-256
  keys as Drive. Uploads: one streamed PutObject signed with the content hash, `If-None-Match: *` (412 = already
  stored). Ranged GET streams to pdf.js/video. Selected by `STORAGE_BACKEND` (`gdrive` default | `r2`).
- Config: STORAGE section gains `STORAGE_BACKEND`, `R2_ACCOUNT_ID`, `R2_BUCKET`, `R2_JURISDICTION` (eu/fedramp/us for
  jurisdictional buckets); `.env` gains `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`.
- Tests: `test_r2_storage.py` 11 (AWS example vector, botocore vector, fake S3). Backend 678 passed + 1 skipped;
  ruff, mypy --strict clean.
- Not done: live bucket test (owner creates bucket + token), moving existing Drive files to R2 (none in production),
  presigned direct downloads (would skip our host's egress), tenant isolation tests (part 4b).

## Chat polish: copy, edit, stop on switch, file-type composer (2026-12-02, owner requests)

**Copy and edit a question.**
- Hovering a question (or focusing it; always shown on touch screens) shows Copy and Edit.
- Edit swaps the bubble for a box with Cancel and Save. Enter saves; Esc cancels; Shift+Enter adds a new line.
- Saving asks the edited question in its place. `POST /api/sessions/{id}/messages` takes `replace_from` and deletes that question and every later message (owner- and session-scoped, audited as `message.edit`). It counts as a new question; a missing id returns 404 and gives the quota back.
- Unlike Claude, the old branch isn't kept: there are no ‹ 1/2 › versions.
- Edit is hidden while an answer streams.

**Copy an answer.**
- A Copy button sits under each finished answer.
- It copies the verified sentences with [n] markers, then a "Sources" list with each location and quote. Struck-through text is left out.

**Rate an answer (thumbs up / down).**
- Two buttons sit next to Copy. Thumbs up lifts and tilts, throws accent sparks, and shows "Thanks for your feedback" with a drawn check that fades after ~2.8 s.
- Thumbs down tilts and opens a "What went wrong? Optional" card. It has reason chips (Not in the document, Wrong source, Incomplete, Hard to follow, Something else), a note box, and Skip / Send feedback. Esc skips; Enter sends.
- The rating saves on the press; the card's details follow on Send. Pressing the chosen thumb again clears it. A failed save puts the old rating back and says so.
- `PUT /api/sessions/{id}/messages/{message_id}/feedback` takes `{rating: up|down|null, reasons, note}`. It works on assistant messages only, is owner- and session-scoped, and drops reasons/note on a thumbs up. The note is stored and never logged.
- Stored in `messages.feedback` (JSONB, migration `0011_answer_feedback`). History returns it, so ratings survive reloads.
- Motion respects `prefers-reduced-motion`. Tooltips now close on click until the pointer leaves, so they don't cover the thanks text.
- Not built yet: an admin view or export of the feedback.

**Rewrite an answer (More detail / Shorter / Simpler).**
- A wand button after thumbs down opens a small menu above it (so the composer never covers it) with More detail, Shorter and Simpler; it rises from the button and the items follow one by one. Hints show as tooltips. Arrow keys move, Enter picks, Esc closes. It is hidden on abstentions (the "couldn't find it" answer stays as given) and while an answer streams.
- Picking one asks that answer's question again as a new turn at the end; the original stays. The new question shows the style ("More detail") above the text and has Copy but no Edit.
- `POST /api/sessions/{id}/messages` takes `rewrite_of` (answer id) + `style`. The server reads the saved question; 404 for another conversation's answer, 409 for an answer with no text, 422 for a bad style. It counts against the daily question limit; a 404/409 gives the use back.
- Each style has its own prompt instruction (`REWRITE_STYLES` in `backend/llm/prompts.py`), sent with the previous answer as reference data. The system prompt says the style overrides length/wording guidance, never the evidence rules.
- Shorter and Simpler use only the blocks the original answer cited (route `cited`), so facts don't drift. More detail keeps those blocks first, then searches again (question + previous answer, twice the usual top-k). If no cited block is stored (computed table results), it searches as normal. Rewrites never search the web.
- The style is saved on the question (`messages.rewrite`, migration `0012_question_rewrite`) and returned by history.
- Not verified: answer quality per style against a real model (tests use the fake provider).

**Share links (owner decisions 2026-12-02: 30-day expiry, snapshots, no document access).**
- Under an answer, Share (after Copy) opens a dialog: the question and answer preview, "Share a public link to this message", and Create link. Create link shows a spinner beside its label, copies the link, then says Copied (then Copy link). Shares that one Q&A.
- Sidebar rows: rename and delete moved into a `…` menu (`components/ui/PopMenu.tsx`, portal, flips up near the bottom) with Share first. Share shows a spinner in place of its icon, copies the link, closes the menu and shows a green toast "Public link copied" with Manage links.
- Manage links (toast action or the link icon in the sidebar footer) lists the owner's live links: name (opens it), type (Message / Conversation), date shared, expires, delete; "Delete all shared links" asks once.
- Public page `/#/s/<token>` (hash route, no sign-in, outside AuthGate; adds `html.ad-page` so the page itself scrolls, since the app shell locks page scroll): title, the uploaded file name with its extension (long names shorten the stem, never the extension), shared date, read-only notice, the messages. Every source is open from the start: its number, location and the passage around the quote with the quote marked; selecting its [n] scrolls to it and rings it. The document file, viewer, offsets/regions, reasoning, suggestions and feedback are never sent.
- Backend `backend/api/shares.py`: `POST/GET/DELETE /api/shares`, `DELETE /api/shares/{id}`, public `GET /api/public/shares/{token}` (`Cache-Control: no-store`, `X-Robots-Tag: noindex`). Table `shared_links` (migration `0013_shared_links`): owner/workspace scoped, cascades with its conversation, snapshot JSONB, `expires_at` = now + `SHARE_TTL_DAYS` (config.json LIMITS, default 30). Sharing the same answer/conversation again refreshes the snapshot and expiry and keeps the URL. Expired links are removed when the owner lists them. Token: `secrets.token_urlsafe(24)`.
- Toasts: `stores/toast.ts` + `components/ui/Toaster.tsx` (new `--success` token in DESIGN.md). Clipboard after a network call uses a pending ClipboardItem on Safari (`lib/clipboard.ts`).
- Not done: rate limiting on the public endpoint (none exists app-wide); not checked in a signed-in browser session; CORS allows only GET/POST (PATCH/DELETE/PUT already rely on same-origin hosting).

**Share with the document (Pro; owner decisions 2026-12-03).**
- Two kinds of link: Sources (default, every plan: chat + cited passages, never the file) and Document (Pro and Pro trial: also the full viewer with highlights and Download). One link of each kind per answer or conversation.
- Share dialog: Pro sees two option cards (Sources only / With the document); the document choice shows a "Note:" line (view and download, 7 days, delete any time) and the button reads "Create link with document". Free sees no choice.
- Sidebar menu: one Share item. Pro: it opens "Sources only" / "With document" inside the same menu (`PopMenu` item `children`); "With document" asks once (`ShareDocumentConfirm`). Free: Share makes a sources link at once.
- Shared links: an Access column (Sources / Document badge).
- Public page, document links: chat beside the real viewer (tabs on phones), Download in the viewer toolbar; sources and [n] jump the viewer. The viewer reads its outline/corrections from `viewers/core/source.ts` (public routes, read-only: no Correct mode).
- Owner app: a Download button in the viewer toolbar for every plan (`/api/documents/{id}/file?download=1`, attachment).
- Backend: `shared_links.access` + `version_id` (migration `0014_share_access`, pinned to the version shared). `share_document` plan allowance (Free off). Document links expire after `SHARE_DOCUMENT_TTL_DAYS` = 7. Public routes `/api/public/shares/{token}/file|renditions/{name}|outline|corrections` reuse `serve_file` / `serve_rendition` / `outline_items` from `api/documents.py`, `Cache-Control: no-store`. A document link whose owner is no longer on a plan that allows it falls back to sources at the next view (locations hidden, file 404).
- Rate limits (`security/ratelimit.py`, per process, per visitor IP): pages 60/min, file/rendition reads 600/min, downloads 20/hour per link. Behind a proxy the client IP needs uvicorn `--proxy-headers`; multi-instance needs a shared store.
- Not checked in a signed-in browser session against real storage (Drive/R2); preview used a generated PDF.

**Layout polish (2026-12-03).**
- The conversations sidebar can be resized: drag its edge (220–440 px), double-click to reset to 264, or focus it and use the arrow keys. Width is kept in this browser (`everydoc.sidebarWidth`; `app/SidebarResizer.tsx`, `app/sidebarWidth.ts`). The chat/document split was already resizable.
- Share pages open in the theme they were shared in, for every viewer (incognito too): the sharer's theme is sent on create, stored in the link snapshot (`theme`), returned by the public API and carried in the address (`#/s/<token>?theme=dark`) so `index.html` applies it before paint. A viewer's toggle (bottom left, `ShareThemeToggle.tsx`) lasts for that tab only (sessionStorage `everydoc.shareTheme:<token>`), so a freshly opened link always shows the shared theme; with neither, the visitor's system theme. Independent of the app's `everydoc.theme`.
- Every icon button in the viewers uses the shared tooltip (no native `title`): toolbar (sections, find next/previous, evidence places, zoom, fit, download), audio/video (play/pause, back/forward 10 s, speed), image rotate, JSON/XML expand/collapse all, slides (previous/next, notes panel, full screen). `Tooltip className="contents"` wraps absolutely placed buttons without changing layout.
- Tooltips open below their button by default (compact, centred, kept inside the window, flipping above near the bottom); the sidebar passes `side="right"` for its rows and footer buttons.
- Text and Markdown viewers: the sheet sits flush under the toolbar and fills the panel; the 12 px strip above it and the 40 vh empty band below it are gone. A citation in the last few lines now sits lower on screen instead of at 30% from the top. PDF/DOCX keep their page-on-canvas spacing.

**Stop on switch.**
- Leaving a conversation while its answer streams opens "Stop this answer?", with Keep waiting (the default) and Stop and leave.
- Closing the tab mid-answer gets the browser's own leave warning.
- `openSession(id, { force })` skips the question for deleted or missing conversations.

**Composer.** The placeholder names the file type: "Ask about your markdown", "Ask about your video".

**Tests.** Frontend 288 passed. Backend: the edit tests are in test_api.py.

## Groq reasoning shown before the answer (2026-12-02, owner report)

**Problem.** With gpt-oss on Groq, the reasoning appeared together with the answer.

**Cause.** The provider made one non-streaming call, so the reasoning and the answer arrived in the same instant.

**What was checked live (2026-12-02).** When streamed, Groq sends the reasoning first as 120–220 small deltas, then the JSON answer in one chunk. This holds for gpt-oss-20b and 120b, in JSON mode and in plain mode.

**Fix.**
- **Provider:** with thinking on, `GroqProvider` now streams. Reasoning deltas are yielded as they arrive, then the answer. Usage is read from `x_groq` on the last chunk.
- **Unchanged:** with thinking off, it is still one call and the reasoning stays hidden.
- **UI:** `AssistantMessage` now paces the reasoning itself. A live answer waits until its reasoning is on screen, at most 1.5 s after arriving, so long Gemini summaries never stall it. "Thinking" stays live while it waits.

**Verified.**
- EveryDoc's provider, live: 119 / 155 thought deltas, then the answer, in the right order.
- Groq provider and API tests pass.
- Frontend: 281 passed.

## M-Prod part 3 — Plans and quotas: Free / Pro (2026-12-02, docs/SUBSCRIPTION.md, uncommitted)

Owner decisions:
- Pro is $70 per year, yearly only.
- Hard caps, no top-ups.
- A 14-day Pro trial with no card on a new account.
- Free gets one audio or video file of up to 10 minutes per account.
- Billing is Razorpay later. This part has no billing.
- Tenant isolation moves to part 4.

Built:
- **Plan rules.** `backend/billing/plans.py` holds the Limits per plan. config.json `PLANS` holds `PLAN_LIMITS`, `FREE_MODELS`, `LARGE_MODELS` and `TRIAL_DAYS`. `PLANS_ENABLED` off (tests, local) means unlimited.
- **Usage counters.** `backend/billing/usage.py` takes from a counter with an atomic Postgres upsert that only succeeds under the limit. Periods are UTC day, month and lifetime. Takes are given back on failure.
- **Gates.** `backend/billing/gates.py` checks:
  - **upload:** format, size, storage, monthly uploads, the free audio/video try;
  - **new conversation:** the active-conversations cap;
  - **question:** model, thinking level, questions per day and per month, large-model questions;
  - **web search:** a daily allowance, asked by the engine only when it would search;
  - **worker:** the plan's page cap, audio/video minutes passed in as `ExtractLimits.max_minutes`, vision skipped on Free, minutes counted after success.
- **Refunds.** A failed or cancelled file gives back its upload and its free try. A failed answer gives back its questions.
- **Errors.** 429 `quota_exceeded` carries `metric`, `limit`, `used`, `resets_at` and `upgrade`. 403 `pro_required` is returned for a locked choice. `AppError.extra` adds these fields to the error body.
- **Tables.** Migration `0010_plans` adds `subscriptions` and `usage`. A new account gets a trialing Pro row.
- **API.** `/api/me` returns the plan, its limits, current usage and the allowed models. `POST /api/admin/plans` grants or ends Pro by email.
- **Frontend.**
  - Model and thinking choices the plan doesn't allow show a "Pro" badge and are disabled.
  - The picker starts on an allowed model and level.
  - The account row shows "Free · 3 of 15 questions today" or "Pro trial · 12 days left".
  - Usage refreshes after each answer and upload.

Tests:
- Backend: 651 passed, 1 skipped (`test_plans.py` adds 13). Migration 0010 tested down and up.
- Frontend: 277 passed.
- ruff, mypy --strict, tsc and eslint are clean.

**Plans page (added later the same day):**
- `GET /api/plans` is public. It returns both plans' limits, `PRO_PRICE_USD` (70) and the trial length.
- The Plans dialog shows Free and Pro side by side:
  - the daily question quota leads each card as a large serif number (15 / **100** in clay), with "Up to 2,000 a month" under Pro;
  - the most valuable points follow, with their numbers in medium weight;
  - "Upgrade to Pro" is disabled with "Checkout opens soon" until billing is built.
- The account row shows a usage meter: plan name, "37/100 today" and a hairline bar, which turns red at the limit. Clicking it opens Plans.
- A locked model or thinking level now opens Plans instead of being disabled.
- Screenshots checked in dark and light.
- Frontend: 280 passed.

Not built yet:
- Razorpay checkout and webhook.
- Monthly OCR-page cap.
- Retention for idle Free files (part 7).

The dev account had no subscription row before 0010, so it is Free now. Grant Pro with the admin API.

## M-Prod part 2 — Real auth: Supabase (2026-12-02, D23)
- Backend: `security/auth.py` (`AUTH_PROVIDER` local | supabase; JWT via JWKS; bearer, or cookie on GET/HEAD only),
  `security/accounts.py` (first sign-in makes `users` + personal `workspaces` row if invited; unique lower-case
  usernames; 60 s principal cache), `security/supabase.py` (username sign-in, reset email), `api/auth.py`
  (`/api/auth/config|session|logout|login|recover|username-available`, `/api/me`, `/api/me/username`), admin
  `/api/admin/invites`. Migration `0008_accounts`. Config section `AUTH` (anon key is public; no new secret).
- Frontend: `lib/auth.ts` (`authFetch` adds the bearer, refreshes once on 401), `features/auth/AuthGate.tsx` +
  `SignIn.tsx` (sign in, Google, create account with live username check, forgot, new password, not invited),
  account row with sign-out in the sidebar. `api.ts` / `sse.ts` use `authFetch`; viewers' GETs ride the cookie.
- Tests: backend 18 new (token checks incl. HS256/none/unknown kid, invites, cookie refused on writes, username
  sign-in and reset reveal no email, two users isolated); frontend 10 new. Backend 636 passed + 1 skipped, frontend 267.
  Sign-in screens checked in Brave (dark, light, phone, error, taken username) with the config faked.
- Owner created the Supabase project (key ES256 / P-256 confirmed from its JWKS). Follow-ups: admin invite sends the
  Supabase invite email (`SUPABASE_SECRET_KEY`), invite link opens "Finish your account", link/session errors are
  shown, light/dark switch on the auth pages, stable owner id + `auth_sub` re-link (0009), password eye (closed by
  default, open pupil follows the pointer), plain message for Supabase's email limit. Google sign-in verified live.
  Built-in Supabase mailer hit its hourly email limit during testing: custom SMTP needed before launch.
  Tests now: backend 638 + 1 skipped, frontend 274.

## M-Prod part 1 — Linux readiness (2026-12-02, D22 results)
- `pyproject.toml`: Linux takes CPU-only torch from the PyTorch index; lock relocked (no CUDA wheels).
- Images built: `linux/amd64` 4.84 GB (emulated; memory limits not testable under Rosetta), `linux/arm64` 4.41 GB.
- Fixed: sandbox capped address space, which broke all OCR on Linux. Now a resident-memory watchdog (`/proc`) is the
  cap and `RLIMIT_AS` an 8x backstop; `OCR_MEMORY_MB` 2048. Measured peaks in D22.
- Fixed font-dependent OCR rules (signature size, wide signature vs picture, slide heading); test font falls back to
  Noto Sans on Linux so OCR/video tests run there (57 were skipped).
- New `scripts/sandbox_check.py`: reads files through their sandbox budget, prints time, peak RSS, outcome.
- Tests: macOS 618 passed + 1 skipped; Linux arm64 619 passed. ruff, mypy strict clean.
- Noted for part 9: compose mounts the Hugging Face cache at `/root/.cache` but the image runs as `app`; speech
  models (`/data/models`) have no volume in compose.

## Help page + composer note (2026-12-02, owner request)
- Help icon beside Terms opens `#/help` (over the open conversation; Back returns to it). Text from its own config
  `backend/help.json` via `GET /api/help`: one entry per enabled format (title, summary, how it is read, example
  questions, notes), in upload order; `{max_pages}` / `{max_audio_minutes}` / `{max_video_minutes}` filled from
  settings; a format off in `ENABLED_FEATURES` drops out. Test enforces one help entry per handler.
- `/api/formats` now carries `max_mb`; the browser checks each file against its own format's cap (fixes M12 gap: the
  client refused videos over 100 MB) and the upload hint reads "up to 100 MB, Video up to 500 MB".
- Composer: "EveryDoc may make mistakes. Verify important information."
- Tests: backend 3 new (help, caps); frontend 257 (6 help/caps + disclaimer). Checked in Brave on the dev stack
  (view only): help desktop, index jump, light, phone; composer note.

## M12 — Video (2026-12-01, ADR-0016, evidence D21)
- Spike (scratchpad, generated clips, no downloads): scene selection by a 160×90 grey change test (changed > 0.4% vs
  last kept, still < 0.2% for 1 s, or every 60 s of motion) found all 6 slide changes exactly; `scdet` found none of
  them, a 9×16 dHash 2 of 5. 61 min at 1 fps: 108 s, 115 MB. Remux 2 s. HEVC → 720p H.264 veryfast ≈ 12 min/h,
  278 MB. OCR 0.7–1.3 s a frame. H.264 chosen over VP9 (Safari: WebKit bug 216652). MoviePy not adopted (D21).
- Shared refactors: `transcription/speech.py` (audio's decode → VAD → diarize → ASR + `transcript_json`, used by
  audio and video); `media.ffprobe/first_stream/binary`; `ocr.page_blocks(describe_below=)`; audio `correct(prefix,
  to_location)`; `handler.correct(..., current)` gets the version's blocks (corrections service loads them).
- Large renditions: `ExtractLimits.out_dir` (pipeline-owned temp dir) + `ExtractResult.rendition_files`, uploaded by
  `Storage.put_file` (hashed in pieces; Drive resumable upload). Rendition endpoint serves `.mp4` as `video/mp4` with
  Range.
- Format `formats/video/`: `frames.py` (one ffmpeg pass, upright, long side ≤ 1920), `playback.py` (remux H.264 8-bit
  4:2:0; audio-only convert; else libx264 veryfast CRF 26, short side ≤ 720; metadata/subtitles dropped; progress from
  `-progress`), `extractor.py` (playback → scenes (OCR, same-text frames merged, ≤ 400, vision only under 20 chars)
  → speech; `interleave` orders blocks by time and gives speech the last on-screen heading as section; renditions
  `video.mp4` (file), `transcript.json`, `frames.json`, `frames.webp` sprite, `poster.webp`), `locate.py`
  ("Speaker 2, 0:12–0:17" / "on screen at 0:24"), `handler.py` (box-type / Matroska video-track sniff, upload cap,
  corrections keep scenes). `VideoLocation` in the IR.
- Registry: `.webm` claimed by video (with a video track) then audio — `detect` tries every format naming an
  extension; `upload_limit_mb` (video `MAX_VIDEO_MB` 500, else `MAX_UPLOAD_MB`); upload API checks it before and
  while storing. Config `VIDEO` section, `ENABLED_FEATURES.video`, `MAX_AUDIO_MINUTES` 60.
- Viewer: `viewers/media/MediaViewer` (the audio viewer, generalised; audio and video adapters are one line each);
  `viewers/video/VideoStage` (picture fitted to the stage, poster, cited words boxed while their scene shows, dashed
  for AI) and `SceneStrip` (sprite thumbnails, follows playback, seeks, citation numbers); Watch / Correct; silent
  video says so and shows a plain scrubber. Video file icon (VID / MP4 / MOV …).
- Tests: backend 612 passed with Postgres (18 in test_video.py + 2 API); frontend 251 (11 video). ruff, mypy strict,
  `tsc -b`, eslint clean. Real models through the sandbox on the 205 s spike clip: 52 s, 963 MB peak, 7 scenes,
  remuxed; it showed every slide going to vision (threshold now 20 chars, test added). E2E
  `frontend/web/e2e/video-smoke.mjs` green in Brave on an isolated stack (DB `everydoc_m12e2e`, dropped after; ports
  8001/5174; fake LLM; real speech + OCR; disk storage via a scratchpad `sitecustomize`): playback copy loads, strip
  seeks and follows, speech citation washed, on-screen citation boxed over the paused picture, light, phone. Screens
  reviewed; the black stage before playback was fixed with the poster.

### M12 known limitations
- Tried on generated clips only (slides + TTS, `testsrc2` motion); phone video, screen recordings that scroll, camera
  footage and a 60-minute video through the app are untested. Evals skipped (owner).
- Find searches the transcript, not on-screen text. Motion that never holds still is sampled once a minute; scenes past
  400 are not read; vision descriptions capped by `VISION_MAX_CALLS` (40).
- A `.webm` whose video track is declared after the first 1 KB is taken as audio (its picture is ignored).
- Transcodes use all CPU threads; Linux memory under `RLIMIT_AS` with a transcode not measured; Safari playback and the
  built image's libx264 not checked; H.264 patent licensing for hosted encoding to be assessed in M-Prod.
- Corrections on video were tested at the handler and service level, not in the browser.

## Transcript corrections (2026-12-01, ADR-0015, owner request after M11)
- Owner: let the user fix misheard words "elegantly". v1: word/phrase edits, find-and-replace, speaker names,
  visible marks with Restore and Undo all. Not in v1: moving a turn to another speaker, recogniser hotwords.
- Backend: `corrections` table (migration 0007), `backend/corrections/service.py` (revision check, merge, one-
  transaction swap of blocks + chunks reusing unchanged embeddings, audit counts only), `GET/POST
  /api/documents/{id}/corrections`, `DocumentOut.correctable/corrected_at`. Audio `formats/audio/corrections.py`
  rebuilds blocks keeping recogniser word indices (spans now `[.., word_start, word_end]`; `locate_audio` reads old
  4-element spans too). `indexing/store.py` shared with ingestion.
- Frontend: viewer modes Listen / Correct; `overlay()` lays corrections over transcript.json (units ↔ recogniser
  words); inline word editor, selection editing, speaker names, CorrectBar (replace all, undo all), stale reload;
  corrected words sit on a clay tint with a hover arrow callout "edited · was “…”" (owner rejected underline, dot); chat marks answers older than `corrected_at`.
- Tests: backend 592 passed (9 in test_corrections.py); frontend 240. ruff, mypy strict, `tsc -b`, eslint clean.
  Note: earlier "tsc clean" claims this session used `tsc -p .`, which checks nothing here; `tsc -b` is the check.
- Not done: browser pass of the final marker; keyboard-only correcting of a word (find-and-replace and speaker
  names are keyboard-reachable; clicking words is mouse/touch).

## M11 — Audio (2026-12-01, ADR-0014, evidence D20)
- Spike (scratchpad, owner-approved ~1.3 GB downloads + LibriSpeech dummy clips + macOS `say` clips): sherpa-onnx as
  the one runtime. Parakeet TDT 0.6B v2 int8 beat Moonshine base and Whisper distil-small.en on every set (clean WER
  3.8% / noisy 23% / meeting 8.5%) and is the only one returning word times (onset median 26 ms on exact
  references): no aligner. Diarization pyannote seg 3.0 + CAM++ en, threshold 0.6: 5/5 voices, 96.5% of utterances
  right. PyAV rejected (GPL x264/x265 in its wheels); ffmpeg runs as a program.
- Long-recording bug found in the spike and fixed: at 110 min the clustering split voices (28 found for 5, 69.4%
  right). `diarize.merge_voices` (merge cluster means ≥ 0.8 alike, fold clusters < 3% of speech, re-assign turns by
  their own embedding): 5 voices, 95.8%; 30-min slice 14 → 5 voices; meeting unchanged at 5 (97.7%).
- `ASR_TIMEOUT_S` 7200 (180 min at ~0.45 x real time would pass a 1-hour budget).
- `backend/transcription/` (format-free, video-ready): `media` (ffprobe/ffmpeg: probe, 16 kHz decode with a hard
  length guard, AAC playback copy, loudness peaks), `models` (fixed release files, SHA-256, fetched on first use into
  `ASR_MODEL_DIR`, failures are `TransientError`), `engine` (Silero VAD stretches ≤ 30 s, Parakeet, tokens → words
  with confidence = exp(mean log-prob)), `diarize` (pyannote + CAM++, words get the speaker of the most-overlapping
  turn, renumbered by first appearance), `blocks` (speaker paragraphs → IR blocks, "Speaker N: " prefix).
- Format `formats/audio/`: container signatures; `AudioLocation{regions:[{start_ms,end_ms,word_start,word_end}],
  speaker}`; label "Speaker 2, 12:04–12:31"; extent "1:02:13, 3 speakers"; renditions `audio.m4a` + `transcript.json`;
  original served as octet-stream.
- Shared: `registry.budget` (OCR and ASR sandbox budgets, replaces the pipeline's `uses_ocr` check); the sandbox
  passes `TransientError` out (a model download outage retries the job instead of failing the file); rendition
  endpoint serves `.m4a` as `audio/mp4` with Range; config `AUDIO` section + `ENABLED_FEATURES.audio`;
  `scripts/fetch_models.py`; Dockerfile installs ffmpeg, `ASR_MODEL_DIR=/data/models`. New dep: sherpa-onnx.
- Viewer `viewers/audio/`: player (play, ±10 s, speed, waveform with cited bands, keyboard), serif transcript with
  speaker dots and start times, spoken word follows playback via a DOM attribute (no re-render), click-to-seek, low-
  confidence words underlined, citations washed with "Play" for the cited stretch, find, text zoom. Audio file icon.
- Tests: backend `test_audio.py` 30 + 1 API test; full backend with Postgres 580 passed (owner run 2026-12-01; it
  caught a stale `test_formats_endpoint` list missing audio, fixed); frontend 227 (12 audio). ruff, mypy strict, tsc, eslint clean.
  Real models through the sandbox on the spike meeting (MP3, idle machine): 91 s for 7 min (0.22 x real time), peak
  1.15 GB, 5/5 voices, 98.3% of words to the right speaker, 24 low-confidence words.

- Owner test (2026-12-01): works in the browser. Fixes from it: progress sat at 40% then jumped to done (reading
  had 10–40%, renditions saved unlabelled, indexing a short transcript < 1 s); now `registry.read_end` gives audio
  10–80%, a "Saving the preview" stage, indexing from `read_end` + 0.1. Session hover shows the file name with its
  extension (`document_filename`). A 2-minute two-person call got 3 speakers: one 3.5 s turn (4.3% of speech, 0.65 like speaker 0)
  formed its own cluster, and a one-turn centroid always claims its turn back. `merge_voices` now folds a voice with
  one turn under 10 s (`MIN_TURNS`, `LONE_TURN_MS`): 2 speakers. Spike meeting / 110-min not re-run. Follow-playback scroll now glides (`scrollBy` smooth; instant
  with reduced motion). "Parker" read as "Harker": the VAD clipped the word's first sound; stretches now get
  200 ms context either side (`engine.pad`, capped at the gap's middle). Owner call re-run: Parker, "Call is now…",
  spelled name G-O-H-N-S-O-N right; numbers now spoken digits ("One nine four oh six"), one "Oh," dropped.

### M11 known limitations
- Tested on spike audio only (LibriSpeech + TTS); real recordings, accents, phone audio and overlapping speech need
  owner samples. Evals skipped (owner).
- Speed: 0.22 × real time end to end on 2 threads; an hour takes ~13–15 min. Not yet run through the app on a 60+
  minute file (spike measured 110 min of diarization). Not tried in the browser (Docker down).
- Merge threshold 0.8 tuned on synthetic voices; confirm on real recordings.
- No checkpoint/resume inside a recording; a retry starts it again. Overlapping speech goes to one speaker per word.
- The decoded recording is held whole (~230 MB/h) for clustering; `MAX_AUDIO_MINUTES` 180.
- A VAD cut at the 30 s cap can split a word (only inside 30 s of unbroken speech).
- English only (`ASR_LANGUAGE` stored per transcript).

## M10 — Images + scanned PDFs (2026-11-30, ADR-0013, evidence D19)
- Owner decisions (2026-11-30): scanned PDF pages in this milestone; English; HEIC; a vision model describes pictures
  without text, clearly labelled; handwriting/signatures left to Claude: unread ink is read by the vision model and
  labelled, a signature reading never claims who signed.
- Spike (scratchpad): RapidOCR PP-OCRv6 small chosen over v6 medium (4x slower) and v5 English rec (worse). Our own
  per-line recognition with wide-line splitting: CER 3.43% → 0.04% on clean pages. Orientation check: 90/180/270
  turns read at CER 0.05%. pi-heif chosen over pillow-heif (GPLv2 wheels).
- `backend/ocr/` (engine, layout, types, blocks): detection → orientation → per-line recognition with word boxes from
  CTC columns → XY-cut reading order → paragraphs/headings; stray ink outside text boxes → unread regions (read) or
  figures (described); blank pages skipped. Boxes in the input frame; formats map them.
- Format `formats/image/` (`.png .jpg .jpeg .webp .tif .tiff .gif .bmp .heic .heif`): 100 MP cap before decoding,
  EXIF rotation, transparency on white, multi-page TIFF, renditions `page-N.webp` + `ocr.json`, original served as
  octet-stream. `ImageLocation` (normalised rects).
- PDF: pages with no text layer (or < 20 chars and a page-sized image) are rendered and OCR'd; boxes to user space via
  `FPDF_DeviceToPage` (verified 0/90/180/270 with CropBox offset), so `locate_pdf` and the PDF viewer are unchanged.
  `no_text_layer` failure removed.
- Vision step (`backend/vision/`, one pipeline step): extractors emit `VisionTask` placeholders (id + location from
  the detector); `LLMProvider.see` (Gemini; Groq refuses; fake for tests) returns `{kind, text}`; labelled content,
  one word box over the region, empty readings dropped, ordinals renumbered, `meta.vision` summary, `VISION_MAX_CALLS`
  cap, never fails a document. Prompt marks `origin="ai_vision"`; validator flag `ai_vision`.
- Shared: handlers with `uses_ocr` get `OCR_TIMEOUT_S` (1800); rendition endpoint serves `.webp`; config `VISION`
  section + `ENABLED_FEATURES.image`. New deps: rapidocr, onnxruntime, pillow, pi-heif.
- Viewer `viewers/image/`: stacked pages, evidence in screen space (upright on turned pages, joined per line), dashed
  AI marks, invisible selectable text layer, auto-upright + rotate, find, Text mode (low-confidence words underlined).
  Pills: dashed outline + "read by AI vision" for vision citations; PDF viewer marks them too. Image file icon.
- Tests: backend 543 (36 in test_ocr.py + 2 API), frontend 210 (12 image + 1 icon). mypy strict, ruff, tsc, eslint
  clean. E2E `frontend/web/e2e/image-smoke.mjs` green in Brave on an isolated stack (DB `everydoc_m10e2e`, ports
  8001/5174, fake model, disk storage via a scratchpad sitecustomize): OCR citation, AI signature reading, Text mode,
  find, rotate, sideways photo upright, scanned PDF cited, light theme, phone. Screens reviewed.
- Evals skipped at the owner's request (2026-11-30).

- Owner report (2026-11-30): image/PPTX/XLSX viewers said "no viewer files. Upload it again" while processing
  (renditions only exist when ready). DocumentViewer now shows a shared preparing state (`ViewerPreparing`) for formats
  in `usesRenditions` until ready. Find, zoom and fit-width are disabled until the viewer reports ready (owner
  request). Progress bar + percentage added; the blank white page after ingestion (image still downloading from
  Drive) is covered: ImageViewer reports ready only when page 1 has loaded (preloaded alongside ocr.json), and
  DocumentViewer shows "Opening your image" meanwhile. 
- Extraction progress (owner request, 2026-11-30): `extraction/progress.py` (`report(fraction, label)`, no-op outside
  the sandbox, ≤3/s, the end always sent); the sandbox forwards reports on the result pipe (`on_progress`); the
  pipeline shows them in the 10–40% band as `stage_detail` ("Reading scanned page 7 of 40"), written only while the
  version is `processing` and never backwards, and awaits pending writes before the next stage. PDF (text pass 0–10%,
  scanned pages the rest) and images report. ProcessingState shows the live detail. Verified live on a 12-page scan.
- Vision cost fix found in that run: a whole page is described only when it has < 80 recognised chars (it fired on
  sparse text pages: 12 calls for a 12-page text scan, now 0). `OcrPage.text_coverage` removed.
- Dead code removed: `extract_pdf(on_page=…)` (never passed), `LOW_WORD`, `ad-img-pin` class. Sweep of every
  top-level name and new CSS class in M10 code: no other unused ones.
- Tests: backend 549 (5 progress + no-vision-on-text-scan), frontend 215 (2 ProcessingState). Tests: frontend 212. Checked in Brave, dark + light.

### M10 known limitations
- Tested on generated pages only; real scans, phone photos and handwriting not tried (owner samples needed).
- Vision model's image support and handwriting accuracy not checked live (fake model only in this session).
- Pictures inside native-text PDFs, DOCX and PPTX are not described; only images and scanned pages.
- English only. Heavy noise (4% salt) still defeats OCR. Tables on scans read cell by cell (no table structure).
- ~5 s a page on CPU: a 500-page scan takes ~40 min; progress shows only "Reading the file".
- Linux container memory under `RLIMIT_AS` with onnxruntime not measured. DB `everydoc_m10e2e` left in place.

## Session switch jump fixed (2026-11-30, owner report)
- Opening a conversation painted it at the top, then jumped to the latest turn: the scroll ran in `useEffect` (after
  paint) and the spacer room was measured a frame later. Now a `useLayoutEffect` measures the room, then scrolls,
  before paint. `ChatPanel` is keyed by session id, so scroll state and a live answer never carry into another
  conversation.
- Measured read-only on the owner's dev app (Brave, per-frame position of the latest question): before, 2 frames at
  398 / 318 / 162 px then 24; after, 24 px from the first frame. Tests: frontend 197.

## Markdown answers + no streaming caret (2026-11-30, owner request)
- Answers were one `<p>`: a Markdown table from the model collapsed to a line of pipes. New `features/chat/markdown.ts`
  (own parser, no new dependency: markdown-it gives no inline offsets) keeps a source offset per text run, so
  segments still map to text. Covers paragraphs, headings, lists (nested, ordered starts), GFM tables (alignment),
  code, quotes, rules, bold/italic/code/strike, links (http/https/mailto only; React renders, no raw HTML).
- `AnswerMarkdown.tsx`: segments joined (prose with a space, rows/items with a line break, blank line around blocks);
  pills after a segment's last words, or on the table row whose text shares most words with the citation quote;
  retracted text struck through in place. While streaming: a table shows only after its separator row, rows appear
  whole, bare list markers and unclosed `**`/backticks never flash.
- Caret removed (`.ad-caret`, `ad-blink`); the waiting line before the first text stays.
- Prompt: Markdown only when it helps (lists, tables for items sharing fields), whole table in one segment, cite
  every row, no headings/HTML. **Live model output not checked yet; evals not re-run after the prompt change.**
- Tests: frontend 197 (8 markdown + 2 AssistantMessage). Not looked at in a browser yet.
- Pre-existing, local only: `tsc -b` fails because `@fontsource-variable/hanken-grotesk` is in package.json but not
  in node_modules (`npm install` fixes it).

## File icons + session hover card (2026-11-30, owner request)
- Owner chose an original icon set after Untitled UI's licence proved unclear for a hosted app (it forbids exposing
  assets in browser-accessible code); approved the PDF sample, then the set. `components/FileIcon.tsx` (all formats +
  extension fallback), theme tokens `--icon-page/--icon-line`, `SessionOut.document_format` (API + type). Placed in
  sidebar rows, conversation header, home list, document chips, processing screen (DESIGN.md "File icons").
- Sidebar hover card now opens on every conversation with the full title and document: it opened only when the title
  was cut off, so short titles showed nothing (reproduced read-only on the owner's dev app).
- Flaky PPTX viewer test fixed (it asserted before the viewer's ready report; 1 in ~6 full runs).
- Tests: frontend 187 (4 FileIcon), backend 505 (session `document_format` asserted in the PPTX API test). Screens
  reviewed on an isolated stack (one document per format); temporary DB `everydoc_icons` dropped.

## M9 — PPTX (2026-11-30, ADR-0012, evidence D18)
- Spike first (scratchpad, python-pptx only there): LibreOffice 26.8.3 headless renders page = slide size exactly;
  hidden slides need `ExportHiddenSlides`; 35/36 paragraphs and 99% of chars land inside their frames; 200 slides
  1.5 s, 433 MB. **Japanese rendered blank on macOS** (any font tried); Hindi fine. Linux + Noto CJK not verified.
- Format module `backend/extraction/formats/pptx/`: `deck.py` (OOXML: slides, hidden, sections, titles, placeholder
  frames from layout/master, groups, rotation, tables, chart cached data, SmartArt data, alt text, notes, classic +
  modern comments, hyperlinks), `render.py` (soffice per document, own temp profile, fixed argv, process-group kill on
  `PPTX_RENDER_TIMEOUT_S`, `SOFFICE_PATH`), `align.py` (OOXML text → PDFium glyphs, NFKC, best occurrence inside the
  frame, word-by-word retry), `extractor.py` (blocks per shape / table / chart / notes / comment / picture; footer once;
  renditions `slides.pdf` + `deck.json`), `locate.py`, `query.py` (`PptxPlan` over slide tables and charts),
  `handler.py` (`.pptx`). No new backend dependency; LibreOffice is a system dependency (worker image updated, not built).
- No render (LibreOffice missing, timeout, failure, page-count mismatch) → document still ready; `render_reason` in
  metadata; viewer shows the simplified layout. Text the render didn't show keeps the shape frame and flags the slide.
- Shared changes: `ooxml.rel_ids` resolves `../` targets; rendition endpoint serves `*.pdf` raw with `Range`;
  `PptxLocation` added to the IR (regions like every kind); config.json `PPTX` section + `ENABLED_FEATURES.pptx`;
  toolbar page box no longer wraps "of 8".
- Viewer `viewers/pptx/`: paddles, keys, swipe, filmstrip, caption tags, scrubber with citation dots, Notes / Data /
  Comments panel, Grid and Outline modes, full screen, find across slides/notes/comments, highlights from rects.
- Eval: `eval/datasets/kittiwake_pptx_synthetic.jsonl` (12 answerable + 2 unanswerable; `gold_slides`) on a generated
  deck (`backend/tests/pptxgen.py:eval_deck`). check_gold ok. **Not run against Gemini/Groq yet.**
- Tests: backend 505 (19 PPTX incl. a real-LibreOffice test that skips without it, + 2 API), frontend 180 (11 PPTX).
  E2E `frontend/web/e2e/pptx-smoke.mjs` green in Brave on an isolated stack (DB `everydoc_m9e2e`, ports 8001/5174, fake
  model, disk storage via a scratchpad `sitecustomize`, since Drive has no OAuth client yet). Screens reviewed: dark,
  light, grid, outline, hidden slide, mobile.
- Fixed (owner request): the pre-existing `tsc -b` errors in `features/chat` (`numbered()` now generic so `complete`
  survives; `findLast` → reverse `find`, ES2022 lib; unused reducer param). `npm run build` passes again.
- DB `everydoc_m9e2e` (used by the e2e run) dropped at the owner's request.

### M9 known limitations
- Not tested on real decks (owner preparing samples): SmartArt/chart text on the render, embedded fonts, RTL, >500 slides.
- CJK text may render blank (macOS spike); citations still land on the shape frame. Linux + Noto CJK unverified.
- Rendering is LibreOffice's, not PowerPoint's: no animations/transitions; some effects differ.
- Computed table results highlight the cited cells in the Data panel and the table frame on the slide (no per-cell
  boxes for query results). Chart citations highlight the chart frame + data cells, not individual bars.
- Master/layout-only text (not on any slide) and OLE-embedded workbooks are not read. `.ppt`, `.pptm`, `.ppsx` refused.
- Find outlines the matching shape, not the matching words, on the render.

## Google Drive storage (2026-11-30, owner request, ADR-0011, evidence D17)
- Local file storage removed (`backend/storage/local.py`, `DATA_DIR`). `backend/storage/gdrive.py` stores originals
  and renditions in a Drive app folder over httpx (OAuth `drive.file`, no new dependency). Files named by SHA-256 and
  found by app property, so `storage_key` is unchanged. Uploads spool to a temp file, then resumable 8 MiB chunks.
  Parsers get a temp copy (`async with local_path`); viewer endpoints stream from Drive with `Range` passed through.
  Drive errors → `StorageUnavailable` (503, retried by the worker). Storage methods are async now.
- Setup: `GOOGLE_CLIENT_ID/SECRET/REFRESH_TOKEN` in `.env`; `uv run python -m scripts.gdrive_auth` prints the token (Web
  application client, redirect URI `http://127.0.0.1:8765`). Consent screen in "Testing" → token expires in 7 days; publish it. Folder name: `STORAGE.GDRIVE_FOLDER_NAME`.
- Tests use `backend/tests/fake_storage.py` (in memory); 8 Drive tests on a MockTransport fake. Backend 484 passed.
- Wiped (owner approved): `var/` (data + logs) and every document/version/block/chunk/session/message row in the
  `everydoc` DB. `audit_log` kept. Not wiped (auto-mode refused; owner to decide): `everydoc_e2e` DB rows, 165 old
  `$TMPDIR/everydoc-test-*` dirs (5.2 MB) from the former test DATA_DIR.
- **Not verified against live Drive** (no OAuth client yet): 206/Content-Range on ranged reads, files.list under
  `drive.file`, latency. Next: owner creates the OAuth client, runs the consent script, upload a PDF end to end.
- Later, many users: per-user Drive tokens (encrypted, per `owner_id`), or S3/GCS/R2 for app-owned files (ADR-0011).

## M8 — XML (2026-11-30, ADR-0010, evidence D16)
- Format module `backend/extraction/formats/xml/`: `parse.py` (own iterative parser, exact spans, no DTD processor:
  `<!ENTITY>` refused as `dtd_entities`, DOCTYPE never fetched), `extractor.py` (repeated record siblings → tables via
  `extraction/tabular`, rows `/shop/orders/order[5]: …`, columns `@attr` / child / `text()`; prose elements are one
  unit; everything else path-value lines; `prose_share` in metadata), `locate.py` (XPath; runs
  `[position()>=a and position()<=b]`, labelled `[a–b]`), `query.py` (`XmlPlan`: each query names its group path),
  `handler.py` (`.xml .xsd .xsl .rss .atom .gpx .kml .plist`, `application/xml`). No new dependency.
- `XmlLocation` mirrors `JsonLocation` (kind "xml"). Fake provider plans `XmlPlan`; check_gold handles XML.
- Viewer `viewers/xml/`: TS mirror parser (parity fixture), Tree (virtualised, `<name attr="v">` rows with clickable
  attribute chips, text inline, "N records" groups, previews), Reading (headings / paragraphs with inline markup /
  fields, `content-visibility` off-screen), Raw (TXT viewer). Opens Reading when prose share ≥ 0.5; only Raw is
  remembered (`everydoc.xmlRaw`). Citations wash nodes/chips, paragraphs, or exact text; pins in all three views.
- Shared chrome fix: the toolbar's view toggle no longer clips. Find shrinks first; below `sm` the zoom % and
  fit-width are hidden (3 modes fit at 390 px). This resolves the M7 "toolbar can clip the Tree/Raw toggle" note.
- `ENABLED_FEATURES` (owner request, 2026-11-29): `backend/config.json` lists every format name → bool. A false format
  is hidden from `/api/formats` and refused on upload (`format_disabled`). Unlisted formats stay on. Stored documents
  keep working. Unknown keys are logged at API startup (`unknown_enabled_features`).
- Eval: `eval/datasets/wrenfield_xml_synthetic.jsonl` (12 answerable + 2 unanswerable) on a generated fictional seed
  catalogue (`backend/tests/xmlgen.py`). check_gold ok (all gold plans incl. `@sku` / `@organic` filters).
  **Not run against Gemini/Groq yet.**
- Tests: backend 476 (44 XML + 3 API), frontend 169 (20 XML). E2E `frontend/web/e2e/xml-smoke.mjs` green in Brave on
  an isolated stack (DB everydoc_e2e, ports 8001/5174, fake model); JSON smoke still green. Dark, light, zoom, mobile
  screenshots reviewed.
- Measured (M2 CPU, generated 1.82 MB, 15k records): extract 2.12 s, grouped query 1.65 s, peak RSS 197 MB.

### M8 known limitations
- Not tested on real-world XML (feeds, GPX/KML, plists, DocBook/TEI). Needs owner samples.
- Files with DTD entity declarations are refused (some DocBook/TEI); the message says how to fix.
- Encoding follows TXT decoding (UTF-8 → Windows-1252), not the `encoding=` declaration.
- Namespace prefixes are kept as written; paths are for people, not guaranteed to run in an XPath engine.
- Record-group heuristic: short prose-free sections can become a table (still answerable; Reading shows text).
- Section path is the root's child, not the nearest heading.

## Fast planner + intent routing (2026-11-29, owner request, ADR-0009)
- Table query plans (CSV/XLSX/JSON) run on the answer model's provider fast model (`Settings.fast_model_for`:
  LLM_FAST_MODEL / GROQ_FAST_MODEL); `usage.computed.model` records it. Grounded answers still use the picked model.
- `backend/answering/intent.py`: every message is routed by one fast-model call (`IntentOut`: document_question |
  follow_up | small_talk) while retrieval of the raw message already runs in its own DB session. small_talk: the
  router's reply (≤ 400 chars, a reply with a digit is replaced by a fixed one), search cancelled, route
  "small_talk", no citations. follow_up: search re-run on `standalone_question` (also used for closest passages and the
  web query fallback). Router sees the title, format/extent and the user's own last 4 messages only — never document
  text or earlier answers. Timeout `INTENT_TIMEOUT_S` (5 s) or any error → document question. `usage.intent` records
  kind, model, ms, tokens, error.
- An earlier regex small-talk filter was replaced by the router (owner: rules don't generalise) and removed.
- Tests: backend 422 (router unit tests; API: small talk returns without waiting for a hanging search, follow-up
  searched as restated, router timeout still answers with citations, planner on fast model), frontend 149. Brave on the
  isolated stack (fake model): small talk reply, JSON + CSV smokes green.
- Router eval: `eval/datasets/intent_routing.jsonl` (98 synthetic messages: plain, typos, 10 languages, about-EveryDoc,
  mixed, short questions, follow-ups) + `eval/runners/run_intent.py` (calls the router directly; titles only, no
  document content). Live on gemini-3.5-flash-lite, INTENT_TIMEOUT_S=30, concurrency 2:
  - before the prompt fix (`intent_routing-20261129T173615Z`): 96.4% of the 83 answered; 2 questions read as small
    talk ("thank you clause", "what can I return?").
  - after (`intent_routing-20261129T174214Z`): **100% of the 84 answered, 0 questions read as small talk**; follow-up
    restatements all kept required words. 14 calls failed with Gemini TransientError (429/503 after the SDK's retries,
    ~18 s): rate limiting on the free tier. p50 ~0.75 s; tail ~18 s from those retries. In the app the 5 s timeout
    turns such failures into document questions (safe, but small talk then gets a normal answer path).
  - Owner (2026-11-29): keep these completed runs; no more reruns while rate limited. CSV/XLSX/JSON planning on
    flash-lite still not measured live.
- Tracing (owner, 2026-11-29): top-level traces are named `run_<n>` (Postgres sequence `trace_runs`, migration 0006;
  operation in metadata + tags); steps keep their names (intent, retrieve, compute, web_lookup). Each step shows clean
  inputs/outputs (ids, model, counts, status, route, citations); question/answer/reply text only with
  TRACE_CONTENT=true. The many root "intent" traces came from the eval runner calling the router directly; it is now
  one `eval_intent` trace per run. Known (pre-existing): langsmith's generator wrapper doesn't forward aclose(), so a
  stopped answer's cleanup runs when the event loop finalises the generator. Migration 0006 is applied to the dev DB.
- Config (owner, 2026-11-29): `.env` holds secrets only (DATABASE_URL, ADMIN_TOKEN, *_API_KEY). Everything else is in
  `backend/config.json`, grouped in sections (CORE, LANGSMITH, LIMITS, LLM, GROQ, WEB_SEARCH, EMBEDDINGS) and
  flattened on load; `{APP_ENV}` in any text setting is filled with the final APP_ENV (`LANGSMITH_AGENT_ID:
  "everydoc-{APP_ENV}"`). Env vars still override config.json for deployments. The local `.env` still has 6 non-secret
  lines (DATA_DIR, CORS_ORIGINS, LOCAL_OWNER_ID, LOCAL_WORKSPACE_ID, LLM_PROVIDER, LANGSMITH_ENDPOINT) with the same
  values as config.json; .env outranks config.json, so the owner should delete them.

## M7 — JSON / JSON Lines (2026-11-29, ADR-0008, evidence D15)
- Format module `backend/extraction/formats/json/`: `parse.py` (own iterative parser, exact spans, stdlib C
  `scanstring`; JSONC tolerated, JSON Lines as a virtual root array), `extractor.py` (arrays of 2+ objects → tables via
  `extraction/tabular`, rows `$.orders[4]: …`; everything else path-value lines; long nested cells → `{12 keys}` + own
  lines), `locate.py`, `query.py` (`JsonPlan`: each query names its array path), `handler.py` (`json`: .json/.jsonc,
  `jsonl`: .jsonl/.ndjson). No new dependency.
- `JsonLocation{regions:[{path, char_start, char_end, line_start, line_end, keys}], nodes, truncated}`; label = JSONPath;
  computed runs are slice paths `$.products[3:51]['category','stock']`.
- Shared changes (format-free): tabular `Target.row_label`; `QueryTool.wanted(meta)` + one engine line, so a JSON with
  no arrays of objects skips the planning call; fake provider plans `JsonPlan`; check_gold handles JSON.
- Viewer `viewers/json/`: TS mirror parser (parity fixture), virtualised tree (line numbers, names/indices, typed
  values, sizes, "N records" + table icon, previews), selected-value bar (path, type, full value, syntax, expand/collapse
  all), Raw = TXT viewer. Regions matched to nodes by span; citations expand branches, wash exact values, pin, carry to
  Raw. Keyboard: arrows, Enter. Fixed in shared chrome: the "1 of 12" evidence pager no longer wraps.
- Eval: `eval/datasets/kestrel_json_synthetic.jsonl` (12 answerable + 2 unanswerable) on a generated fictional shop
  export (`backend/tests/jsongen.py`, JSONC). check_gold ok. **Not run against Gemini/Groq yet.**
- Tests: backend 415 (46 JSON + 3 API), frontend 149 (20 JSON). E2E `frontend/web/e2e/json-smoke.mjs` green in Brave
  on an isolated stack (DB everydoc_e2e, ports 8001/5174, fake model, `EVERYDOC_ENV_FILE= EVERYDOC_CONFIG_FILE=` — without
  these the `.env` key wins); CSV + XLSX smokes still green. Dark, light, find, zoom, mobile screenshots reviewed.
- Measured (M2 CPU, generated 1.8 MB): 15k-record .json extract 0.63 s, grouped query 0.48 s, 153 MB; 20k-record
  .jsonl 1.09 s, 0.92 s, 222 MB.

### M7 known limitations
- Not tested on real-world JSON (API dumps, logs, configs). Needs owner samples.
- Arrays nested in records (orders[*].items) are separate small tables; no flattening or joins across arrays.
- Null and missing members are both empty cells in tables (lines still show `null`); duplicate keys: table keeps last.
- Strings in path-value lines have whitespace runs collapsed (quote matching normalises whitespace anyway).
- Raw view has no syntax colouring. Toolbar can clip the Tree/Raw toggle when the find box is open on narrow panels.
- Pre-existing, not from M7: `npx tsc -b` fails at HEAD in `features/chat/AssistantMessage.tsx` and `ChatPanel.tsx`
  (`findLast` needs lib es2023; a stale `complete` property). `vite build` itself succeeds.

## New question opens at the top (2026-11-29, owner request)
- On send, the conversation smooth-scrolls so the new question sits at the top of the panel (24 px); earlier turns
  are above the fold, one scroll up. A measured spacer after the last answer (`ChatPanel` `measureRoom`) lets the latest
  turn reach the top; the answer grows below without moving the view; following resumes only when the reader scrolls
  to the end of a long answer. No remounting of earlier messages.
- E2E `frontend/web/e2e/chat-scroll-smoke.mjs` green in Brave: glide over 18 frames, monotonic, question 2 at 24 px,
  question 1 above the fold, stays put after the answer finishes, scroll up restores it, page never scrolls. CSV and
  XLSX smokes still green. Frontend unit tests 129 (jsdom has no layout: covered by the e2e).

## Reading-pace streaming (2026-11-29, owner request: "too fast to follow")
- Reveal slowed to reading pace: ~60 chars/s (~12 words/s), backlog worked off over ~4 s, capped at 180 chars/s.
  Whole words only, each fading in (420 ms, slight blur; `features/chat/Words.tsx`, `.ad-word`); no fade replay at the
  live→saved handover; a live answer that arrived whole still reveals. Fixed on the way: a negative first frame delta
  (frame clock vs `performance.now()`) could push the reveal below zero and stall it.
- Verified in Brave (fake model): a 79-char answer appears word by word over ~1.6 s (was one frame). One ~0.5 s pause
  seen mid-reveal in headless Brave, not diagnosed. Frontend 129 tests, three green runs. **Not yet watched with live
  Gemini/Groq streams; the pace constants are at the top of `smoothReveal.ts`.**

## Page shift fix (2026-11-29, owner bug report)
- The whole app moved up after an answer, leaving a blank band under it. Cause: the chat's autoscroll used
  `scrollIntoView`, which also scrolls every ancestor, the page root included. Fix: the chat sets its own panel's
  `scrollTop`; `html, body, #root` are `overflow: hidden` (every screen scrolls inside its own panel). Regression test
  in `stop.test.tsx`; both e2e smokes now assert the page never scrolled (green in Brave).

## Smooth streaming (2026-11-29, owner request)
- Owner: streaming felt jerky. Cause: providers send text in bursts (Gemini: a sentence every few hundred ms) and the
  UI painted each burst in one frame; autoscroll jumped per event; the caret blinked hard.
- Fix (frontend only): `features/chat/smoothReveal.ts` reveals received text per animation frame (backlog drained in
  ~250 ms, ≥ 90 chars/s, monotonic, continues across the live→saved handover by message id); citation pills wait for
  their segment; thinking text uses it too; chat sticks to the bottom via ResizeObserver unless the reader scrolled
  up; caret pulses. Reduced motion: no animation.
- Verified in Brave (isolated stack, fake model): before, a 49-character burst landed in one frame; now the answer
  grows ~2 characters per frame over ~550 ms with no backwards steps. Tests: frontend 128 (new reveal test; mark and
  thinking tests wait for the reveal). **Not yet watched with live Gemini/Groq streams.**

## M6 — XLSX (2026-11-29, ADR-0007, evidence D14)
- Refactor first (no behaviour change, CSV/DOCX suites green): `extraction/ooxml.py` (package safety, shared by
  DOCX and XLSX) and `extraction/tabular/` (header rules, row blocks, cell locator, table query engine, shared by CSV
  and XLSX; `Table.exact` keeps the number behind a rounded display). Frontend: `viewers/grid/Grid.tsx` (shared
  virtualised grid, now with merged cells); CsvViewer rebuilt on it.
- Format module `backend/extraction/formats/xlsx/`: `workbook.py` (reader, streamed sheets, shared formulas
  expanded), `formula.py` (parser), `functions.py` (~95 functions, Excel value rules), `evaluate.py` (computes only
  formulas with no saved result; cycles, volatile/unknown functions, table/external refs → "not computed: reason";
  5 M step budget), `numfmt.py` (display formats, ISO dates, half-away rounding), `extractor.py`, `locate.py`,
  `query.py` (`WorkbookPlan`: each query names its sheet), `handler.py`. No new dependency.
- Blocks: one table per sheet, section `Sheet <name>` (+ hidden), `Row 20 (hidden row):`, `X (hidden column)`;
  `Formula in D5: =SUM(D2:D4) (no saved result; computed by EveryDoc)` under its row (cached formulas only listed on
  sheets with ≤ 500 formulas). `XlsxLocation{sheet, sheet_name, regions, rows, columns, truncated}`, label
  `Summary!A6:B6` / `Sales, 47 rows, Region`. Extent "3 sheets, 72 rows".
- Generic renditions hook: `ExtractResult.renditions` → stored content-addressed (`Storage.put_bytes`), keys in
  version metadata, `GET /api/documents/{id}/renditions/{name}` (gzip, owner-scoped), `DocumentOut.renditions_url`,
  purged with the document. XLSX emits `workbook.json` + `sheet-N.json`.
- Viewer `viewers/xlsx/XlsxViewer.tsx`: sheet tabs (hidden marked, evidence dot), column letters, spreadsheet rows,
  merges, hidden rows/columns hatched, formula bar with "Computed by EveryDoc" / "Not computed", computed-cell corner
  marks, workbook-wide find, citations open their sheet. Lazy chunk 6.6 KB / 3.0 KB gzip.
- Eval: `eval/datasets/fernleaf_xlsx_synthetic.jsonl` (13 answerable + 2 unanswerable) on a generated fictional
  sales workbook (`backend/tests/xlsxgen.py`: saved results on Sales, unsaved on Summary, hidden Notes sheet, a
  defined name, TODAY()). Gold computed with `Decimal`; `check_gold.py` (now CSV + XLSX) ok. `gold_rows` per sheet.
  **Not run against Gemini/Groq yet.**
- Tests: backend 366 (100 XLSX unit + 3 API: upload→renditions→ask→computed citation, delete purges renditions,
  password file), frontend 127 (14 XLSX). E2E `frontend/web/e2e/xlsx-smoke.mjs` and `csv-smoke.mjs` green in Brave
  on an isolated stack (own DB, ports 8001/5174, fake model); dark, light, zoomed, mobile screenshots reviewed.
- Measured (M2 CPU, generated sheets): 20k rows / 20k unsaved formulas → extract 2.9 s (sandbox), 198 MB peak;
  100k rows / 100k unsaved formulas → extract 13.1 s, one query 8.0 s, 744 MB peak, renditions 1.6 MB gzipped.

### M6 known limitations
- Not tested on real Excel / Google Sheets / LibreOffice files — all fixtures are generated. Needs owner samples.
- Formula coverage: ~95 functions; others, volatile functions, structured (Table[Col]) and external references,
  array constants/dynamic arrays, unions and 3-D references are reported as not computed. Our results are not yet
  compared with Excel's on a shared corpus. Stale saved results are shown as saved (never recomputed).
- Dates always show in ISO form, whatever the cell's format; fractions show in General form.
- Charts, images, pivot tables, comments/notes, data validation, conditional formatting, rich-text styling and
  cell colours are not read or shown. Chart sheets are skipped.
- Queries read one sheet each (no lookups across sheets); ≤ 3 queries per question, as CSV.
- Each question re-reads the workbook and recomputes the queried sheet's unsaved formulas (8 s at 100k rows).
- Sheets wider than 1,000 columns are refused; ≤ 2 M filled cells per workbook.

## Web search as a separate tool (2026-11-28, owner request, D13, uncommitted)
- Google Search grounding removed (Gemini `web_answer`, `grounded_result`, the sandboxed Google chip). Providers no
  longer do web search; `backend/websearch/` (`WebSearch` interface: Tavily via httpx, keyless `ddgs`) +
  `backend/answering/web.py` (provider-independent: Gemini and Groq). The answer schema's `web_query` is the tool
  call. Web answers quote numbered sources; segments kept only if quotes are found and numbers appear in the sources.
- Config: `WEB_SEARCH_PROVIDER` (auto|tavily|ddgs), `TAVILY_API_KEY` (.env), `WEB_SEARCH_MAX_RESULTS`=5,
  `WEB_SEARCH_TIMEOUT_S`=15. New deps: `ddgs` 9.16.1 (MIT), `httpx` made direct. UI shows "via <engine>".
- Tests: backend 245 (`test_websearch.py` 13: Tavily request/mapping/errors, ddgs mapping/empty/throttle, engine
  choice, quote + number verification, lookup states, prompt; API web tests use a test engine). Frontend 98.
- Live: ddgs + Gemini and ddgs + Groq both answered "BLEU stands for bilingual evaluation understudy" with a verified
  Wikipedia quote. ddgs measured flaky (throttled minutes after a burst). Tavily not tried live (no key).

## M5 fix — sums over real-world CSVs (2026-11-28)
- Bug: "sum of all the versions in column B" on a CSV with 2 title lines above the header answered "The document
  doesn't say" and searched the web. Causes: (1) header only looked for in record 1, so columns were "Column A..E"
  and the header text counted as data; (2) a sum needed ≥ 90% numeric cells (column had 24/28: ranges like
  "3.9-3.93"), so the query was dropped silently; (3) abstain always fell back to web search.
- Fix: header found below up to 10 title lines (preamble = own block, viewer shows it above the data, parity fixture
  `title-rows.csv`); number column = ≥ 50% numeric (`NUMBER_SHARE`), evidence names left-out cells, schema shows
  `not_numbers`; no web fallback when the planner returned queries. Abstain copy now says what happens next.
- Real file: header row 3, sum = 106.74, 3 ranges named as left out. Backend 258 tests, frontend 100.
- Existing CSVs need re-upload to pick up the new header detection.
- Session delete keeps the document + index (by design). Added admin-only
  `DELETE /api/admin/documents/{id}` (header `X-Admin-Token` = `ADMIN_TOKEN`; unset = 404): DB cascade removes
  versions, blocks, chunks/embeddings, sessions, messages; stored original removed once no version uses it
  (content-addressed, shared by identical uploads); 409 while ingesting; audit `document.delete`. No UI yet.
- Home: each recent document shows when it was added ("3 min ago"; hover = added + ready times, new
  `DocumentOut.ingested_at`). Files can be dropped anywhere in the app (`FileDrop`, full-window "+" target): the drop
  opens Home and starts a new conversation. Upload flow shared via `features/home/upload.ts`.
- Deleting a conversation is a hard delete; deleting the **last** conversation about a document also erases the
  document (file, text, index) via `core/purge.py` (shared with the admin endpoint). 409 while the document is still
  processing. Response `{document_deleted}`. Sidebar "Terms" opens the terms dialog (`features/legal/terms_and_conditions.json`,
  must match backend behaviour); the first delete in a browser shows a notice linking to them, later deletes use
  the inline confirm. Terms text is a plain-language draft, not legal review.

## M5 — CSV (2026-11-28, ADR-0006, evidence D12)
- Format module `backend/extraction/formats/csv/`: own RFC 4180 tokeniser (Python csv semantics, but an unclosed
  quote fails the file), deterministic delimiter (`,` tab `;` `|`) and header rules, decoding shared with TXT.
  `.csv` and `.tsv`. Rows = file records from 1 (header and title lines included, blank lines count). No new dependency.
- Blocks: ≤ 40 rows / ~1,500 chars, `Columns: …` + `Row 12: a | b | c`, every cell span recorded → quotes map to exact
  cells. `CsvLocation{regions:[{row_start,row_end,col_start,col_end}], rows, columns, truncated}`; labels
  "row 12, Total", "rows 3–5", "47 rows, Region and Units". Extent "120 rows, 11 columns". Limit = `MAX_TEXT_CHARS`,
  1,000 columns.
- **Table queries**: one planning call (schema + examples + question → declarative `TablePlan`: where / group_by /
  count|sum|average|median|min|max|count_distinct|rows, ≤ 3 queries), run over the whole original in the parsing
  sandbox (`QUERY_TIMEOUT_S`=30). Results are evidence blocks "Computed from the whole table by EveryDoc" citing the
  cells read. Model-written values are never echoed into evidence unless found in the column (or a number/ISO date).
  Numbers keep the column's decimals (the numeric check compares strings). Failures degrade to row-only answers.
- One-time generic hook: `registry.QueryTool` + `backend/answering/computed.py`; engine prepends computed blocks;
  prompt rule "never do arithmetic, cite computed blocks". `usage.computed` = {queries, results, tokens, ms, error?}.
- Viewer `viewers/csv/CsvViewer.tsx`: hand-written virtualised grid (rows + columns windowed), sticky header and row
  gutter, number columns right-aligned, cell wash + gutter pin, region stepper, find, zoom/fit. Parser mirrored in
  `csv.ts` (parity over 9 fixtures from `backend/tests/csvgen.py`). Lazy chunk 7.7 KB / 3.6 KB gzip.
- Eval: `eval/datasets/lumen_csv_synthetic.jsonl` (12 answerable + 2 unanswerable) on a generated fictional order
  log; gold computed with `Decimal` in the generator, independently of the engine. `check_gold.py` runs each
  `gold_plan` through the engine (ok); runner scores `gold_rows`. **Not run against Gemini/Groq yet.**
- Tests: backend 235 (95 new: 90 CSV unit tests + 5 API: upload→ask→computed citation, lookup cites rows, planner
  failure degrades, TSV + binary-as-CSV, malformed). Frontend 98 (27 new: parity,
  tokeniser, virtualisation, wash/pin/scroll, header evidence, stepper, find, zoom, error, click-through).
  E2E `frontend/web/e2e/csv-smoke.mjs` green in Brave on an isolated stack (own DB, ports 8001/5174, fake model);
  dark, light, zoomed, mobile screenshots reviewed.
- Measured (M2, CPU parse): 1.66 M chars / 19,200 rows → extract 0.80 s in the sandbox (1,665 blocks); a 1-query plan
  0.31 s, a 3-query plan 0.42 s (includes process spawn). Embedding 1,665 chunks not measured (≈3 min at the M1 rate).

### M5 known limitations
- Not tested on real exports (Excel, Google Sheets, database dumps) — all fixtures are generated. Needs owner samples.
- Header detection is heuristic: a text-only file without a header has its first row taken as the header.
- Decimal commas (`1.234,5`) are read as text/thousands; dates order correctly only in ISO form.
- No joins, no arithmetic between columns, ≤ 3 queries per question, ≤ 50 rows/groups per result.
- Cells over 1,000 chars are cut in blocks (queries still see the full cell). Inner newlines show as spaces.
- A computed result over thousands of scattered rows cites its first 300 regions (`truncated`); the stepper walks
  one rectangle at a time (two per row when the cells read aren't adjacent).
- One extra LLM call per CSV question. The planning prompt carries 3 example values per column (document text).

## M4 — DOCX (2026-11-27, owner chose native HTML over LibreOffice → PDF)
- Format module `backend/extraction/formats/docx/`: OOXML read with stdlib zipfile + ElementTree (no new backend
  dependency). Paragraph order mirrors docx-preview's traversal (body, table cells, content controls; field codes
  and deleted text skipped; tabs/line breaks/symbols kept), so `DocxRegion.para` = n-th rendered `<p>` (ADR-0005).
  Headings from style names / outline level (Title = level 0), list items from numbering, quotes from style.
  Tables become row blocks (`cell | cell`) with a segment map; a quote across cells = one region per cell.
  Labels "paragraph 15" / "table 1, rows 2–3"; extent "284 words". Safety: part size cap 64 MB, ratio cap 200×,
  DTD/ENTITY refused, password-protected / macro-enabled files refused with clear messages.
- Shared `backend/extraction/split.py` (block cutting) now used by text and DOCX.
- Viewer `viewers/docx/DocxViewer.tsx` with docx-preview 0.4.1 (new frontend dep, evidence D11): `breakPages: false`,
  sanitised links/images, paragraph wash + exact quote paint + margin pin, find, zoom (fit-width default, re-fit on
  resize). Lazy chunk 53 KB gzip.
- Eval: `eval/datasets/harbor_docx_synthetic.jsonl` (13 answerable + 2 unanswerable) on a generated fictional
  agreement (`backend/tests/docxgen.py`, deterministic; `uv run python -m backend.tests.docxgen` rewrites the eval
  file and viewer fixtures). Gold checked with `check_gold.py` (now also DOCX). Runner supports `gold_paras` and
  generated documents. Harness run OK against the fake model (not recorded). **Not run against Gemini/Groq yet.**
- Tests: backend 140 (25 new DOCX + API upload→ask→cite + renamed-zip failure), frontend 71 (8 new incl.
  backend↔viewer paragraph parity on the same .docx, sanitising, offsets across tab/br, highlight/pin, click-through).
  E2E `frontend/web/e2e/docx-smoke.mjs` green in Brave on an isolated stack (fake model): exact quote painted,
  pin aligned before/after zoom; dark, light, zoomed, mobile screenshots reviewed.

### M4 known limitations
- Not tested on real Word-authored files yet — all fixtures are generated. Needs owner samples.
- Headers, footers, footnotes, endnotes, text boxes and comments are not read for answers (headers/footers/notes
  and text boxes are shown). Content controls inside table cells are skipped (docx-preview skips them too).
- Exact-quote paint can be off after a footnote marker in the same paragraph (paragraph wash still correct).
- Layout is close to Word, not page-exact: one continuous page per section, no page numbers or page jump.
- Hidden (`vanish`) text is read and may be cited though it isn't visible. Images are shown but not read (OCR is M10).
- Large-document performance not measured (whole document renders at once; no virtualisation).

## Groq provider + picker tabs (2026-11-27, owner request, uncommitted, not pushed)
- `GROQ_API_KEY` adds a Groq tab to the model picker next to Gemini; `backend/llm/router.py` sends each request to
  the picked model's provider. `LLM_PROVIDER` picks the default tab. Gemini flow unchanged.
- Groq models (config.json `GROQ_MODELS_ENABLED`): qwen/qwen3.8-27b (thinking off by default; "off*" spec, now
  supported for any model), openai/gpt-oss-120b and -20b (low/medium*/high). Reasoning shows as the thought block.
- One JSON-mode call per answer; `GROQ_CONTEXT_TOKEN_BUDGET=4000` (free plan: 7,000 input tokens/min); passage
  search trims to the budget. Verified live with the owner's key (TECHNOLOGY_EVALUATION D10).
- Tests: `backend/tests/test_groq_provider.py`, `frontend/web/src/features/chat/modelTabs.test.tsx`.

## Failed answers always get a readable reply (2026-11-27, owner request, uncommitted)
- Engine: retrieval now runs inside the guarded block, so a question always gets a saved assistant message (it used
  to be left with no reply when retrieval failed). Errors are stored in `usage.error` (our wording only) and
  returned as `MessageOut.error`. New wording covers model busy (`llm_busy`) and a general failure (`answer_failed`).
- UI: an error reply shows the EveryDoc mark + an alert line. Older questions with no saved reply show
  "No answer was saved for this question. Try asking again."
- Tests: `test_retrieval_failure_still_saves_a_readable_reply`, busy-message assert, frontend failed-answer test.

## Brand mark + animated answer row (2026-11-27, owner request, uncommitted)
- Owner's logo and wordmark replace the old mark (`components/Logo.tsx`, theme-aware `--logo-*` tokens, favicon).
- Answers render beside an animated `LogoMark` (thinking / streaming / idle; draw-in on a new answer). See DESIGN.md.
- Tests: 2 new in `AssistantMessage.test.tsx`. Verified visually in Brave (dark + light, thinking frames).

## Gemini retry policy (2026-11-27, owner request, uncommitted)
- Follows Google's retry guidance: exponential backoff + jitter, only 408/429/5xx and network errors, max 5 attempts.
- Done with the SDK's own `HttpRetryOptions` (google-genai 3.6.1 retries **only** if `retry_options` is set; verified
  in `_api_client.retry_args`). Waits ~1/2/4/8 s + ≤1 s jitter, 60 s cap. Hand-rolled loops in
  `stream_json`, `web_answer`, `check` removed. Stream failures after output starts are not retried by the SDK;
  they still surface as `TransientError` and the engine resets + restarts once.
- Tests: `backend/tests/test_gemini_retry.py` (5 attempts on 503, 1 on 400, backoff params).
- Note: each attempt has its own `LLM_TIMEOUT_S`, so worst case ≈ 5 × timeout + backoff.

## M3 — TXT / Markdown (2026-11-26, uncommitted)
- Format module `backend/extraction/formats/text/`: decode (BOM → UTF-8 → Windows-1252 → reject, newlines
  normalised; mirrored in `viewers/text/text.ts`), plain-text paragraphs + conservative heading guesses (ALL CAPS,
  underlined, short numbered, run-in "2. Title."), Markdown blocks from markdown-it-py `token.map` (front matter,
  headings with nested section paths, list items, quotes, code, tables). Block content = exact source slice; long
  blocks split at line/sentence/word boundaries (≤ 2,000 chars). Limit `MAX_TEXT_CHARS` (2,000,000).
- `TextLocation` (code-point offsets + 1-based lines), locator + label (ADR-0004). One-time generalisation so later
  formats don't touch chat/citations/upload: citations, closest passages and outline carry `ref` ("lines 12–14");
  prompt says `location="…"`; handlers declare `label`, `media_type`, `extent()`; `GET /api/formats` drives the
  upload screen; `DocumentOut.extent` replaces "N pages" in the UI. Old stored citations fall back to `page`.
- Viewer `viewers/text/TextViewer.tsx`: source sheet, line numbers, Markdown styling, evidence marks + margin pin,
  ~30% placement, find, zoom, lazily rendered 200-line groups. Registered for `text` and `markdown`.
- Fixed on the way: eval runner used the removed `/api/documents/{id}/messages` endpoint (now one session per
  question); upload screen rejected non-PDF files picked before `/api/formats` loaded; chunk prefix uses the
  deepest heading; markdown-it-py declared directly (it was only transitive via the `ml` extra); `mypy --strict`
  on tests is clean again. Vite proxy target is `API_URL` (default `http://localhost:8000`).
- Eval: `apache_txt_synthetic` (14) and `zustand_md_synthetic` (13) with gold line ranges, checked by
  `eval/runners/check_gold.py`. **Not run against Gemini yet** (no key in the agent session).
- Tests: backend 87 (25 new: decoding, sniffing, block types, exact offsets incl. emoji, splitting, limits,
  malformed/binary/undecodable files, sandbox, locator, validator, API upload→ask→cite, formats). Frontend 50
  (16 new: decode parity, preview sanitising + line anchors + quote matching + toggle, code-point mapping, line marks, Markdown styling, find, viewer highlight/pin/find,
  citation click-through). E2E `frontend/web/e2e/text-smoke.mjs` green on the Markdown and TXT docs (isolated
  stack, fake model): pin on the first cited line, marks only on cited lines, evidence in view; dark, light, mobile
  screenshots reviewed.

- **Markdown Preview (owner request):** "Preview | Markdown" toggle at the viewer toolbar's top right (generic
  `ViewerState.modes`), Preview default, choice remembered. Rendered with markdown-it 15 (new frontend dep, evidence
  in TECHNOLOGY_EVALUATION D8), blocks anchored by source line; citations wash the block, paint the exact quote
  (CSS Highlight API) and pin; find works in both views. Sanitised: no raw HTML, no image loads, only http(s)/mailto
  links. Verified in Brave on the owner's `freya_workbench_poc` plan file; e2e covers both views.

- **Stop (owner bug report 2026-11-26):** Stop left the answer "streaming" (status line + stop button stayed),
  showed the question twice once history reloaded, and the server's save was cancelled with the request (question
  left without an answer). Now: the engine records a `stopped` answer keeping only verified segments, saved in a
  shielded scope; the UI ends the stream, drops unverified text, shows "Response stopped." and dedupes the question
  by `user_message_id`. Tests: backend stop-recording, reducer/message, ChatPanel stop flow.

- **Fuller answers + suggestion; preview highlight polish (owner request 2026-11-26):** prompt asks for the direct
  answer plus the supporting details the blocks give (often 3–6 cited segments, no padding). `AnswerOut.suggestion`
  is an optional, uncited next step (follow-up question / where to look), streamed as a `suggestion` event after
  validation, sent only for answers that cite something, capped at 400 chars, stored in `messages.suggestion`
  (migration 0004), shown under the answer with a lightbulb; dropped on stop/error/abstain. Preview wash is now a
  `::before` swiped in left to right (420 ms; off with reduced motion); list items put the bar left of the bullet;
  fenced code (e.g. file trees) is washed as one `<pre>` block instead of per-line strips, with the quote painted.
  Checked in Brave via a static CSS harness (bullet clearance, single tree block, swipe mid-frame); not yet with live
  Gemini answers.

- **Web lookup + config.json (owner request 2026-11-26):** `backend/config.json` holds product settings
  (`MODELS_ENABLED` model → levels with `*` default, replacing `LLM_MODELS`/`LLM_MODEL_THINKING`; limits; models;
  `WEB_SEARCH_ENABLED`; `APP_ENV`; `LANGSMITH_TRACING`; …). `.env` keeps secrets and machine values and overrides
  config.json, as does any env var (`EVERYDOC_CONFIG_FILE=""` disables it in tests). The owner's `.env` was trimmed;
  the original is at `.env.bak`. Web lookup (D9): the answer schema gets `web_query`; on abstention or a web_query,
  one Gemini Google-Search-grounded call runs (separate from the schema call) and keeps only attributed text; it is
  streamed as `web_searching` → `web`, stored in `messages.web` (migration 0005), and shown as "From the web" with
  sources and a sandboxed Google chip. **Not verified live: the owner's key gets 429 on every grounded call.**

### M3 known limitations
- Preview highlights are block-level when the quoted words aren't contiguous in rendered text (e.g. a quote that
  includes a link URL); the Markdown view is always exact. Images in Markdown are never loaded.
- Plain-text heading detection is heuristic; numbered-list lines of ≤ 6 words can be taken as headings.
- Wrapped lines in hard-wrapped TXT don't keep their indent.
- Find is disabled for texts whose lower-casing changes length (rare scripts).
- Large-file behaviour (2M chars) not measured. Encodings other than UTF-8/UTF-16/Windows-1252 are rejected.

## Post-M1: model choice + thinking (2026-11-25, owner request, uncommitted per owner)
- `.env`: `LLM_MODELS` (picker list; `LLM_ANSWER_MODEL` is the default and always included), `LLM_THINKING_LEVELS`,
  `LLM_THINKING_DEFAULT`, `MAX_QUESTION_CHARS`. `GET /api/models` returns each model's input/output token limits and
  whether it thinks (from `models.get`, no generation), the allowed levels and the question limit.
- Ask accepts `model` + `thinking` (level or `off`), validated against the lists (422 otherwise). Gemini
  `ThinkingConfig(thinking_level, include_thoughts=True)`; thought parts stream as `thinking_delta`, are stored in
  `messages.reasoning` (migration `0003`), and are never treated as evidence. A model rejecting an option (HTTP 400)
  returns `unsupported_option` with the model's message. Internal aliases in reasoning ("Block b130") are shown as pages.
- UI: composer has Thinking and Model menus (remembered per browser) and a `n / 4,000` character counter. Claude
  Code–style thinking block: turning clay ✻ glyph + shimmering "Thinking" + timer and latest-line preview while live;
  collapses to "✻ Thought for 8.4s", expands to the summary (headings/bold rendered) with a note that only the
  answer is checked. Thinking time = request start → first answer text.
- Verified live: `gemini-3.5-flash-lite` reports `thinking: true`, 1,048,576 input tokens; MEDIUM returns thought
  summaries. Other levels and other models were not probed live (owner declined the sweep) — unsupported combinations
  surface as a clear error.
- Per-model levels: `LLM_MODEL_THINKING` JSON (`{"model":"low,medium*,high"}`, `*` = default) from the owner's
  table (unverified by us). Menu shows only the selected model's levels; server and client clamp unsupported picks
  to the nearest level (minimal->low, xhigh->high). Failed model lookups are cached 5 min (picker loads fast).
  Live: 8 of 10 configured models available; `gemini-3.1-pro-preview` and `gemini-3-flash-preview` are not
  accessible with the current key (shown disabled).
- Sidebar tooltip: full conversation title on hover/focus when truncated; palette tokens; 140 ms fade/slide.
- Tests: backend 59, frontend 34, e2e with real thinking green.

## Post-M1 change (2026-11-25, owner request)
- `.env` is authoritative over shell env (pydantic-settings source order); tests opt out via `EVERYDOC_ENV_FILE=""`.
- **Conversations:** `chat_sessions` table (migration `0002`, reversible, existing history migrated one session per
  document). API `/api/sessions` (list, create, rename, delete, messages, ask). The model's context is the open
  session only — verified by a test that a second session on the same document never sees the first's questions.
  Title = first question (cut at a word boundary). `/api/documents/{id}/outline` returns headings.
- **UI redesign:** collapsible sidebar with grouped conversations (rename, two-step delete, Ctrl/Cmd+B, mobile
  drawer), home view, grounded section starters, quote-block sources, numbered pills, "what is being read" status,
  **margin notes** (numbered clay tab pinned beside the evidence), Sections menu, typed page jump, evidence placed
  ~30% down so the toolbar shows the cited page. Design notes in `docs/DESIGN.md`.
- Alembic now ignores procrastinate tables and declares the GIN/HNSW indexes (`alembic check` clean).
- Tests: backend 45, frontend 21, e2e smoke (new flow, real Gemini) green.

## M1 done
- Backend (FastAPI, SQLAlchemy async, Alembic, procrastinate, pypdfium2, google-genai, sentence-transformers):
  upload (raw streamed body, size cap, ext + magic bytes) → immutable content-addressed storage → queue →
  sandboxed extraction (child process, timeout, RLIMIT_AS on Linux) → IR blocks with word boxes →
  chunks + FTS + local embeddings → ready. Cancel (incl. abort of running jobs) and retry.
- Answering: router (full document ≤ 120k tokens, else FTS + pgvector RRF + neighbour expansion), streamed
  structured output, per-segment citation validation (exact → normalised → fuzzy ≥ 90; numbers must appear in
  cited text), IR-derived highlight rects, abstain with closest passages, one automatic restart on mid-stream
  provider failure, unvalidated text retracted on failure.
- Frontend (React 19, Vite, Tailwind 4, Zustand, TanStack Query, react-resizable-panels 4, pdf.js 6):
  split workspace (persisted, collapsible, keyboard), mobile tabs, upload/processing/failed states, streaming
  chat, citation numerals + evidence rows, click-to-highlight with multi-region stepping, find, zoom,
  dark default + light toggle.
- Observability: `@traced` LangSmith wrapper (inputs/outputs hidden by default), JSON logs with request ids,
  token/latency usage per answer, audit log rows.
- Compose: postgres (dev default) + full profile (migrate/api/worker/web). Web image builds.

## Tests (all green 2026-11-25)
- Backend: 41 pytest (extraction incl. 4 rotations × CropBox, malformed/truncated/no-text/page-limit, sandbox
  timeout/crash, normaliser, fabricated + foreign citations, numeric check, streaming events, owner scoping,
  range requests, cancel/retry/abort, mid-stream failure + restart, config parsing). ruff + mypy --strict clean.
- Frontend: 14 vitest (SSE parser, answer reducer incl. reset, geometry incl. rotation, registry, WCAG token
  contrast, citation click → viewer state, retraction, abstain, low-confidence). tsc + eslint clean.
- E2E: `frontend/web/e2e/smoke.mjs` (real stack, real Gemini, Brave headless): ask → click citation →
  highlight on the cited page; dark, light and mobile screenshots reviewed.
- Eval: synthetic smoke baseline recorded in `docs/EVAL_TARGETS.md`.

## Decisions made during M1 (beyond M0)
| Decision | Why |
|---|---|
| PDF rects stored in raw PDF user space (not CropBox-relative) | pdf.js applies CropBox + rotation itself; zero conversion code; verified by tests under 4 rotations × CropBox |
| Model sees per-request block aliases `b0..bn` | Live test: Gemini truncated `pdf:8:7:38b2d058` → citations rejected. Aliases fixed it and cut prompt ~17% |
| Embeddings in bf16 on MPS, fp32 on CPU | fp16 on MPS returned wrong rankings for harrier (measured); bf16 correct and fastest |
| Ingestion state folded into `document_versions` (no separate jobs table) | One job per version; less code; procrastinate keeps its own job table |
| Progress via 1 s polling, not SSE | Simpler; fine for one active document |
| Gemini startup check: 404/403 fail loudly; 503 overload only warns | Models were overloaded during testing; existence is still verified via `models.get` |
| shadcn/ui not adopted | UI needs ~6 primitives; hand-written with design tokens is smaller |

## Measured
- Ingest, Attention paper (15 pp, 461 blocks, 48 chunks): 8 s end to end on MPS.
- harrier-oss-v1-270m: MPS bf16 9.0 chunks/s, 879 MB peak RSS; CPU fp32 0.6 chunks/s (Docker mode is slow).
- Answer: ~2 s p50, ~24.8k input tokens on full-context route.
- Verified via API: `gemini-3.6-flash`, `gemini-3.5-flash-lite` input limit 1,048,576 tokens; structured output works on both. `gemini-3.8-flash` exists but returned 503 (overloaded) during all M1 tests — structured output on it still unverified.

## Known limitations
- Figure labels in papers can be detected as headings (affects section_path only).
- Reading order is PDFium content order + line grouping; complex multi-column/table layouts untested on real samples.
- Scanned PDFs fail with `no_text_layer` (OCR is M10). Encrypted PDFs fail with a clear message (no test fixture).
- macOS has no /proc: the resident-memory cap applies only on Linux; the timeout applies everywhere.
- No PDF thumbnails yet. No Playwright test runner — a playwright-core script using an installed browser.
- Hybrid retrieval exercised only in tests (live docs fit the full-context budget).

## Blocked / waiting on owner
- Evaluation documents + questions (blocks M2).
- `LANGSMITH_API_KEY` (tracing is a no-op until set).

## Next
- M12: owner review; try real videos (phone, screen recording, a 60-minute meeting); browser pass of Correct mode
  on a video; then M2 when evaluation documents arrive, or M-Prod (owner's call).
0. Restart the dev API + worker (they predate M4), then run the DOCX baseline:
   `uv run python -m eval.runners.run_eval eval/datasets/harbor_docx_synthetic.jsonl`; try real .docx files.
1. Run the TXT/MD baselines against Gemini:
   `uv run python -m eval.runners.run_eval eval/datasets/apache_txt_synthetic.jsonl` and `…/zustand_md_synthetic.jsonl`,
   and re-run `attention_synthetic.jsonl` for PDF regressions (prompt now says `location=` instead of `page=`).
2. Run the CSV, XLSX and JSON baselines: `uv run python -m eval.runners.run_eval eval/datasets/lumen_csv_synthetic.jsonl`,
   `…/fernleaf_xlsx_synthetic.jsonl`, `…/kestrel_json_synthetic.jsonl`; try real exports. 3. Owner review of M1 + M3–M7.
   4. M2 once evaluation documents arrive. 5. Run the XML baseline:
   `uv run python -m eval.runners.run_eval eval/datasets/wrenfield_xml_synthetic.jsonl`; try real XML files.
   6. M9: try real decks; run `uv run python -m eval.runners.run_eval eval/datasets/kittiwake_pptx_synthetic.jsonl`;
   build the worker image (LibreOffice + Noto CJK) with the owner's OK and check CJK rendering on Linux.
   7. M10 Images/OCR after owner review of M9.
