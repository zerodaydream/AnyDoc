# Architecture

Status: **M1 implemented** (PDF slice); **M3 implemented** (TXT/Markdown, ADR-0004); **M4 implemented** (DOCX, ADR-0005); M5–M8 (CSV, XLSX, JSON, XML; ADR-0006–0010); **M9 implemented** (PPTX, ADR-0012). Deviations from the M0 plan are listed in `PROGRESS.md` → "Decisions made during M1". Technology choices and their evidence: `docs/TECHNOLOGY_EVALUATION.md`. Architectural decisions: `docs/adr/`.

## 1. System overview

```
 Browser (React SPA)
  ├─ Chat panel ── SSE stream ─────────────┐
  └─ Viewer panel ── HTTP range GET ───┐   │
                                       ▼   ▼
                         FastAPI (api)  ── AuthProvider → Principal(owner_id, workspace_id)
                          │   │   │
               Storage ◄──┘   │   └──► Answer engine ─► Retriever ─► Postgres (FTS + pgvector)
          (local disk / S3)   │                     └─► LLMProvider (Gemini) ─► Grounder (validate)
                              ▼
                    JobQueue (procrastinate, in Postgres)
                              │
                         Worker(s) ─► FormatRegistry ─► extractor ─► Document IR ─► Indexer
                              │
                     Observability wrapper (@traced → LangSmith, redacted) + structured logs
```

Processes: `web` (Vite dev / static build), `api` (FastAPI, uvicorn), `worker` (procrastinate worker), `postgres` (pgvector image). No Redis: the queue lives in Postgres (ADR-0003).

## 2. Repository layout

```
frontend/web/src/
  app/            routes, providers, theme
  components/ui/  shadcn primitives restyled with DESIGN.md tokens
  features/       chat, citations, uploads, workspace
  viewers/core/   ViewerContract, ViewerRegistry, DocumentViewer
  viewers/pdf/    PDF adapter (pdf.js)
  stores/ hooks/ services/ lib/
backend/
  api/            routers, SSE, error mapping, dependencies
  core/           config (pydantic-settings), db session, principal, errors, ids
  security/       auth interface + local stub, upload validation, rate-limit hooks, audit log
  storage/        Storage protocol, GoogleDriveStorage (ADR-0011)
  workers/        JobQueue protocol, procrastinate impl, task definitions
  ingestion/      pipeline orchestration, state machine
  document_ir/    IR models, SourceLocation union, text normaliser + offset maps
  extraction/     FormatHandler protocol, registry, formats/pdf/ ...; shared: ooxml.py (safe OOXML packages),
                  tabular/ (table rules, row blocks, cell locator, table query engine), split.py
  ocr/            local OCR (RapidOCR): engine, layout, OcrPage -> IR blocks + vision tasks (ADR-0013)
  vision/         vision model step: fills VisionTask placeholders with labelled readings (ADR-0013)
  transcription/  local speech: ffmpeg media, Silero VAD, Parakeet recogniser, pyannote+CAM++ diarizer, paragraphs
                  -> IR blocks; models fetched by checksum (ADR-0014)
  indexing/       chunker, embeddings, FTS; store.py writes blocks + chunks (ingestion and corrections)
  corrections/    owner corrections to extracted text: kept apart, re-index in one transaction (ADR-0015)
  retrieval/      router, hybrid search, fusion, neighbour expansion
  llm/            LLMProvider protocol, prompts, schemas; providers/gemini/
  grounding/      citation validation, quote→location mapping, numeric checks
  observability/  @traced, trace_metadata, redaction, logging, metrics
  tests/
eval/{data,datasets,runners}   migrations/   infrastructure/{docker,compose}   scripts/   docs/
```

## 3. Core interfaces (backend)

All are `typing.Protocol`s with a local implementation now and a production one designed in.

