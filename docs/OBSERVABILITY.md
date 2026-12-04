# Observability and redaction policy

What leaves an EveryDoc server for monitoring, and what never does. Brief §9 and rule 7 of `CLAUDE.md` ("no raw
document content in logs or traces") are the source of this policy. The code enforces it and tests check it. When the
code and this page disagree, the code is a bug.

## Principle

Users trust us with private documents. Monitoring carries **identifiers, counts, timings, statuses and code
locations**, never **what a user wrote or uploaded**. That covers document text, questions, answers, quotes, file
names, titles, share tokens, email addresses and IP addresses.

## Destinations

| Destination | Purpose | Sent | Never sent |
|---|---|---|---|
| Logs (stdout JSON, `core/logging.py`) | Operations; stays on our hosts | Event names, ids, counts, request id, trace ids | Document or user text (rule 7) |
| OpenTelemetry (D26, `observability/otel.py`) | Request and job traces, any OTLP backend | Route templates, methods, statuses, declared scalar step inputs, `trace_metadata` | `Content`, URL paths and queries, exception messages (type only) |
| LangSmith (D6, `observability/tracing.py`) | LLM quality: steps, models, latencies, token counts | What each `@traced` step declares: ids, models, counts, statuses | `Content` (questions, answers, replies, search queries), unless the dev exception below applies |
| Sentry, backend (D35, `observability/errors.py`) | Unhandled errors and ERROR logs | Exception type, stack frames (file, function, line), our log event name and its extras (ids), request id, role, environment, release | Exception messages, local variables, source lines, request data (URL, headers, body, cookies), user, other libraries' log text and breadcrumbs |
| Sentry, browser (D35, `frontend/web/src/lib/errors.ts`) | Uncaught errors and rejections | Exception type, stack frames, page path with tokens and ids replaced (`/s/:token`) | Exception messages, page URL, breadcrumbs (console, clicks, fetches), user, extras |

Moderation (the NSFW classifier) and the malware scan (clamd) run on our own hosts. Uploads are never sent to a
third party for screening.

## Content tracing (the only exception)

`TRACE_CONTENT=true` sends `Content` values to LangSmith. It is for the owner's own test documents in local
development. **It is honoured only when `APP_ENV=local`** (`tracing.CONTENT_ENVS`). In any other environment the flag
is ignored and the process logs `trace_content_ignored` at start. A hosted deployment can't turn it on by mistake.

## Rules for code

1. Wrap any text from a document or a user in `Content` in a `@traced` `inputs`/`outputs` shape. `Content` is
   dropped at any depth, in nested dicts and lists too. A static test (`test_tracing.py`) fails if a shape reads an
   argument or attribute named `question`, `query`, `text`, `reply`, `answer`, `content`, `quote`, `filename`,
   `title` or `history` without `Content` (or `len()` and the like).
2. `trace_metadata(...)` and log `extra={...}` take ids, counts, scores, timings and statuses only.
3. Log messages are fixed event names (`ingest_failed`), never formatted with data. Sentry reports our message and
   extras. For any other library's log it reports only the exception type.
4. Exception messages can quote input (a JSON error shows the offending text). They stay in our own logs, under
   the request id. Sentry and OTel get the type.
5. No auto-instrumentation: Sentry's default and auto-enabling integrations are off (its `google_genai`
   integration would record prompts, and `httpx`/`sqlalchemy` record URLs and queries). OTel's beta instrumentation
   packages aren't used. Adding an integration means updating this page and its test.
6. Never use LangSmith's `wrap_gemini` (it records prompts). Never add real users' traces to a LangSmith dataset:
   datasets are kept forever.

## Retention and deletion (vendor docs read 2026-12-04)

- **LangSmith cloud**: traces are deleted after 14 days on base retention, or 180 days on extended. Feedback with
  `extend_trace_retention`, online evaluators and automation rules upgrade a trace to extended. Keep the workspace
  switch "Disable Extended Trace Retention" on for production. Single traces can be deleted with
  `POST /api/v1/runs/delete` (most within 6 hours). LangSmith says some metadata is kept for billing.
- **Sentry project settings** (set 2026-12-04 on `everydoc-server` and `everydoc-frontend`): data scrubber and its
  defaults on, "Prevent storing IP addresses" on, and the Advanced Data Scrubbing rule `$user.geo.**` → remove.
  Sentry derives a city from the connecting IP even when IPs aren't stored. That's why the rule exists, and why
  both SDK scrubs send `user: {ip_address: null}`. Keep all three for any new project.
- **Sentry**: a 30-day lookback on Developer, up to 90 days on Team and Business. A single event can't be deleted.
  Its whole issue can be, from the issue page. Server-side data scrubbing is on by default: leave it on, as a
  second net.
- **Account deletion** (part 7) leaves nothing personal in either service. Traces and error events hold only ids,
  which point to nothing once the account is purged.

## Regions

- **Sentry**: US (Iowa) or EU (Frankfurt), chosen when the organization is created and fixed after. Account and
  project metadata stay in the US either way.
- **LangSmith**: the US cloud (`api.smith.langchain.com`) is what we use. A self-hosted or BYOC deployment (Enterprise)
  keeps traces in our own cloud. An EU endpoint wasn't confirmed in the docs read: check before choosing one.
- The owner decides on regions when creating the accounts. This policy holds in any region, because no content is
  sent.

## If content leaks

1. Turn off the source: unset `LANGSMITH_TRACING` or `SENTRY_DSN`, then redeploy.
2. Delete what was sent: LangSmith runs through the delete API (trace ids from the run list), Sentry issues from
   the issue page.
3. Fix the code path, add a test that would have caught it, and record it in `PROGRESS.md`.

## Enforcement (tests)

- `test_tracing.py`: content dropped by default and at any depth; ignored outside `local`; the static check of every
  `@traced` shape.
- `test_errors.py`: a backend event carries no message, local variable, share token or third-party log text. A
  crashed request is reported with its request id. Only the chosen integrations run.
- `test_otel.py`: span attributes exclude `Content`, paths and messages.
- `frontend/web/src/lib/errors.test.ts` and `sentry.test.ts`: the browser event is scrubbed, both in the hook and
  end to end through the SDK.
