# Progress

Read this first every session. Update it last. Dated logs from before 2026-12-04: `docs/HISTORY.md`.

## Current state (2026-12-04)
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
9. **Deploy configs, runbooks, backups: in progress.** See below.
10. Load and large-file tests: not started.

## Part 9, in progress (2026-12-04)
Done from the repo audit:
- nginx body limit raised to 520m (500 MB videos were refused with a 413).
- The image makes `/home/app/.cache/{huggingface,everydoc/handoff}` and `/data/models` owned by `app`, and compose
  mounts its volumes there. Before, they were mounted under `/root`, unused, so models downloaded again on every
  container recreate and the worker never saw the handoff copy.
- `.dockerignore` leaves out tests, e2e and graphify-out.
- One npm lockfile: the root workspace was removed; `frontend/web` owns `package-lock.json`.
- Viewer styles moved out of `index.css` (2,994 → 947 lines) into `src/viewers/<format>/*.css`, loaded with each
  viewer (rule 6). Shared marks, image evidence boxes and app styles stay in `index.css`.
- This file was shortened; the old logs went to `docs/HISTORY.md`.

Next:
- `docker-compose.prod.yml` and a production env template; startup checks that refuse dev passwords.
- Daily `pg_dump` to R2 with retention, and a restore script that has been tried once.
- Runbooks in `docs/runbooks/`: first deploy, update, roll back, restore, rotate keys, incident checklist.

## Open items (not blocking)
- The owner's accounts and keys: Resend (plus domain verification), an R2 bucket, `SUPABASE_SECRET_KEY` on the
  server, Razorpay later.
- Sentry browser source maps (they need `@sentry/vite-plugin` and a build-time token): unreadable production browser
  stack traces until then.
- Not checked in a real browser: the profile danger zone, the restore screen, "Deletes in N days", and the split
  viewer CSS. There is no Playwright browser or Chrome on this machine.
- mypy: 2 errors already in `backend/tests/test_dictation.py`.
- The LangSmith workspace switch "Disable Extended Trace Retention" should be turned on for production.