| Interface | Local (v1) | Production | Key methods |
|---|---|---|---|
| `Storage` | `GoogleDriveStorage` (content-addressed in a Drive app folder, OAuth `drive.file`) | per-user Drive tokens, or `S3Storage` for app-owned files | `put_stream`, `put_bytes`, `local_path` (temp copy), `open_range`, `exists`, `delete` |
| `JobQueue` | procrastinate on Postgres | same, separate DB or host | `enqueue(name, payload, idempotency_key)`, `cancel(job_id, abort)`, `progress(job_id)` |
| `AuthProvider` | `LocalSingleUserAuth` (fixed owner/workspace from config) | OIDC/JWT | `authenticate(request) -> Principal` |
| `LLMProvider` | `GeminiProvider`, `FakeProvider` for tests/offline | same | `generate`, `stream`, `generate_structured`, `embed`, `count_tokens` |
| `FormatHandler` | one per format (PDF, TXT, Markdown, DOCX) | — | `sniff(head)`, `extract(path, limits) -> ExtractResult`, `extent(...)`; plus `name`, `label`, `extensions`, `media_type`. Each location kind also registers a locator (quote span → location) and a label (`"lines 12–14"`) |
| `Tracer` | LangSmith wrapper, no-op fallback | + OpenTelemetry | `@traced(name, kind)`, `trace_metadata(**kv)` |
| `Embedder` | `LocalEmbedder` (harrier-oss-v1-270m, MPS/CPU) | same, or `GeminiEmbedder` (not built) | `embed_documents`, `embed_query`, `dim`, `model_id` |

Uploads stream to a private temp file (hashed and size-checked as they go), then go to Drive by resumable upload in 8 MiB chunks; the API never buffers a whole file. Viewer reads stream from Drive and pass HTTP `Range` through (pdf.js range requests), so large PDFs load progressively.

## 4. Data model (Postgres)

Every row carries `owner_id` and `workspace_id`; every repository method takes a `Principal` and filters on both. A test suite asserts cross-owner access returns 404.

```
users(id, ...)                       workspaces(id, owner_id, name)
documents(id, owner_id, workspace_id, title, current_version, status, created_at)
document_versions(id, document_id, version, storage_key, sha256, size_bytes,
                  detected_format, mime, page_count, metadata JSONB, created_at)   -- immutable
-- ingestion state lives on document_versions (status, progress, stage_detail, error_*, queue_job_id)
blocks(id, document_version_id, block_id TEXT, ordinal, parent_block_id, section_path TEXT[],
       type, content TEXT, source_location JSONB, format_metadata JSONB, confidence REAL)
chunks(id, document_version_id, block_ids TEXT[], text, context_prefix, tsv TSVECTOR,
       embedding VECTOR(640), embedding_model TEXT, token_count)   -- GIN(tsv), HNSW(embedding)
chat_sessions(id, document_id, title, created_at, updated_at)       -- one conversation about one document
messages(id, session_id, version_id, role, content, status, segments JSONB, usage JSONB)  -- context = this session only
-- validated citations are stored inside messages.segments[].citations (block_id, quote, page, location, match, flags)
corrections(version_id PK, revision, edits JSONB, speakers JSONB, updated_at)  -- owner fixes over a transcript
audit_log(id, owner_id, workspace_id, actor, action, target, at, details JSONB)
```

Job states (brief §6): `pending → uploading → uploaded → validating → queued → processing → indexing → ready`, plus `failed`, `cancelled`. Transitions are enforced in one function; illegal transitions raise.

## 5. Document IR

```python
class Block(BaseModel):
    block_id: str              # stable: f"{format}:{page or part}:{ordinal}:{hash8(content)}"
    document_id: UUID
    document_version: int
    type: Literal["heading","paragraph","list_item","table","table_cell","caption",
                  "footnote","code","transcript_segment","ocr_region", ...]
    content: str
    source_location: SourceLocation          # discriminated on `kind`
    format_metadata: dict[str, Any]          # JSONB, per-format
    confidence: float | None                 # OCR/ASR; None = native text
    ordinal: int
    parent_block_id: str | None
    section_path: list[str]
```

`SourceLocation` is a discriminated union. Each variant allows **multiple regions**.

- `PdfLocation{kind:"pdf", regions:[{page, rects:[[x0,y0,x1,y1]...]}], char_start, char_end}`
- `TextLocation{kind:"text", regions:[{char_start, char_end, line_start, line_end}]}` — code-point offsets into the decoded, newline-normalised text; shared by TXT and Markdown (ADR-0004)
- `DocxLocation{kind:"docx", regions:[{para, char_start, char_end}], paragraph_start/end | table, row_start/end}` — `para` is the paragraph's index in the order the viewer (docx-preview) renders them; offsets are code points into its text (ADR-0005)
- `CsvLocation{kind:"csv", regions:[{row_start, row_end, col_start, col_end}], rows, columns, truncated}` — rows are file records from 1 (header = row 1), columns from 0; a computed result covers the cells it read (ADR-0006)
- `XlsxLocation{kind:"xlsx", sheet, sheet_name, regions:[CellRegion], rows, columns, truncated}` — one worksheet's cells, rows and columns as the spreadsheet numbers them; labelled `Summary!A6:B6` (ADR-0007)
- `JsonLocation{kind:"json", regions:[{path, char_start, char_end, line_start, line_end, keys}], nodes, truncated}` — JSON / JSON Lines values by JSONPath and exact code-point span; a computed run is a slice path with the member names read in `keys` (ADR-0008)
- `XmlLocation{kind:"xml", regions:[{path, char_start, char_end, line_start, line_end, keys}], nodes, truncated}` — XPath + exact span (ADR-0010)
- `PptxLocation{kind:"pptx", regions:[{slide, part: slide|notes|comment|chart, shape, shape_name, box, rects, char_start, char_end, cells, comment}]}` — slide points, origin top-left; `rects` are the cited words on the LibreOffice render, empty = the shape's `box`; notes/comments by offsets, tables/charts by cells (ADR-0012)
- `ImageLocation{kind:"image", regions:[{page, rects}], char_start, char_end}` — rects normalised 0..1 of the upright page rendition, origin top-left; scanned PDF pages use `PdfLocation` (ADR-0013)
- `AudioLocation{kind:"audio", regions:[{start_ms, end_ms, word_start, word_end}], speaker, char_start, char_end}` — milliseconds from the start of the recording; words index the transcript rendition (end exclusive); `speaker` is "Speaker N" when several voices were found (ADR-0014).
- `VideoLocation{kind:"video", regions:[AudioRegion], frames:[{index, start_ms, end_ms, rects}], speaker, char_start, char_end}` — speech fills `regions` (as audio, same transcript rendition); on-screen text fills `frames`: the scene (1-based, as `frames.json`), when it was on screen, and rects normalised 0..1 of the upright picture (ADR-0016)

**PDF coordinate convention (tested in M1):** raw **PDF user space** (points, origin bottom-left, y up, unrotated), exactly as PDFium reports char boxes. The viewer converts both corners with pdf.js `viewport.convertToViewportPoint`, which applies CropBox offset, rotation and scale. Tests cover rotations 0/90/180/270 × with/without CropBox offset.

Each PDF block also stores a per-word box table (`format_metadata.words`: `[start, end, x0, y0, x1, y1]`) so any verified substring maps to exact rects — this is what lets the backend, not the model, produce the highlight.

## 6. Ingestion pipeline

Renditions (ADR-0007): extraction may also return files for the viewer (`ExtractResult.renditions`, e.g. a workbook's sheets as gzipped JSON, or a deck's LibreOffice render `slides.pdf`, served raw with `Range` like the original; ADR-0012). They are stored content-addressed next to the original, listed in the version's metadata, served by `GET /api/documents/{id}/renditions/{name}` and deleted with the document. Viewers for such formats never parse the original. Renditions too large to pass back as bytes (a video's playback MP4) are written into `ExtractLimits.out_dir`, a directory the pipeline owns, named in `ExtractResult.rendition_files`, and streamed to storage with `Storage.put_file` (ADR-0016).

```
POST /api/documents (stream) → Storage.put_stream (sha256) → document_versions row
  → validate: size ≤ MAX_UPLOAD_MB, magic bytes, extension agreement, parse test in subprocess
    (timeout + RLIMIT_AS), page limit ≤ MAX_PAGES
  → enqueue ingest(document_version_id)  [idempotency_key = sha256 + version]
worker: extract (FormatRegistry) → IR blocks → chunk → FTS + embeddings → validate → ready
```

- Parsing of untrusted files runs in a **child process** with CPU time and memory limits, so a hostile PDF cannot take down the worker. Formats that run OCR or speech recognition get a larger budget (`registry.budget`). A transient failure inside the child (e.g. a speech model download) is passed out as `TransientError`, so the job is retried and the file is not blamed.
- Progress is written to `document_versions.progress`; the client polls `GET /api/documents/{id}` every second until a terminal state.
- Cancellation uses procrastinate `cancel_job_by_id(abort=True)`; tasks check `should_abort()` between pages.
- Retries: exponential backoff for transient errors (LLM/embedding rate limits); no retry for deterministic failures (malformed file).
- Temp files live under a per-job dir removed in `finally`.

Corrections (ADR-0015): for a format with `handler.correctable` (audio, video), `POST /api/documents/{id}/corrections`
stores word edits over the extraction's own word indices and speaker names, rebuilds the blocks through
`handler.correct` (given the current blocks, so a video keeps its scene blocks), and swaps blocks + chunks in one transaction, reusing the embedding of every chunk whose text did
not change. The original and the renditions are never rewritten; the viewer lays the corrections over the rendition.

## 7. Retrieval and answering (M1 baseline; M2 measures everything)

0. **Intent routing (ADR-0009).** Each message is classified on the provider's fast model (`answering/intent.py`) while retrieval of the raw message already runs: `small_talk` gets the router's short uncited reply and the search is cancelled; `follow_up` is searched as its standalone restatement; anything else, or any routing failure or timeout (`INTENT_TIMEOUT_S`), is a document question.
1. **Router.** If the whole document's IR ≤ `FULL_CONTEXT_TOKEN_BUDGET` (default 30k tokens, config), send all blocks labelled by `block_id`. Otherwise retrieve, taking the best-ranked passages until that same budget is full.
2. **Hybrid retrieval.** Postgres FTS (stemmed terms OR-ed, `ts_rank_cd`) + pgvector cosine, exact within the document version (no global vector index: pgvector filters an approximate scan after it, migration 0017), over local embeddings (document text is not sent anywhere for indexing; only blocks used for an answer go to the model) → reciprocal rank fusion (k=60) → chunks best first until the budget is full → expand to their blocks + neighbours → trim to the budget.
3. **Exact-match boost** for numbers, dates and quoted strings in the question (FTS phrase query).
4. **Table queries (CSV ADR-0006, XLSX ADR-0007, JSON ADR-0008).** Formats with a `QueryTool` get one planning call (on the provider's fast model) when `wanted(meta)` (schema + question → declarative `TablePlan`; for workbooks each query names its sheet, for JSON its array path), run over the whole original file in the parsing sandbox; results become extra evidence blocks ("Computed from the whole table by EveryDoc") that cite the cells read. Failure degrades to row blocks only.
5. Reranker, contextual enrichment, query decomposition, hierarchical summaries: **not in M1**. Each is added in M2 only if it wins on the eval set.

**Live dictation (composer mic, D31).** The browser sends 16 kHz int16 PCM over `WS /api/dictation` (token in the
first message, never the cookie). `transcription/live.py`: Silero VAD seals phrases at 0.5 s pauses; Parakeet (one per
API process, ~0.9 GB) re-decodes the phrase being spoken every 0.3 s, and the whole clip again on stop (≤ 30 s).
Limits per process: `DICTATION_CONCURRENCY` decodes, `DICTATION_MAX_SESSIONS` open dictations, one per person,
`DICTATION_MAX_S` audio. Transcripts are never logged or stored; the text goes into the composer for the user to send.

## 8. Citation and grounding protocol

Model output schema (Gemini structured output, validated by Pydantic):

```json
{ "status": "answered" | "insufficient_evidence" | "conflicting_evidence",
  "segments": [ { "text": "...", "evidence": [ { "block_id": "pdf:3:12:ab12cd34", "quote": "verbatim span" } ] } ] }
```

Backend validation, per evidence item:
1. The block exists among this request's evidence blocks (this version, this principal). The model sees short per-request aliases (`b0..bn`) that the server maps back to real `block_id`s.
2. Quote found in block content: exact → normalised (NFKC, ligature fold, de-hyphenate line breaks, collapse whitespace, casefold) with an index map back to raw offsets → fuzzy fallback (`rapidfuzz` partial alignment, score ≥ `QUOTE_FUZZY_MIN`, default 90, quote ≥ 12 chars).
3. Numbers and units in the segment text must appear in at least one cited block.
4. Raw offsets → rects via the block's char-box table. Locations come only from the IR.

Outcome: invalid evidence dropped; a segment left with no valid evidence triggers one re-ask; still invalid → segment removed and the answer downgraded or abstained. The frontend receives only validated citation objects.

**Streaming.** Gemini streams the structured JSON. An incremental JSON parser emits `text_delta` events for segment text as it arrives. When a segment closes, its evidence is validated and a `citation` event is emitted (or a `segment_retracted` event if it failed). Final `done` event carries status and usage. Chips appear only once verified.

Prompt-injection defence: document text is wrapped in delimited, labelled `<document_block id=…>` elements; the system prompt states block content is data; no tools are exposed to the model in the answer path.

## 9. Frontend

- Two panels via `react-resizable-panels`: chat left, viewer right; sizes persisted (`useDefaultLayout`); collapse either; keyboard-resizable separator; stacked tabs on mobile.
- `ViewerHandle` (TS, `viewers/core/contract.ts`): `navigateTo(location)`, `highlight(highlights[])`, `clearHighlights()`, `search(query)`, `zoom`, `goToPage`, optional `setMode`; adapters report `ViewerState` (`loading|ready|error`) via `onState`.
- `adapters` (`viewers/core/registry.ts`) maps the backend's **validated** `detected_format` to an adapter. Chat and citation code depend only on the contract.
- PDF adapter: `pdfjs-dist` directly (not a wrapper) for control over virtualised pages, text layer and a custom highlight overlay; range loading; thumbnails; find; fit-width/fit-page/zoom.
- State: Zustand for UI (panel layout, active citation, theme); TanStack Query for server state; SSE via `postSse` (`lib/sse.ts`) folded by `answerReducer`.
- Design system: `docs/DESIGN.md` (dark Claude-style default + light theme).

## 10. Observability

`backend/observability/` exposes `@traced(name, run_type)` and `trace_metadata(**kv)`. Internally it uses LangSmith `@traceable` with a `Client(hide_inputs=..., hide_outputs=...)` built from config. Default: inputs/outputs replaced with `{}`-style redacted payloads; metadata (IDs, scores, timings, tokens, model, validation outcomes) kept. `TRACE_CONTENT=true` opts in to full content for dev test documents. Tracing errors are swallowed and logged; an unreachable LangSmith never fails a request. The Gemini client is **not** wrapped with `langsmith.wrappers.wrap_gemini` (beta, and it would capture prompts); generation spans are emitted by our wrapper with token counts only.

Structured JSON logs with `request_id`, no document content. Metrics (counters/histograms, Prometheus format at `/metrics`): uploads, job duration, queue depth, LLM latency/tokens, citation pass rate.

## 11. Security baseline (v1)

Owner scoping everywhere · magic-byte + extension + parse-test validation · size/page limits · sandboxed parsing subprocess with limits · no HTML rendering of extracted content (text only; sanitise when HTML viewers arrive) · prompt-injection delimiting · table queries are declarative plans (no code/SQL), run in the parsing sandbox, and never echo model-written values into evidence (ADR-0006) · secrets from env only · strict CORS allowlist · rate-limit hook middleware (no-op locally) · `audit_log` for upload, delete, chat, export.

Deferred to M-Prod: real auth, tenant-isolation tests at scale, malware scanning, signed S3 URLs, retention, backups, edge rate limiting, secret manager.

## 12. Compute

Startup probes hardware (CPU count, RAM, CUDA/MPS availability) and logs it. Generation runs on Gemini; embeddings run locally (`EMBED_DEVICE=auto` → cuda, then mps, then cpu). Embedding batch size and worker concurrency are bounded by config so the 8 GB machine is not exhausted.

**Run modes (owner decision).** Default dev: Postgres in Docker; `api` and `worker` run natively on macOS (`uv run`), which also gives the embedder Apple MPS. A full Compose stack (web, api, worker, postgres) is kept working and tested; in it the embedder runs on CPU. Local models (reranker, OCR, ASR) arrive in later milestones with config for device, threads and max concurrency. On macOS, containers cannot use the Apple GPU; ML workers needing MPS run natively (documented in README).

## 13. Path to production

Cloudflare Pages (SPA) · container host for `api` + `worker` · managed Postgres with pgvector · R2 via `S3Storage` · OIDC via `AuthProvider` · Sentry/OTel via the observability wrapper. No code outside the interface implementations changes.
