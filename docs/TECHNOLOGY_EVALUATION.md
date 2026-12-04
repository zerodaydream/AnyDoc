# Technology evaluation

Research date: 2026-11-25. Machine: Apple M2, 8 GB RAM, macOS 26.5.1, Docker 28.2.2.
Versions below were read from PyPI/npm registry APIs on that date. Anything marked **unverified** was not confirmed from an official source.

---

## D1. PDF text extraction with bounding boxes

**Problem.** Extract text with per-character / per-word boxes and stable reading order, fast, low memory, with a licence safe for a hosted service.

**Alternatives.**

| Library | Version | Licence | Notes |
|---|---|---|---|
| PyMuPDF | 2.1 | AGPL-3.0 or commercial (Artifex) | Fast, rich API. AGPL network clause → source disclosure for a hosted service unless a commercial licence is bought. |
| pypdfium2 | 5.15.2 (2026-11-09) | BSD-3-Clause / Apache-2.0 (PDFium) | Char-level text + boxes, rendering. Word/line grouping is ours to write. |
| pdfplumber (pdfminer.six) | 0.11.11 (2026-11-21) | MIT | Word API, tables. Slow; spacing heuristics need tuning. |
| Docling | 2.152.0 (2026-11-23) | MIT (models have own licences) | Layout + table models; heavy (ML runtime). Footprint not stated on PyPI — **unverified** on 8 GB. |

**Test** (`scripts/research/bench_pdf_extract.py`, public PDFs: arXiv 1706.03762 15 pp, arXiv 1810.04805 6 pp, IRS W-9 form):

| Doc | PyMuPDF | pypdfium2 | pdfplumber (defaults) |
|---|---|---|---|
| attention.pdf | 6095 words, 2791 ms*, 191 MB | 6117 words, 881 ms, 60 MB | **2688 words** (words merged: `othertasksbyapplying…`), 2584 ms, 66 MB |
| bert.pdf | 10152, 306 ms, 61 MB | 9863, 357 ms, 44 MB | 7446, 1506 ms, 54 MB |
| irs_w9.pdf | 6280, 172 ms, 59 MB | 6272, 216 ms, 39 MB | 6303, 652 ms, 56 MB |

\* first-run, includes import/cold cache. Single run each; indicative, not a benchmark.

**Findings.** pypdfium2 matches PyMuPDF word counts within ~3 %, at similar speed and the lowest memory. pdfplumber's default `x_tolerance` merged words on a tightly-set paper — fixable, but it is 3–7× slower.

**Licence context (owner, 2026-11-25):** private use now, may host and sell later. AGPL stays excluded so selling later needs no rewrite.

**Selection: pypdfium2** for char-level text, boxes and page rendering. We own word/line/block grouping, which we need anyway to keep an exact char-offset → box map for citations.
**Limitations.** Reading order for multi-column layouts and tables needs our own heuristics (column detection by x-gaps). Scanned pages have no text layer.
**Replacement / upgrade path.** Docling as an optional layout pass if M2 eval shows reading-order or table failures; PyMuPDF only with a commercial licence.
**OCR fallback.** Pages with no text layer are detected in M1 and marked `needs_ocr` (answerable = false, shown in UI). OCR engine is chosen in M10 (candidates: RapidOCR/ONNX, Tesseract — Tesseract is not installed on this machine and its Homebrew lib is currently broken).

Sources: <https://pypi.org/project/pypdfium2/> · <https://pymupdf.readthedocs.io/en/latest/about.html> · <https://pypi.org/project/docling/> · <https://pypi.org/project/pdfplumber/>

---

## D2. PDF viewer

**Alternatives.** `pdfjs-dist` 6.5.438 (Apache-2.0) directly · `react-pdf` 11.1.0 (MIT, wraps pdf.js) · PDFium-WASM / commercial SDKs (Nutrient, Apryse).
**Selection: `pdfjs-dist` directly** (uses `pdf_viewer.mjs` `PDFViewer` for virtualised pages, text layer and find). Note: pdf.js 6 removed `convertToViewportRectangle`; we convert two corners with `convertToViewportPoint` (verified in M1). We need virtualised pages, a custom highlight overlay, range loading and coordinate conversion; a wrapper hides those. pdf.js `PageViewport.convertToViewportRectangle` handles scale and rotation from PDF user space.
**Risk.** Extractor (PDFium) and viewer (pdf.js) are different engines. Both use PDF user space, so boxes should agree; M1 adds a test that renders highlight rects and checks they overlap pdf.js text-layer spans for the same text (target ≥ 95 % IoU match on sample PDFs).
**Replacement.** PDFium-WASM viewer if coordinate disagreement shows up.

---

## D3. Retrieval baseline components

| Component | Choice for M1 | Why | M2 will compare |
|---|---|---|---|
| Lexical | Postgres FTS (`tsvector`, GIN, `ts_rank_cd`) | Already in Postgres; no new service. Not true BM25. | `rank-bm25` 0.2.2 in-process; VectorChord-bm25 (check licence). ParadeDB `pg_search` is AGPL → excluded. |
| Dense | pgvector (`vector(640)`, HNSW cosine) | Brief requires no separate vector DB. pgvector HNSW caps `vector` at 2000 dims. | — |
| Embeddings | **Local** `microsoft/harrier-oss-v1-270m` (owner decision 2026-11-25: local, lightweight, best retrieval) | See D3a. Document text never leaves the machine for indexing. | `granite-embedding-small-english-r2` (light fallback), `gemini-embedding-2` (API option) |
| Fusion | Reciprocal rank fusion, k=60 | Parameter-light, standard. | weighted fusion |
| Reranker | none in M1 | Must earn its place. | Local ONNX cross-encoder via fastembed vs `gemini-3.5-flash-lite` listwise rerank |

### D3a. Local embedding model

Requirement (owner): local, lightweight, best retrieval available now. Permissive licence (owner may sell later). Must run on an 8 GB M2.

Candidates, scores **self-reported on model cards** (read 2026-11-25), not measured by us:

| Model | Params | Dim | Max tokens | Licence | Published score |
|---|---|---|---|---|---|
| **microsoft/harrier-oss-v1-270m** | 268M | 640 | 32,768 | MIT | MTEB v2 (multilingual) 66.5 |
| microsoft/harrier-oss-v1-0.6b | 596M | 1024 | 32,768 | MIT | MTEB v2 (multilingual) 69.0 |
| google/embeddinggemma-2 | 740M total (270M text) | 768 | 8,192 | Apache-2.0 | MTEB multilingual v2 61.36, eng v2 68.46 |
| Qwen/Qwen3-Embedding-0.6B | 596M | 1024 | 32K | Apache-2.0 | Qwen card's own tables (not used to rank here) |
| ibm-granite/granite-embedding-small-english-r2 | 47M | 384 | 8K | Apache-2.0 | MTEB v2 41-task 61.1; BEIR(15) 50.9; MTEB-v2 retrieval 53.9 |
| ibm-granite/granite-embedding-english-r2 | 149M | 768 | 8K | Apache-2.0 | MTEB v2 41-task 62.8; BEIR(15) 53.1 |
| BAAI/bge-small-en-v1.5 | 33M | 384 | 512 | MIT | MTEB-v2 retrieval 53.9 (per granite card) |

Excluded: `jina-embeddings-v5-*` (CC-BY-NC, non-commercial); `google/embeddinggemma-300m` (gated, Gemma terms; superseded by embeddinggemma-2); `MongoDB/voyage-4-nano` (needs `trust_remote_code`).

**Selection: `harrier-oss-v1-270m`.** Highest published aggregate score in the sub-300M class, 32K context (whole sections fit), MIT, loads with plain `sentence-transformers` (no remote code). Queries use its retrieval instruction (`prompt_name="web_search_query"` or a custom `Instruct: … \nQuery: `); documents get no prefix.
**Measured in M1** (`scripts/research/bench_embedder.py`, Attention paper, 48 chunks of ≤350 tokens, M2 8 GB):

| Device / dtype | Throughput | Peak RSS | Top hit for "How many attention heads…" |
|---|---|---|---|
| MPS fp16 | 5.9 chunks/s | 829 MB | **wrong** (copyright notice) |
| MPS fp32 | 3.7 chunks/s | — | correct (3.2.2 Multi-Head Attention) |
| **MPS bf16 (selected)** | **9.0 chunks/s** | **879 MB** | correct |
| CPU fp32 (4 threads) | 0.6 chunks/s | 819 MB | correct |

fp16 is unsafe for this model; GPU paths use bf16. CPU is ~15× slower: Docker (CPU) mode is usable for small documents only — M2 should test `granite-embedding-small-english-r2` as the CPU option. Model download: 536 MB.
**Caveats.** MTEB v2 score is an aggregate across tasks and languages, not English retrieval alone; self-reported. Not yet measured on this machine (owner skipped the 2 GB local bench at M0).
**Gate (M1/M2).** M1 measures throughput and peak RAM on the sample PDFs. M2 compares harrier-270m vs granite-small-r2 vs harrier-0.6b on the owner's eval set (recall@k, MRR). Keep the smallest that meets targets.
**Interface.** `Embedder` protocol in `backend/indexing/embeddings.py` (local `LocalEmbedder`; `HashEmbedder` for tests/offline; optional `GeminiEmbedder` not built). Model ID, dim, device, batch size from env. Changing model = re-index job keyed by `embedding_model` column on `chunks`.

Sources: <https://huggingface.co/microsoft/harrier-oss-v1-270m> · <https://huggingface.co/ibm-granite/granite-embedding-small-english-r2> · <https://huggingface.co/google/embeddinggemma-2> · <https://huggingface.co/Qwen/Qwen3-Embedding-0.6B>

---

## D4. Job queue

| Option | Version | Licence | Infra | Notes |
|---|---|---|---|---|
| **procrastinate** | 3.12.0 (2026-11-19) | MIT | Postgres only | Verified in source: `cancel_job_by_id(abort=True)` + `JobContext.should_abort()`; `RetryStrategy` with `wait`, `linear_wait`, `exponential_wait`, `max_attempts`; `queueing_lock` and `lock` for idempotency/serialisation; async workers; periodic tasks; SQLAlchemy and Alembic contrib. Project asks for more maintainers. |
| arq | 0.28.0 (2026-04-16) | MIT | Redis | README: "In maintenance only mode". Excluded. |
| Celery / Dramatiq / RQ | — | BSD/LGPL/BSD | Redis or RabbitMQ | Add a broker the local version does not need. |

**Selection: procrastinate.** Meets retries, cancellation (including abort of running jobs), progress (we store it in our own `ingestion_jobs` table) and idempotency with zero extra infrastructure.
**Risk.** Maintainer bandwidth. Mitigation: everything goes through our `JobQueue` protocol; Dramatiq + Redis is the swap target.

---

## D5. Gemini models and pricing

Read from the official models, pricing and deprecations pages (ai.google.dev now redirects to aistudio.google.com/docs). SDK: `google-genai` 3.6.1 (Apache-2.0), imported as `from google import genai`.

| Role | Model ID (env var) | Status | Price per 1M tokens (paid, standard) |
|---|---|---|---|
| Answering | `gemini-3.8-flash` (`LLM_ANSWER_MODEL`) | Stable, no shutdown date | $0.75 in / $3.75 out until 2026-12-31; $1.50 / $7.50 from 2027-01-01 |
| Cheap high-volume | `gemini-3.5-flash-lite` (`LLM_FAST_MODEL`) | Stable, no shutdown date | $0.30 in / $2.50 out |
| Embeddings | local, see D3a (`gemini-embedding-2` kept as an optional `GeminiEmbedder`, not built) | — | — |

Owner asked for "3.8-flash-lite": **no such text model exists** (only `gemini-3.8-flash-lite-tts`, a speech model). Newest stable Flash-Lite is `gemini-3.5-flash-lite`. Swap via env when Google ships one.

**Billing (owner has Google AI Pro).** Google's docs state AI Pro subscription plans are separate from Gemini API usage tiers; the API needs a key on a Cloud Billing paid tier (prepay minimum $10). A key without billing runs on the free tier, where content may be used to improve Google's products. Source: <https://ai.google.dev/gemini-api/docs/google-ai-plans>, <https://ai.google.dev/gemini-api/docs/billing>.

**Cost policy (owner, 2026-11-25):** no cost cap for now. Token and cost accounting per request stays on.

Rejected: `gemini-2.5-*` (2.5-pro and 2.5-flash shut down 2026-12-01); `gemini-3.1-flash-lite` (shutdown 2027-05-07); `gemini-3.1-pro-preview` (preview); Gemini 4 family (no stable/preview badge on the models page — status **unverified**, and two of them are not on the free tier).

**Not stated on the pages and therefore unverified:** per-model input token limits for 3.x models; structured-output / JSON-schema support per model. **Mitigation:** the startup smoke check calls `models.get` for each configured ID, runs a tiny schema-constrained request against the answer and fast models, and fails loudly if either step fails. The context budget comes from `models.get` (`input_token_limit`), not from these docs.

**Cost estimate.** Full-document routing at 120k tokens ≈ $0.09 per question at the current answer-model input price. This is why the router budget is config and measured in M2. (Lowered to 30k on 2026-12-04, see D30.)

Free tier note: free-tier content may be used to improve Google's products — do not use the free tier with private documents.

Sources: <https://ai.google.dev/gemini-api/docs/models> · <https://ai.google.dev/gemini-api/docs/pricing> · <https://ai.google.dev/gemini-api/docs/deprecations>

---

## D6. LangSmith integration

`langsmith` 0.16.2 (MIT). Verified from the installed package source:
- `Client(hide_inputs=..., hide_outputs=..., hide_metadata=..., anonymizer=...)`; `hide_*` accept `bool` or a callable. Env fallbacks `LANGSMITH_HIDE_INPUTS`, `LANGSMITH_HIDE_OUTPUTS`, `LANGSMITH_HIDE_METADATA`.
- `langsmith.anonymizer.create_anonymizer` and `create_secret_anonymizer` exist.
- `@traceable(client=...)` works on non-LangChain code; per-function `process_inputs` / `process_outputs` override client-level processors.
- `langsmith.wrappers.wrap_gemini` exists and is marked **BETA**.

**Selection.** Our `@traced` wrapper over `@traceable`, plus `create_secret_anonymizer` always on. *Updated
2026-11-29:* instead of hiding all inputs/outputs, each step declares its inputs and outputs (`process_inputs`, and
`process_outputs` or `reduce_fn` for generators); document and user text is wrapped in `Content` and dropped unless
`TRACE_CONTENT=true`, and a step that declares nothing sends nothing. Top-level traces are named `run_<n>` from the
Postgres sequence `trace_runs` (migration 0006), with the operation in metadata and tags; verified against a mocked
client (`backend/tests/test_tracing.py`), not yet in the LangSmith UI. Do not use `wrap_gemini` (beta; would capture prompts). Metadata we attach is IDs, scores, timings, token counts — never content.

Sources: <https://docs.langchain.com/langsmith/mask-inputs-outputs> · <https://docs.langchain.com/langsmith/redact-secrets>

---

## Supporting stack (versions at research date)

Backend: FastAPI 0.165.0 · Pydantic 2.14.4 · SQLAlchemy 2.1.9 · Alembic 1.20.1 · psycopg 3.3.9 (LGPL-3.0, dynamic use is fine) · onnxruntime 1.32.0 (later).
Frontend: React 19.3.1 · Vite 8.3.8 · Tailwind 4.3.5 · react-resizable-panels 4.24.2 · Zustand 5.1.0 · TanStack Query 5.108.4 · TanStack Virtual 3.14.28 · lucide-react 1.79.0 (ISC) · pdfjs-dist 6.5.438.
Postgres: `pgvector/pgvector:pg17` image (tag to be pinned in M1 after pulling).

## Environment findings that affect later milestones

- **8 GB RAM.** Docker Desktop should get ~4 GB. Local ML (reranker, OCR, ASR) must be small and quantised; Parakeet 0.6B int8 (~622 MB encoder) is feasible, Whisper large-v3 is likely not alongside the rest — measured at M11.
- **ffmpeg is broken** on this machine (`Library not loaded: /opt/homebrew/opt/tesseract/lib/libtesseract.5.dylib`). Fix before M11: `brew reinstall tesseract ffmpeg`.
- **LibreOffice not installed.** Needed only if DOCX/PPTX go the convert-to-PDF route. M4 chose native HTML (D11), so not needed for DOCX; PPTX (M9) decides separately.
- **Docker daemon was not running** at research time.

---

## D7. Reasoning (thinking) controls — added post-M1

Verified from the installed `google-genai` 3.6.1 source: `types.ThinkingConfig(include_thoughts, thinking_budget, thinking_level)`;
`types.ThinkingLevel` = `MINIMAL, LOW, MEDIUM, HIGH, XHIGH`; response parts carry `thought: bool`, and
`GenerateContentResponse.text` excludes thought parts (so we iterate parts). `types.Model.thinking` (bool) and
`input_token_limit` come from `models.get` without generating.

Live (2026-11-25): `gemini-3.5-flash-lite` → `thinking: true`, MEDIUM returns thought summaries alongside structured
JSON. **Not verified:** which levels each model accepts (owner declined a probe sweep). Design: levels come from
`LLM_THINKING_LEVELS`; a 400 from the API is reported to the user as `unsupported_option` naming the model.
Thought summaries are model output about the document — stored and shown as reasoning, never used as evidence and
never logged.

---

## D8. TXT / Markdown (M3) — added 2026-11-26

**Problem.** Turn plain text and Markdown into IR blocks whose locations are exact, and show them so a citation
lands on the right characters.

**Block structure for Markdown.** Options: a hand-written line scanner; `markdown-it-py`; `mistune`.
- `markdown-it-py` 4.3.0 (MIT, dependency `mdurl` MIT; licence read from installed package metadata). It is a
  CommonMark parser, and every block token carries `token.map = [first_line, end_line)`, the source line range it
  came from. Probed on 2026-11-26 (headings ATX + setext, tight lists with continuation lines, block quotes,
  fenced + indented code, GFM tables via `.enable("table")`, HTML blocks): every map was correct. Two quirks,
  both handled: YAML front matter parses as a rule + setext heading (we blank those lines before parsing, which
  keeps line numbers), and list-item maps include a trailing blank line (we trim whitespace from each span).
- It was already in `uv.lock` (via `rich` ← `transformers`, only under the `ml` extra), so declaring it as a
  direct dependency added no download. Selected.
- Not chosen: a hand-written scanner (re-implements CommonMark edge cases); `mistune` (needs a new download and
  does not give source line maps for blocks).

**Two views (owner request 2026-11-26: "Preview | Markdown" toggle, Preview by default).**
- *Markdown* (source): line numbers, cosmetic styling; a citation is a plain character range, exact to the character.
- *Preview* (rendered): `markdown-it` 15.0.3 (MIT; deps linkify-it, mdurl, uc.micro, punycode.js MIT, entities
  BSD-2-Clause, argparse Python-2.0 used only by its CLI; ~100 KB, licences read from installed package.json).
  It is the JS original of markdown-it-py, so `token.map` line ranges match the backend's. Each rendered block
  carries `data-ls`/`data-le`; a citation washes the innermost blocks overlapping its lines and paints the exact
  quote with the CSS Custom Highlight API (words matched in order, so Markdown markers in the quote don't matter;
  block wash only when the words aren't contiguous, e.g. a quote spanning a link URL). Untrusted input: raw HTML
  escaped (`html: false`), images never fetched (alt text shown), only http(s)/mailto links kept (new tab,
  `noopener noreferrer nofollow`). Not chosen: `marked` (no block source maps), `react-markdown`/remark (larger,
  position data per node but a different parser from the backend).

**Encoding.** No `charset-normalizer` (guessing would let the browser and backend disagree). Rule: BOM
(UTF-8/UTF-16) → strict UTF-8 → strict Windows-1252 → reject. Python's strict `cp1252` rejects the five bytes
WHATWG maps to C1 controls, so every accepted file decodes to the same string in `TextDecoder`. The same five
fixtures are tested on both sides (`test_text_extraction.py::test_decode`, `text.test.tsx`).

**Offsets.** Backend offsets are code points (Python `str`). The viewer converts code point → UTF-16 index once
per document (identity when there are no astral characters). Tested with emoji in both test suites.

**Large text.** Lines render in groups of 200; groups off screen are fixed-height placeholders until an
`IntersectionObserver` sees them (no virtualisation dependency). Limit `MAX_TEXT_CHARS` = 2,000,000.
Not measured yet on a 2M-character file.

## D9. Web lookup for questions the document can't answer — added 2026-11-26

**Superseded by D13 (2026-11-28):** Google Search grounding was removed; web search is now a separate tool.

**Problem (owner request).** Example: the Attention paper uses "BLEU" without expanding it, so the document-grounded
answer correctly abstains. The owner wants a factual web answer in that case, triggered automatically when the
document can't answer or when the model says a search is needed.

**Options.** (a) Gemini built-in Grounding with Google Search; (b) a separate search API (Tavily, Brave, SerpAPI)
plus our own fetch-and-summarise step; (c) a multi-step agent (plan → search → read → write).
- (a) Selected. No new dependency or key (google-genai 3.6.1 already has `types.Tool(google_search=…)` and
  `GroundingMetadata` with `grounding_chunks`, `grounding_supports`, `web_search_queries`, `search_entry_point`;
  checked in the installed package). Provider code stays in `backend/llm/providers/gemini/`. One request.
- (b) Not chosen: new vendor, key and dependency, and we would have to write the source attribution ourselves.
- (c) Not chosen: several model calls and seconds of extra latency to look up a definition.

**Design.**
- The document answer is unchanged and always comes first. The answer schema gets an optional `web_query`; a search
  runs when the status is `insufficient_evidence` or `web_query` is set. If the model gives no query, the
  question is used.
- A **separate** call with no response schema. Combining search with structured output is officially supported on
  Gemini 3, but developers report empty grounding metadata and text starting mid-sentence
  ([forum 1](https://discuss.ai.google.dev/t/grounding-metadata-grounding-chunks-grounding-supports-empty-when-using-structured-output-with-google-search-tool/113240),
  [forum 2](https://discuss.ai.google.dev/t/google-search-grounding-drops-the-beginning-of-the-response-text-gemini-3-5-3-6-flash-json-output-starts-mid-sentence/176967)).
- Factuality: the web prompt requires authoritative sources, no answers from memory, the meaning used in the
  document's field, and a fixed "couldn't find a reliable answer" reply. The backend keeps **only text that
  `grounding_supports` attributes to a web source**; unattributed text is dropped, and no attributed text means
  `not_found`. This mirrors how document segments are kept only when verified.
- Speed: the request's model at its cheapest enabled thinking level.
- Display: a separate "From the web · not from your document" section with source links. Google requires the
  search-suggestion chip (`search_entry_point.rendered_content`) to be shown
  ([docs](https://ai.google.dev/gemini-api/docs/grounding/search-suggestions)); it is third-party HTML, so it is
  rendered in a sandboxed iframe (no scripts).
- Privacy: the question, the search query and the document title go to Google; document text does not. The
  feature flag `WEB_SEARCH_ENABLED` lives in `backend/config.json`, and the code default is off.
- Failure: a 429/5xx or other error yields `unavailable` with a short note; the document answer is unaffected.

**Pricing.** Gemini 3 bills per search query the model runs
([docs](https://ai.google.dev/gemini-api/docs/google-search)). Rates found in forum posts conflict. **Not
verified**: check the pricing page.

**Verified / not verified (2026-11-26).** A live probe with the owner's key returned `429 RESOURCE_EXHAUSTED` for
search-grounded calls on gemini-3.5-flash-lite, gemini-3.6-flash and gemini-3.8-flash, while a plain call on
gemini-3.6-flash succeeded. The key's tier appears to have no search-grounding quota. **Grounded answers, the shape
of real grounding metadata and the chip's appearance are not yet verified live.** Parsing is tested against SDK
types; the flow is tested with the fake provider.

---

## D10. Groq as a private, free LLM provider — added 2026-11-27

**Problem.** The owner's Gemini key is free tier, where Google may use prompts and files to improve its products
and human reviewers may read them ([terms](https://ai.google.dev/gemini-api/terms)). Private documents need a
provider that does not train on or keep them, at no cost, without losing much speed.

**Options considered.** Gemini paid tier ($5 prepay minimum; the owner is checking this); Groq free tier; local
models on the 8 GB M2 (about 4B parameters at 4-bit: weak at grounding, slow over long prompts); OpenRouter free,
Mistral free and NVIDIA trial (training terms vary or allow use); Cloudflare Workers AI (10,000 Neurons/day).

**Selection: Groq**, next to Gemini (a tab per provider in the picker; each request goes to the picked model's
provider via `backend/llm/router.py`). SDK: `groq` 1.7.0 (Apache-2.0, released 2026-08-26, Python >= 3.10),
imported only in `backend/llm/providers/groq/`.
- Data: "By default, Groq does not retain customer data for inference requests"; abuse and debug logs at most 30
  days; "All customers may enable Zero Data Retention (ZDR)"; stored in US GCP
  ([your data](https://console.groq.com/docs/your-data)). The page says nothing about training. Third-party
  write-ups cite the services agreement as forbidding training. **Not verified** from the agreement itself.
- Models (verified live with the owner's key, 2026-11-27, via `GET /openai/v1/models`): the key can use
  `qwen/qwen3.8-27b`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b` (131,072 context). Llama 3.1/3.3 are listed as
  "Enterprise, contact sales" and return 404 for this key. Enabled: Qwen (thinking off by default, low/medium/high
  on request) and both gpt-oss models (low/medium*/high).
- Thinking ([reasoning](https://console.groq.com/docs/reasoning)): the level goes in `reasoning_effort`. Live, in JSON
  mode, all three return their reasoning in `message.reasoning` and count it in
  `completion_tokens_details.reasoning_tokens`; Qwen without `reasoning_effort` returned no reasoning (7 completion
  tokens). gpt-oss always reasons (66 reasoning tokens with no parameter), so "Off" hides its reasoning.
- Structured output: JSON object mode (valid JSON, no schema enforcement); the schema is in the system prompt and the
  engine validates strictly, as for Gemini. Live, streaming in JSON mode delivered the whole answer as one chunk
  (124-token answer, 1 chunk), so answers are one non-streamed call.
- Limits (live, from `x-ratelimit-*` headers and a 413 message): 8,000 tokens and 1,000 requests a minute per model,
  and "input tokens per minute (ITPM): Limit 7000". Output limits don't count against it. Hence
  `GROQ_CONTEXT_TOKEN_BUDGET=4000` document tokens per answer, and passage search now trims its results to the budget
  (best hits first). Live requests used 4,600–5,400 input tokens.
- SDK quirk (live): `models.retrieve("qwen/qwen3.8-27b")` URL-encodes the "/" and Groq answers 404, so model limits
  come from one `models.list()` call.
- Retries: verified in the installed SDK source. `max_retries=4` (5 attempts) on connection errors, 408, 409, 429
  and 5xx, with exponential backoff from 0.5 s to 8 s plus jitter, honouring `Retry-After` up to 60 s. 498 (flex
  capacity) maps to `TransientError`, 400 and 413 to a readable error.

**Live results (2026-11-27, the public Attention paper, passage-search route).** Qwen, thinking off: cited, correct
answer, 0.9 s model time. gpt-oss-120b, low: reasoning shown, cited answer, 1.0 s. Qwen, medium: 10.9 s (most likely a
rate-limit wait after two earlier requests in the same minute; not confirmed from logs), one unverifiable sentence
correctly struck through.

**Limitations.** No Google Search web lookup with Groq models. Answers appear at once, not streamed. A 4,000-token
budget means long documents are answered from fewer passages than with Gemini. Several questions in a minute hit the
7,000 input-token limit, and the SDK then waits before retrying.

---

## D11. DOCX (M4) — added 2026-11-27

**Problem.** Show Word documents faithfully enough to read, and make a citation land on the exact paragraph (and
words) it quotes. The brief asks to compare server-side conversion to PDF with native HTML renderers.

**Owner decision (2026-11-27): native HTML.** Options weighed:
- *LibreOffice headless → PDF, reuse the PDF viewer.* Best page fidelity, but ~700 MB install on an 8 GB machine,
  slower ingest, and the hard part becomes mapping DOCX paragraphs to PDF boxes (or losing DOCX structure by
  extracting from the PDF). Not chosen.
- *Native HTML in the browser.* Citations map to paragraphs by construction. Layout close to Word, not page-exact.
  Selected.

**Viewer: `docx-preview` 0.4.1** (Apache-2.0; only dependency `jszip` 3.10.2, dual MIT OR GPL-3.0-or-later, used
under MIT; licences from `npm view`, 2026-11-27). Lazily loaded chunk: 178.6 KB / 53.0 KB gzip (measured by
`vite build`). Not chosen: `mammoth` 1.13.0 (BSD-2-Clause) — semantic HTML only (no page geometry, table styling or
fonts), fidelity too low for "looks like my document".
Read in the source (`dist/docx-preview.mjs`) to make paragraph order exact:
- `parseBodyElements` reads `p`, `tbl`, `sdt`; `parseTableCell` only `p` and nested `tbl`; `parseParagraph` reads
  runs, hyperlinks, smart tags, content controls, `ins`, `del`, math; `parseRun` skips whole runs holding
  `fldChar`/`instrText`, renders tab as `\u2003`, `br` (text wrapping) as `<br>`, `noBreakHyphen` as `<wbr>`.
- With `breakPages: true` it **splits a paragraph at a page break into two `<p>`s** (`splitBySection`). We render
  with `breakPages: false`, so one `w:p` = one `<p>`. Vertically merged cells stay in the DOM (`display:none`).
- Hyperlink targets are copied from relationships as-is, so a `javascript:` target is possible: we keep only
  http(s)/mailto. Images come from the package as blob URLs; any other `src` is removed. Alt chunks (embedded HTML)
  and comments are not rendered; embedded fonts are not loaded (`ignoreFonts`).

**Extraction: Python stdlib `zipfile` + `xml.etree`, no new backend dependency.** The extractor mirrors the
viewer's traversal above, so `DocxRegion.para` = index of the rendered `<p>`; a cross-language parity test renders
the same generated .docx in jsdom and compares every paragraph's text in order (`docx.test.tsx`). Not chosen:
`python-docx` (MIT, adds lxml) — its paragraph/text rules differ from the viewer's (e.g. it doesn't descend into
content controls), which would break the index mapping.
Safety: expat 2.7.1 (bundled) caps entity expansion (protected since 2.4.1) and ElementTree never fetches external
entities; we also refuse any part containing `<!DOCTYPE`/`<!ENTITY` (OOXML never has one), cap each part at
64 MB unpacked and refuse >200× compression above 1 MB. Password-protected files (OLE container) fail with a clear
message; macro-enabled or template content types are refused.

**Locations.** `DocxLocation{regions:[{para, char_start, char_end}], paragraph_start/end | table,row_start/end}`.
Table blocks are rows as `cell | cell` lines; a quote that crosses cells yields one region per cell paragraph.
Labels: "paragraph 15", "table 1, rows 2–3" (paragraph numbers count non-empty body paragraphs).

**Measured / verified.** Backend 25 new tests, frontend 8 new tests, e2e `frontend/web/e2e/docx-smoke.mjs` green in
Brave (fake model): quote painted exactly, pin aligned within 4 px before and after zoom. **Not verified:** real
Word-authored files (all fixtures are generated by `backend/tests/docxgen.py`), large documents, live-model eval.


## D12. CSV (M5) — added 2026-11-28

**Problem.** Read CSV exactly, cite cells, answer aggregate questions over every row, show a navigable grid.

**Parsing: stdlib only, no new backend dependency.** Python's `csv` module was checked live (3.13.5): with
`strict=False` it keeps text after a closing quote (`"ab"c` → `abc`), treats a quote inside an unquoted field as
literal, yields `[]` for a blank line — and **swallows the rest of the file into one cell after an unclosed quote**
(`'"unterminated,x\nmore\n'` → one field). We wrote a small regex tokeniser with the same rules except that it fails
an unclosed quote, and mirrored it in TypeScript (parity test over 9 fixtures, `csv.test.tsx`). `csv.Sniffer` was not
used: heuristic and not mirrorable; our delimiter rule is deterministic. Not chosen: `pandas` (BSD-3, ~60 MB with
numpy, type coercion changes cell text), `polars`/`duckdb` (MIT; large native wheels, and DuckDB SQL from a model would
need its own sandboxing of file/extension functions).

**Query execution: declarative plan, our own evaluator.** Options weighed for "sandboxed query execution" (§6.7):
- *Model writes pandas/Python* — needs a real code sandbox; rejected.
- *Model writes SQL over SQLite (stdlib)* — `ATTACH`, `load_extension`, pragmas and recursive CTEs need an authoriser
  and a progress handler to be safe; an injection surface for little gain.
- *Model fills a JSON schema (`TablePlan`)* — nothing to execute or escape; covers filter / group / count / sum /
  average / median / min / max / distinct / top-N rows. **Selected.** Runs in the existing parsing sandbox (child
  process, timeout; RLIMIT_AS on Linux).

**Viewer: hand-written virtualised DOM grid, no new frontend dependency** (7.7 KB / 3.6 KB gzip lazy chunk, measured
by `vite build`). Considered: Glide Data Grid (MIT) — renders to canvas, so browser find, text selection and
screen-reader cells need re-implementing; Univer (Apache-2.0) and FortuneSheet (MIT) — full spreadsheet editors,
far beyond a read-only grid with cell highlights. Not benchmarked. Our grid renders only rows/columns in view, with a
sticky header row and row-number gutter, `role=grid` semantics, cell washes, gutter pin, find and zoom.

**Measured / verified.** Backend 90 CSV tests + 5 API tests (incl. 12 queries reproducing gold computed separately
with `Decimal`), frontend 27 tests, e2e `frontend/web/e2e/csv-smoke.mjs` green in Brave on an isolated stack (fake
model). **Not verified:** real exports (Excel, Sheets, databases), files near the size limit, live-model planning
quality (no eval run against Gemini/Groq yet).

## D13. Web search as a separate tool (replaces D9's Google grounding) — added 2026-11-28

**Problem (owner request).** Drop Gemini's built-in Google Search grounding; give the model a separate web search
tool, using the best free option, with well-structured context instead of a pile of text. D9's path also never
worked live (the key's tier returned 429 on every grounded call) and Groq had no web search at all.

**How the model uses the tool.** The answer schema's `web_query` field is the tool call: the model fills it when
the blocks can't answer (or abstains). That works the same on Gemini and Groq, with no provider tool-calling code.
The engine runs the query; one structured call (`WebAnswerOut`) answers from numbered `<source n title domain>`
elements only, each segment citing `{source, quote}`. The backend keeps a segment only if a quote is found in the
named source (exact, normalised, then fuzzy ≥ `QUOTE_FUZZY_MIN`) and every number in it appears in those sources:
the document citation rules. Source text is passed verbatim (only `</source` is neutralised) so quotes match it.

**Engines compared (2026-11-28).**
- **`ddgs` 9.16.1** (renamed from `duckduckgo-search`; MIT per installed metadata; deps `primp` 2.0.1 MIT, `lxml`,
  `click`). Keyless metasearch that reads engines' result pages (DuckDuckGo, Bing, Brave, Google, Yahoo, Mojeek,
  Wikipedia, …), `backend="auto"` rotates them. Results are `{title, href, body}` with ~250–400-char snippets.
  **Measured unreliable:** first query 5 hits in 4.3 s; minutes later, 15 of 18 engine/query combinations returned
  "No results found" (throttling), `auto` 1 of 2. Two later live lookups succeeded (4–8 s). Unofficial scraping of
  engines' pages: acceptable locally, not a basis for a hosted service.
- **Tavily Search API** (docs.tavily.com, read 2026-11-28): "1,000 free API Credits every month. No credit card
  required."; basic search = 1 credit; returns per result `title`, `url`, `content` (up to 3 chunks of ~500 chars,
  `chunks_per_source`), relevance `score`; auth `Authorization: Bearer`. Built for LLM context. Called with httpx
  (no SDK). **Not verified live** (no key yet). Rate limit not stated in the docs.
- Brave Search API: ~$5 monthly credit (≈1,000 queries); comparison pages disagree on whether a card is required
  ([parallel.ai](https://parallel.ai/articles/best-free-web-search-api), [cloro.dev](https://cloro.dev/blog/best-search-api/)). Not built; same interface would take it.
- SearXNG: free if self-hosted, AGPL-3.0 — excluded from the hosted path by CLAUDE.md.
- **LangChain wrappers: not used.** `DuckDuckGoSearchResults` (langchain-community 0.4.2) returns the same
  title/link/snippet as `ddgs`, as a joined string, JSON string or list of dicts
  ([reference](https://reference.langchain.com/python/langchain-community/tools/ddg_search/tool/DuckDuckGoSearchResults)).
  It adds no context, only langchain-core/community. The structure the model needs (numbered sources, title,
  domain, verbatim text) is 10 lines in `build_web_prompt`.

**Selection.** `WEB_SEARCH_PROVIDER=auto`: Tavily when `TAVILY_API_KEY` is set (best free quality and LLM-ready
chunks), else `ddgs` (free, no account, flaky). `tavily` / `ddgs` force one. Interface `backend/websearch/` so
Brave or others drop in. Search failures and malformed answers become `unavailable` with a note; the document answer
is never affected.

**Verified live (2026-11-28):** `ddgs` + gemini-3.5-flash-lite → "BLEU stands for bilingual evaluation
understudy." citing en.wikipedia.org, quote verified (search 8.3 s, answer 0.9 s, 797 input tokens); `ddgs` +
qwen/qwen3.8-27b (Groq) → same answer citing 2 sources (search 4.1 s). **Not verified:** Tavily live, hit quality
over many queries, how often `ddgs` is throttled over a day.

## D14. XLSX (M6) — added 2026-11-29

**Problem.** Read workbooks exactly (several sheets, number formats, merged and hidden cells), cite cells, answer
aggregate questions, and — owner decision 2026-11-28 — compute formulas whose result the file didn't save.

**Reading: stdlib only, no new backend dependency.** zipfile + ElementTree, worksheets streamed with `iterparse`,
through the package-safety module shared with DOCX (`extraction/ooxml.py`). Not chosen: `openpyxl` 3.1.5 (MIT,
verified on PyPI; pure Python, but loads whole sheets into its object model and adds a dependency for what ~300 lines
of our own reader do); `python-calamine` 0.10.0 (MIT on PyPI, Rust wheel; fast, but gives values only — no formulas,
styles or hidden flags, which we need).

**Formula engine: our own.** Candidates checked on PyPI (2026-11-28, `pypi.org/pypi/<name>/json`; xlcalculator's
dependencies read from its sdist `setup.py`):
| Library | Version | Licence | Dependencies | Verdict |
|---|---|---|---|---|
| `formulas` | 1.3.4 | EUPL 1.1+ (copyleft) | numpy, scipy, schedula, regex, numpy-financial… | rejected: copyleft for a hosted service, heavy |
| `pycel` | 1.0b30 | GPLv3 | openpyxl, networkx<2.7, numpy, ruamel.yaml | rejected: GPL, pinned old networkx |
| `xlcalculator` | 0.5.0 (last upload 2023-02-06) | MIT | pandas, numpy, scipy, openpyxl, jsonpickle, mock… | rejected: ~100 MB of deps on an 8 GB machine, unmaintained, jsonpickle |
| own parser + evaluator | — | ours | none | **selected** |
Ours: a precedence-climbing parser to tuple trees (no `eval`, nothing executed), Excel value rules, ~95 functions,
lazy IF/IFERROR/CHOOSE, cycle detection, a step budget, and "not computed: <reason>" for anything outside the list.
Saved results are never recomputed. Not benchmarked against the libraries above (none was installed).

**Viewer: renditions + the shared grid, no new frontend dependency.** Parsing XLSX in the browser would need a zip
reader and a second copy of the formula engine; instead extraction emits per-sheet JSON (gzipped, stored next to the
original) and the CSV grid was generalised into `viewers/grid/Grid.tsx`. XLSX lazy chunk 6.6 KB / 3.0 KB gzip
(`vite build`). SheetJS was not considered (its current builds are not distributed through npm).

**Measured / verified (Apple M2, CPU).** Backend 100 XLSX tests + 3 API tests; frontend 14 XLSX tests (+ CSV suite
unchanged on the shared grid); e2e `frontend/web/e2e/xlsx-smoke.mjs` green in Brave on an isolated stack (fake
model). Generated workbook, 20k rows × 5 columns, 20k formulas without saved results: extraction 2.9 s in the sandbox
(incl. process spawn), peak RSS 198 MB, renditions 320 KB gzipped. 100k rows (500k cells, 100k unsaved formulas):
extraction 13.1 s, one table query 8.0 s, peak RSS 744 MB, renditions 1.6 MB. **Not verified:** real Excel/Sheets/
LibreOffice files (all fixtures generated), strict-OOXML files, live-model planning over several sheets, our results
against Excel's on a shared corpus.

## D15. JSON and JSON Lines (M7) — added 2026-11-29

**Problem.** Read JSON exactly (including JSONC and JSON Lines, owner decision 2026-11-29), cite single values by
JSONPath and exact span, answer aggregate questions over arrays of records, show a tree people can read.

**Parsing: our own span-tracking parser on the stdlib, no new dependency.** Citations need each value's exact
offsets in the file; stdlib `json.loads` returns values only, no positions. Not chosen: `orjson` (already in the
lock as a transitive dependency; fast, but values only, no spans, no comments); `ijson` (streaming events, no
character offsets; adds a dependency); `json5`/`commentjson`-style parsers (accept far more than JSONC: unquoted keys,
single quotes, hex numbers — not what the owner asked for). Ours: an iterative recursive-descent loop (depth cap 256,
2 M node cap) that hands strings to the stdlib's C `json.decoder.scanstring` (verified present in CPython 3.13.5; not
listed in typeshed, so it is typed locally). Mirrored in TypeScript for the viewer; parity test over 8 fixtures (comments,
trailing commas, `\u` escapes, an astral emoji for code-point vs UTF-16 offsets, duplicate keys, deep nesting, a root
scalar, BOM + CRLF, mixed JSON Lines) compares every node's path, kind, span, parent and key.

**Queries: the existing declarative table plan (D12), over arrays of 2+ objects.** No JSONPath/JMESPath query
language from the model: a filter expression is executable syntax that would need its own sandboxing, and the table
plan already covers filter / group / aggregate / top-N. Each query names its array by path.

**Viewer: hand-written virtualised tree + the TXT viewer for Raw; no new frontend dependency.** Not chosen:
`react-json-view` / `@uiw/react-json-view` style components (render every node, no virtualisation for large files,
and highlight by path rather than by the backend's spans). Lazy chunk 15.9 KB / 6.4 KB gzip (`vite build`).

**Measured / verified (Apple M2, CPU).** Backend 46 JSON tests + 3 API tests; frontend 20 JSON tests; e2e
`frontend/web/e2e/json-smoke.mjs` green in Brave on an isolated stack (fake model), CSV/XLSX smokes still green.
Generated 1.8 MB files: `.json` with 15k records → extraction 0.63 s in process (1.2 s in the sandbox incl. spawn),
one grouped query 0.48 s, peak RSS 153 MB; `.jsonl` with 20k records → 1.09 s, query 0.92 s, peak RSS 222 MB. Files
are capped by `MAX_TEXT_CHARS` (2 M chars). **Not verified:** real-world exports (API dumps, logs, configs from
other tools), live-model planning quality (no eval run against Gemini/Groq yet).

## D16. XML (M8) — added 2026-11-30

**Problem.** Read generic XML exactly (owner list: `.xml .xsd .xsl .rss .atom .gpx .kml .plist`), refuse entity
attacks, cite elements/attributes by XPath and exact span, answer aggregates over repeated records, and read prose
XML comfortably (owner: Reading view, opened by default for prose).

**Parsing: our own span-tracking parser on the stdlib, no new dependency.** Citations need each node's exact offsets.
Not chosen: `xml.etree` / `xml.dom.minidom` (no end offsets; stdlib docs warn they are not secure against maliciously
constructed data); `defusedxml` (PSF, safe wrappers over the same stdlib parsers, still no spans; adds a dependency);
`lxml` (BSD, has `sourceline` but no character offsets, plus a large native wheel); stdlib `expat` directly
(`CurrentByteIndex` gives start positions only; end tags would need re-scanning, and the browser needs a mirror anyway).
Ours never resolves entities. A DOCTYPE is skipped, never fetched, and refused when it declares `<!ENTITY`, so
billion-laughs, external-entity and parameter-entity inputs fail before any expansion (tested). Mirrored in
TypeScript; parity test over 8 fixtures (references, CDATA, astral characters, mixed content with comments,
namespaces, BOM + CRLF + DOCTYPE + PIs, an empty root, non-ASCII names). It compares each node's path, kind, span,
parent, name, value, every element's reading text and the prose share.

**Queries: the existing table plan (D12) over repeated record elements.** No XPath from the model, for the same reason
as JSONPath in D15.

**Viewer: hand-written virtualised tree + a Reading view on the Markdown page styles + the TXT viewer for Raw; no new
frontend dependency.** Reading view uses CSS `content-visibility: auto` on paragraphs (not on cited ones, whose pin and
wash sit outside the box) instead of virtualising variable-height text.

**Measured / verified (Apple M2, CPU).** Backend 44 XML tests + 3 API tests (incl. the `ENABLED_FEATURES` flag);
frontend 20 XML tests; e2e `frontend/web/e2e/xml-smoke.mjs` green in Brave on an isolated stack (fake model), JSON
smoke still green. Generated 1.82 MB `.xml` with 15k records (2 attributes + 4 children each): extraction 2.12 s in
process, one grouped sum 1.65 s, peak RSS 197 MB. Cost is spread over parsing (~0.8 s), table building and the
shared column profiling; no single hot spot. **Not verified:** real-world XML (feeds, GPX/KML, plists, DocBook/TEI),
non-UTF-8 files that rely on their `encoding=` declaration, live-model planning quality.

## D17. Google Drive file storage — added 2026-11-30

**Problem.** Owner request: keep uploaded originals and viewer renditions in Google Drive instead of `var/data`, and
choose an approach that can later serve real users (ADR-0011).

**Client: Drive API v3 REST over `httpx` (already a dependency); no new dependency.** The store needs six calls
(token refresh, files.list, folder create, resumable upload, get `alt=media`, delete). Not chosen:
`google-api-python-client` + `google-auth` + `google-auth-oauthlib` (Apache-2.0, but synchronous, three packages
plus `httplib2`, and it would need a thread per call in our async API/worker).

**Auth: OAuth refresh token with scope `drive.file`.** Google lists `drive.file` under non-sensitive scopes
"recommended for most use cases" and `drive` under restricted scopes ("If you store restricted scope data on
servers … you must go through a security assessment")
(developers.google.com/workspace/drive/api/guides/api-specific-auth, read 2026-11-30). Service accounts were not
chosen: they cannot hold files in a personal Gmail My Drive; that needs a Workspace Shared Drive.

**Protocol facts used (Google docs, read 2026-11-30).** Resumable upload: `POST …/upload/drive/v3/files?
uploadType=resumable` returns a `Location` session URI; chunks are multiples of 256 KiB except the last; `308` means
continue, and the `Range` response header says where (guides/manage-uploads). Search: `appProperties has { key='k'
and value='v' }` (guides/search-files). Download: `files.get` with `alt=media`; a `Range` header selects bytes
(reference files/get, guides/manage-downloads). Delete skips the trash (reference files/delete). OAuth:
loopback `http://127.0.0.1:port` redirect, token endpoint `https://oauth2.googleapis.com/token`; External apps in
"Testing" status get refresh tokens that expire in 7 days (identity/protocols/oauth2, oauth2/native-app).

**Measured / verified.** 8 unit tests against an in-process fake of those endpoints (`httpx.MockTransport`): folder
creation and reuse across processes, dedupe, 256 KiB chunk rule, resume from a short `Range`, size/empty limits
before any call, temp copy removed, ranged reads, delete, 401 refresh, 503 as retryable, revoked token message.
Backend suite 484 passed. **Not verified:** any call against the live Drive API (no OAuth client yet); `206` and
`Content-Range` on ranged downloads (not stated in the docs); `files.list` visibility of app-created files under
`drive.file` (implied, not stated); throughput and latency.

## D18. PPTX (M9) — added 2026-11-30

**Problem.** Show slides as they look in PowerPoint (owner: "don't compromise") and still highlight the exact cited
words, cells or shapes; read everything a deck holds (slide text, tables, notes, hidden slides, chart data, SmartArt,
alt text, comments).

**Rendering: LibreOffice headless (MPL-2.0) converts the deck to PDF; structure and citations come from our own OOXML
reader; PDFium glyph boxes on the render are matched to the OOXML text.** Not chosen: native HTML/canvas only (exact
boxes, but charts, SmartArt, theme effects and fonts are a long tail that never closes; it stays as the fallback
when conversion fails); LibreOffice → PDF alone (fidelity, but citations could only say "page N": no shape identity,
no notes, no chart data). MPL-2.0 is not AGPL/SSPL, so it is allowed in the hosted path. Run as a separate
`soffice --headless --convert-to pdf` process per document with its own throwaway profile and a timeout, inside the
parsing sandbox; macros are never run by headless conversion of a .pptx (no Basic in OOXML).

**Spike (2026-11-30, Apple M2, LibreOffice 26.8.3.1 via Homebrew, Carlito + Caladea fonts installed).** Decks were
generated with python-pptx in a throwaway environment (not a dependency): a 7-slide feature deck (title, bullets with
levels, table, clustered column chart, group, 30° rotated text box, wrapped auto-fit paragraph, mixed run sizes,
Japanese + Hindi text, a hidden slide), the same deck in Arial, and a 200-slide text deck.
- Page size equals slide size exactly (13.333 × 7.5 in → 959.98 × 540 pt; 10 × 7.5 in → 720 × 540 pt).
- Hidden slides are **skipped by default**; `impress_pdf_Export` with JSON filter option
  `{"ExportHiddenSlides":{"type":"boolean","value":"true"}}` exports them (6 → 7 pages). Page *i* = slide *i*.
- Conversion: first run 3.9 s (cold), warm 1.0 s; 200 slides 1.5 s. Peak RSS 250–433 MB (the 200-slide deck).
- Matching paragraph text (whitespace removed) to the page's PDFium chars, choosing the occurrence inside the shape's
  frame: feature deck 35 / 36 paragraphs matched, 573 / 580 matched chars inside their frame (the 7 outside are the
  rotated box, whose axis-aligned frame doesn't contain rotated glyphs); 200-slide deck 1,200 / 1,200 paragraphs,
  26,944 / 26,944 chars inside. Group transforms and layout/master placeholder geometry were applied. Mapping time
  0.25 s for 200 slides.
- **Failure: Japanese text rendered blank on macOS.** LibreOffice imports it (present in its ODP export) and reserves
  its width, but draws no glyphs, with the theme's empty East Asian font, with a theme East Asian font set, with a
  run-level `<a:ea>` (Hiragino Sans, Arial Unicode MS), and with a font-substitution rule in the profile. Hindi
  rendered correctly (Noto Sans). Cause not found within the time-box. **Not verified:** CJK on Linux with fontconfig
  + Noto CJK (the production path; needs the container image, a large download awaiting the owner's OK).
  Mitigation built in: text that doesn't match the render keeps a shape-box highlight from OOXML geometry and the
  slide is flagged, so citations still land.
- **Not verified:** real-world decks (owner preparing samples), SmartArt and chart text placement on the render,
  embedded fonts, right-to-left text, decks above 500 slides.

## D19. Images and scanned PDF pages: local OCR + vision model (M10) — added 2026-11-30

**Problem.** Read text in images (PNG, JPEG, WebP, TIFF, GIF, BMP, HEIC) and in scanned PDF pages, locally, with word
boxes for exact highlights. Owner (2026-11-30): English for now; scanned PDFs in M10; HEIC wanted; pictures without
text described by a vision model, clearly labelled; handwriting and signatures left to Claude's judgment.

**OCR engine: RapidOCR 3.10.0 (Apache-2.0) with PP-OCRv6 small detection + recognition (Apache-2.0 model weights,
shipped inside the wheel, 31 MB; no download at run time) on onnxruntime 1.32.0 (MIT), CPU.** Transitive:
opencv-python-headless (Apache-2.0), pyclipper (MIT), shapely (BSD-3), omegaconf (BSD-3), colorlog (MIT), tqdm
(MPL-2.0/MIT), requests (Apache-2.0), six (MIT). Not chosen: Tesseract (its Homebrew lib is broken on this machine and
it needs a system package in the image), docTR (PyTorch-sized), Surya (licence restricts commercial use), PaddleOCR
full stack (heavy), Apple Vision (macOS only, not the hosted path).

**Spike (2026-11-30, Apple M2, CPU, synthetic English pages with known text and boxes: 3 fonts × 200 dpi / 100 dpi /
small type, with JPEG q30, blur, skew 2°, 90° turn, 4% salt noise).** Configs, 36 pages each (1,776 lines):

| config | mean CER | bad lines | s/page median / max | peak RSS |
|---|---|---|---|---|
| v6 small (default) | 6.41% | 148 | 5.69 / 14.80 | 1216 MB |
| v6 small, max_side_len 3000 | 5.80% | 134 | 4.62 / 12.35 | 1248 MB |
| v6 medium | 4.97% | 103 | 19.82 / 74.04 | 1650 MB |
| v6 det + v5 English rec | 7.67% | 160 | 4.89 / 10.85 | 927 MB |

- Most error came from one failure: lines wider than ~12× their height came back garbled (e.g. a 42-line page: 40
  exact, 2 garbled — the two longest). **Fix: we run detection, then recognise each line ourselves, cutting lines
  wider than 12× their height at the widest blank gap.** 6 clean pages: CER 3.43% → 0.04%, bad lines 9 → 0, +8% time.
  4 onnxruntime threads vs auto: no measurable difference.
- 90° turned pages: CER ~68% as shipped (its classifier only flips 180°). **Fix: orientation check** (tall boxes →
  try 90/270, else 0/180; the turn whose 8 largest lines the recogniser scores highest wins). After: CER 0.05% at
  0/90/180/270. First-word box x-IoU against truth 0.79–0.96.
- Gotcha: RapidOCR keeps `use_det/use_cls/use_rec` from the previous call; we pass all three every time.
- Heavy salt noise (4% of pixels) still fails (0 lines on some pages); real scans rarely look like that. Not tuned.
- Measured in the app path: a 1400×1000 PNG in 1.5 s (engine load 0.8 s, detection 0.8 s).

**Handwriting, signatures, pictures.** The detector only finds text-like ink. Ink outside every text box is found
with a coarse grid and connected components (numpy, no new dependency): small blobs (signatures, stamps, ticks) and
lines the recogniser scores below 0.6 become *read* tasks; large blobs (photos, charts inside a page) and whole pages
with under 80 recognised characters become *describe* tasks. The vision model (Gemini via `LLMProvider.see`, model from config) returns
only `{kind, text}`; boxes come from our detector (rule 2). Readings are labelled as AI readings everywhere (prompt
attribute, `ai_vision` citation flag, dashed mark, pill title). A signature reading never claims who signed.

**HEIC: pi-heif 1.4.0 (decode only; LGPLv3 binary wheel bundling libheif + libde265).** Not chosen: pillow-heif —
its wheels are GPLv2 because they bundle the x265 encoder. Pillow 13.0.0 (MIT-CMU, per its metadata) for decoding everything else.

**Not verified:** real scans and phone photos (owner samples), handwriting accuracy of the vision model, the
vision model ID's image support on the live API (no call made in this session), 500-page scanned PDFs (time ≈ 5 s ×
pages; `OCR_TIMEOUT_S` 1800), Linux container memory under `RLIMIT_AS` with onnxruntime.

## D20. Audio: local speech recognition + speaker diarization (M11) — added 2026-12-01

**Problem.** Brief §8A: the most accurate local transcription in a small footprint, with word timings, per-word
confidence and (owner, 2026-12-01) speaker labels, on an 8 GB M2. English only.

**Runtime.** sherpa-onnx 2.0.3 (Apache-2.0, from its PyPI metadata; wheel ~40 MB with its own onnxruntime, imports
alongside onnxruntime 1.32 in the same process). It runs all three candidate recognisers, Silero VAD and a
pyannote + speaker-embedding diarization pipeline, with no PyTorch. Not chosen: faster-whisper + WhisperX (PyTorch
for alignment and pyannote: too heavy for 8 GB beside the embedder); onnx-asr (recogniser only); PyAV for decoding
(its macOS wheel bundles libx264/libx265 and is configured `--enable-libx264` — GPL; same reason as pillow-heif in
D19). Decoding uses the ffmpeg program as a subprocess instead.

**Spike (scratchpad, timeboxed).** Owner-approved downloads (2026-12-01). Test audio, all with exact references:
- *clean*: 73 LibriSpeech dev-clean utterances (HF `hf-internal-testing/librispeech_asr_dummy`, CC-BY-4.0), 8 min,
  concatenated with known onsets;
- *noisy*: the same with pink noise at 5 dB SNR;
- *accented*: macOS `say` voices Aman (en-IN) and Karen (en-AU), 2.9 min;
- *meeting*: 5 speakers (4 `say` voices + the LibriSpeech speaker), 86 turns with 0.15–0.6 s gaps, 7 min;
- *long*: the same construction, 110 min, 15 dB noise.
Onsets are sample-exact for TTS clips; LibriSpeech clips were trimmed at an amplitude threshold, so their onsets
include breaths (onset errors there are an upper bound). WER uses lower-case, punctuation stripped, no number
normalisation (digits vs spelled numbers count as errors for every engine alike).

| Engine (int8, 2 threads, batch 1) | clean WER | noisy WER | meeting WER | word times | RTF | peak RSS |
|---|---|---|---|---|---|---|
| **Parakeet TDT 0.6B v2** | **3.83%** | **23.4%** | **8.5%** | yes, per token | 0.12 | 0.9 GB |
| Moonshine base (2026-02 quantized) | 11.4% | 56.6% | 12.2% | none returned | 0.03–0.07 | 0.5 GB |
| Whisper distil-small.en | 8.4% | 42.4% | 10.6% | none returned | 0.31–0.49 | 0.7–0.9 GB |

- The accented set gave ~27–30% for every engine; inspection showed several `say -v Aman` clips are garbled TTS
  plus digit/word mismatches, so it is not used to rank. Real accented speech is still untested.
- Parakeet word onsets: TTS sets (exact references) median 26 ms, p95 68 ms; LibriSpeech (breath-inclusive
  references) signed median +20 ms, p5 −140 / p95 +340 ms. Frames are 80 ms. **No separate aligner needed.**
- Batch of 8 streams: same WER, RSS 1.6 GB and slower per second of audio on this machine; batch 1 chosen. 4 threads
  were slower than 2 here (RTF 0.18 vs 0.12).
- Word confidence = exp(mean token log-probability). Marking words below 0.7: clean flags 1.6% of words, noisy 5.6%
  of which 59% are wrong (recall of errors 36%). Below 0.8 flags more (9.6%) at 54% precision. 0.7 chosen.
- Whisper in sherpa-onnx warned that decoding stopped at its token limit on some short segments (possible truncation).

**Diarization** (pyannote segmentation 3.0 int8 + embedding, sherpa-onnx fast clustering), meeting set:

| Embedding · threshold | voices found (of 5) | utterances to the right speaker | DER (no collar) |
|---|---|---|---|
| CAM++ en VoxCeleb · 0.5 | 7 | 89.5% | 20.4% |
| **CAM++ en VoxCeleb · 0.6** | **5** | **96.5%** | **10.5%** |
| CAM++ · 0.7 | 4 | 82.6% | 20.8% |
| TitaNet small · 0.5 / 0.7 | 7 / 4 | 88.4% / 82.6% | 21.1% / 20.8% |

DER's miss/false-alarm part (~8%) is mostly reference boundaries (clip padding, `min_duration_off`). CAM++ chosen:
same accuracy as TitaNet, smaller (28 MB).

**Long recordings broke the clustering.** The 110-minute set at threshold 0.6: **28 voices found for 5, 69.4% of
utterances right, DER 42.2%**; a 30-minute slice: 14 voices, 84.3%. Diagnosis (cluster → reference speaker, cosine of
cluster mean embeddings): one voice split into up to 6 clusters that are 0.81–0.98 alike; the only distinct pair
above 0.7 was two Apple TTS female voices (0.75). **Fix (`diarize.merge_voices`):** own CAM++ embedding per turn
(≥ 1 s, first 10 s), cluster means from turns ≥ 1.5 s, agglomerative merge while cosine ≥ 0.8, clusters under 3% of
the speech folded into the nearest voice, then every embeddable turn re-assigned to its nearest voice.

| Set | before (voices · utterances right) | merge 0.5 / 0.6 / 0.7 | **merge 0.8 + re-assign** |
|---|---|---|---|
| meeting 7 min | 5 · 96.5% | 4 · 82.6% / 4 · 82.6% / 5 · 96.5% | **5 · 97.7%** |
| long, first 30 min | 14 · 84.3% | – / 4 · 83.8% / 4 · 83.8% | **5 · 96.4%** (0.85 same) |
| long, 110 min | 28 · 69.4% | – | **5 · 95.8%** |

Merging costs ~0.015 × real time. Diarization itself 0.21 × real time on 2 threads with nothing else running.

**Full extractor through the sandbox** (real models, the meeting as a 96 kbit/s MP3, idle machine): 418 s of audio in
91 s including model loading (**0.22 × real time**), peak RSS 1.15 GB, 5 voices, **98.3% of words to the right
speaker**, 24 of 1,100 words below 0.7 confidence. Before the merge step the same run found 6 voices (97.8%).

**Licences (read from the downloaded files / model cards):** Parakeet TDT 0.6B v2 CC-BY-4.0 (attribution required;
README); pyannote segmentation 3.0 MIT (LICENSE in the archive); CAM++ en VoxCeleb Apache-2.0 (ModelScope
`iic/speech_campplus_sv_en_voxceleb_16k`); Silero VAD MIT (GitHub licence API); Moonshine English MIT (not used).

**Not verified:** real recordings (owner samples pending), real accented and overlapping speech, phone-quality
audio, a 60+ minute recording through the full app (the spike measured diarization on 110 min; recognition time is
per stretch and scales linearly), Linux container memory under `RLIMIT_AS`, Docker image build with ffmpeg. The merge
threshold was tuned on synthetic voices; real voices are usually further apart, but the owner's recordings should
confirm it.

## D21. Video: scene frames, playback copy, MoviePy (M12) — added 2026-12-01

**Problem.** Brief §2 / §8A: video = the audio speech pipeline on its soundtrack plus frame extraction. Owner
(2026-12-01): on-screen text read by OCR, labelled AI descriptions for frames without text, 500 MB / 60 min, five
containers, no evals. Questions: how to pick frames, what the browser plays, what it costs on the 8 GB M2.

**Spike (scratchpad, timeboxed, no downloads).** Test clip: 6 slides drawn with Pillow (25 s each, last held 50 s),
then 30 s of ffmpeg `testsrc2` motion; macOS `say` speech; H.264 1080p30 + AAC, 205 s. A 61-minute file was made by
looping it (`-stream_loop`, stream copy). Homebrew ffmpeg 8 has libx264, libvpx and SVT-AV1 but no `drawtext`.

| Frame selection on the clip (truth: changes at 0, 25, 50, 75, 100, 125 s; motion from 175 s) | found |
|---|---|
| ffmpeg `scdet` threshold 10 | 175 only (slide changes too small a share of the picture) |
| 9×16 difference hash, keep when held still | 0, 74, 125 (missed 3 of 5) |
| **160×90 grey, > 24 levels moved: change > 0.4% vs last kept and still < 0.2% for 1 s** | **0, 25, 50, 75, 100, 125** |

PySceneDetect was not tried: its detectors also score whole-picture change (like `scdet`), and it would add OpenCV.

| 61-minute file (1080p H.264), M2 | wall | peak RSS |
|---|---|---|
| decode at 1 fps + change detection | 108 s | 115 MB (ffmpeg) + 29 MB |
| remux to faststart MP4 (`-c copy`) | 2 s | 56 MB |
| transcode 1080p HEVC → 720p H.264, `veryfast` CRF 26 (5-min `testsrc2`, ×12) | 62 s / 5 min ≈ 12 min / h | 278 MB |
| same, `faster` | 85 s / 5 min | 328 MB |
| OCR one 1080p frame (`backend/ocr`) | 0.74 s (slide), 1.31 s (busy) | — |

`testsrc2` is synthetic motion; real camera footage may encode slower or faster.

**Target codec.** H.264 + AAC in MP4 plays and seeks in every browser. VP9/WebM was considered (BSD libvpx): WebKit
reports Safari plays WebM through MSE only, not file playback (WebKit bug 216652), and user reports describe
VP9-in-MP4 failures; not verified on a device here. AV1 needs recent hardware for Safari. Chosen: remux H.264 8-bit
4:2:0 originals; transcode the rest to H.264 with libx264 (inside the ffmpeg program, as ADR-0014; Debian's ffmpeg
is built with it). H.264 patent licensing for hosted encoding: not assessed, flagged for M-Prod.

**MoviePy** (asked by the owner): MIT, an editing/compositing library that reads frames through an ffmpeg pipe, as
`transcription/media.py` already does. It adds imageio, imageio-ffmpeg (bundling its own ffmpeg binary, licence not
checked), proglog and decorator, and nothing this milestone needs (probe, one-pass frame sampling, remux/transcode).
Not adopted.

**After building, real models through the sandbox** (205 s spike clip, idle M2): 52 s wall (0.25 × real time), peak
963 MB, 7 scenes, 58 words, 1 voice, remuxed. Every slide was first sent to vision (slides hold < 80 chars, the image
threshold); video now describes only frames under 20 chars.

**Not verified:** real recordings (phone video, screen recordings with scrolling, camera footage), a 60-minute video
through the full app, Linux container memory with a transcode under `RLIMIT_AS`, Safari playback of the remuxed copy,
the Debian ffmpeg's libx264 in a built image.

## D22. Production hosting and Linux readiness (M-Prod) — added 2026-12-02

**Question:** can EveryDoc run on Linux cloud hosts (development is on macOS), and which hosting fits? Recommendation
only; nothing here is built, measured or adopted. Supabase, Vercel and Cloudflare R2 are not yet evaluated against the
code.

**Hosting recommendation (unverified: pricing and limits not checked).**
- Frontend: static Vite build on Cloudflare Pages (the brief's choice). Vercel would work equally well.
- Backend API and workers: a container host (Fly.io, Railway, Render or similar), not Vercel serverless. The backend
  runs ffmpeg, local speech models, 500 MB video uploads, jobs lasting minutes and streamed chat. Serverless time,
  body-size and process limits do not fit (from memory, not checked). Split API and ingestion worker so heavy video
  jobs do not starve chat. Video peaked at 963 MB, so plan at least 1–2 GB per container.
- Postgres: managed (Supabase or Neon). Supabase fits "managed Postgres" in the brief. Use the direct or session
  connection: its transaction pooler can break asyncpg prepared statements (not tested here). Which extensions the
  migrations need (for example `pgvector`) is not yet checked against Supabase.
- File storage: Cloudflare R2 through the existing `Storage` interface (brief section 4: S3-compatible, signed URLs,
  Range). Google Drive `drive.file` (D17) suits a single-owner demo, not a hosted multi-user service.
- Auth: Supabase Auth could fill the "real auth" item; it needs its own evaluation before adoption.

**Linux readiness (from the code, not from a Linux run).**
- Ready: `infrastructure/docker/backend.Dockerfile` builds on `python:3.13-slim` with LibreOffice, fonts and ffmpeg;
  `docker-compose.yml` already runs the stack in Linux containers. The only OS-specific code is
  `backend/extraction/sandbox.py`, which skips `RLIMIT_AS` on macOS; Linux enforces it.
- **Not verified:** extraction memory under `RLIMIT_AS` on Linux for OCR, audio and video (largest risk: a limit
  macOS never applied could fail jobs); Docker build with ffmpeg and libx264; PPTX rendering and CJK fonts on
  Linux; torch on `linux/amd64` (the lock bundles CUDA there; pin a CPU index before building amd64 images);
  Safari playback of the remuxed video; H.264 licensing for hosted encoding.

**Next step:** build the image for `linux/amd64`, run the test suite inside it, and run one real file per format
with the limit active. Needs owner approval first (large download).

**Results (M-Prod part 1, 2026-12-02; owner approved the download).**
- torch: Linux now resolves `torch 2.15.0+cpu` from the PyTorch CPU index (`[tool.uv.sources]`, marker
  `sys_platform == 'linux'`); the relock dropped every `nvidia-*` wheel and `triton`. macOS lock unchanged (MPS).
- `linux/amd64` image (emulated on the M2): builds, 4.84 GB; ffmpeg has `libx264` and `aac`; LibreOffice 26.8.3;
  30 CJK fonts. Suite: everything passed except tests needing a font or memory limits (below). Memory-limit results
  under emulation are not valid: `RLIMIT_AS` breaks Rosetta itself (`rosetta error: mmap_anonymous_rw mmap failed`).
- Native `linux/arm64` image: 4.41 GB. This is where the kernel limit was checked.
- **Bug found and fixed:** with the 1024 MB `RLIMIT_AS`, every OCR read failed on Linux (image, HEIC, scanned PDF,
  video frames) while using only 78–465 MB resident; it still failed at 2048 MB and passed at 4096 MB. ONNX Runtime
  and BLAS reserve address space per CPU thread, so an address-space cap tracks core count, not need. The sandbox now
  caps resident memory (parent reads `/proc/<pid>/statm` every 0.2 s and stops the child over the cap) and keeps
  `RLIMIT_AS` only as an 8x backstop. Programs the child starts (ffmpeg, LibreOffice) are not measured.
- Measured peaks (resident, Linux arm64, one process per file): text formats 62–156 MB; 12 MP photo 1.22 GB;
  20-page 200 dpi scan 955 MB (does not grow with pages); 2-page scan 928 MB; audio 1.0 GB; short video 1.16 GB.
  OCR got its own cap, `OCR_MEMORY_MB` 2048 (was the 1024 MB parse cap).
- **Font-dependent OCR rules (found because Linux has Noto Sans, not Arial):** a signature about one line tall was
  dropped (`_stray_ink` needed 1.5 lines; now 1); a wide, short signature on a small image was called a picture
  (now a picture must also be 3+ lines tall); a slide heading was missed because the median line height included
  the heading itself (now measured against the other lines). Regression tests added; the suite passes with both fonts.
- PPTX CJK on Linux: a slide with Japanese, Chinese and Korean text rendered by LibreOffice and every word matched
  (D18's macOS gap does not occur in the image).
- Final: macOS 618 passed, 1 skipped (Linux-only watchdog test); Linux arm64 619 passed. 14 sample files (one per
  format, plus HEIC) read within limits via `python -m scripts.sandbox_check`.
- Still not verified: amd64 memory behaviour on a real (non-emulated) x86 host; Safari playback of remuxed video;
  H.264 licensing for hosted encoding; a 60-minute video under the new cap.

## D23. Authentication provider (M-Prod) — added 2026-12-02

**Question:** which hosted login service should replace the local single-user stub at scale? Owner chose **Supabase
Auth** (2026-12-02) after this comparison.

**How it plugs in.** The backend gets a new `AuthProvider` that checks each request's bearer JWT against the
provider's public keys (JWKS), cached in memory. No per-request call to the provider and no password storage in
EveryDoc. Only this provider changes if the vendor changes. `LocalSingleUserAuth` stays for development and tests.

| | Supabase Auth | Clerk | Auth0 |
|---|---|---|---|
| Free | 50,000 MAU | 50,000 retained users | 25,000 MAU |
| Paid | Pro $25/mo incl. 100,000 MAU, then $0.00325/MAU | Pro $25/mo incl. 50,000, then $0.02/user | B2C Essentials $35/mo for 500 MAU, $700/mo at 10,000 |
| Fit | Matches the brief's managed Postgres; UI is ours | Best prebuilt UI; ~6x cost per user above free | Strongest enterprise SSO; highest cost |

**Verified (Supabase docs):** MAU quotas and overage rate; asymmetric signing keys (RS256 default, ES256 optional)
with public keys at `https://<project-ref>.supabase.co/auth/v1/.well-known/jwks.json`, so verification is local;
the endpoint returns no keys while a project still uses the legacy HS256 secret, so asymmetric keys must be turned on.
Free projects pause after a week idle, so launch needs Pro.

**Not verified:** Clerk and Auth0 figures come from third-party summaries that disagree in places (Clerk's billing
unit, Auth0 Professional price); neither vendor's own pricing page was read. Supabase CLI local ES256 support has an
open issue (supabase/cli#4488); tests will use locally generated keys and a fake JWKS, not the CLI.

**Not chosen:** self-hosted Keycloak / Ory (no per-user fee, but another service to run and secure).

Sources: supabase.com/docs/guides/platform/manage-your-usage/monthly-active-users,
supabase.com/docs/guides/auth/signing-keys, supabase.com/docs/guides/auth/jwts, casdoor.com/blog/auth0-pricing,
isuptime.com/blog/clerk-pricing-2026, idsync.com/guides/clerk-pricing, idsync.com/guides/auth0-pricing.

**Built (M-Prod part 2, 2026-12-02).** Owner choices: Google + email/password with "forgot password"; the login box
takes an email or a username; invite-only (`AUTH_SIGNUP_OPEN` false, emails in the `invites` table, admin API).
- Dependencies: `pyjwt[crypto]` 2.15.1 (MIT; `cryptography` was already locked). `PyJWKClient` caches the key set
  300 s and refetches once for an unknown `kid` (30 s cooldown), read from its signature in the installed package.
  `@supabase/supabase-js` 2.120.0 (MIT; all 7 `@supabase/*` packages MIT; `npm audit --omit=dev`: 0 issues), loaded
  as a separate 230 kB chunk only when the server reports Supabase mode.
- Checks on every token: `alg` RS256/ES256 only (HS256 and `none` refused), signature via JWKS, `iss`
  `https://<ref>.supabase.co/auth/v1` (Supabase JWT claims reference), `aud` authenticated, `exp` (30 s leeway),
  `role` authenticated, an email present. `sub` is the owner id.
- Media: `<img>`, `<audio>`, `<video>` and pdf.js can't send headers, so `POST /api/auth/session` copies the token into
  an httpOnly, Secure, SameSite=Lax cookie on path `/api` that expires with it. The cookie is accepted only on GET and
  HEAD; every write needs the bearer header, so a cross-site request can't act as the user.
- Username sign-in: the server maps username to email and calls Supabase `POST /auth/v1/token?grant_type=password`;
  the browser never sees the email. Password reset: `POST /auth/v1/recover` with `redirect_to` as a query parameter
  (confirmed in auth-js `lib/fetch.js`); always answers 204. Email sign-in, Google, sign-up and token refresh go from
  the browser to Supabase directly.
- Deployment requirements (not testable here, no Supabase project): turn on asymmetric JWT signing keys; keep
  "Confirm email" on (an unconfirmed address must never get a session, or anyone could claim an invited email);
  add `APP_URL` to the redirect allow-list; configure the Google provider; use custom SMTP (the built-in sender is
  heavily rate-limited); serve `/api` from the same site as the web app so the cookie stays first-party.
- Limits: Supabase limits `/token` per IP (default 150 per 5 min). Username sign-ins all come from the API's address,
  so they share that budget; part 6 adds EveryDoc's own per-IP limit in front. Removing an invite stops new sign-ins
  only; disabling an existing account is part 7 (deletion).
- Invite emails (owner request, 2026-12-02): `POST /api/admin/invites` puts the email on the list and, with
  `SUPABASE_SECRET_KEY` set (server only, `.env`), calls Supabase `POST /auth/v1/invite` with `redirect_to=APP_URL`,
  the secret key in both `apikey` and `Authorization: Bearer` (as auth-js `GoTrueAdminApi.inviteUserByEmail` sends
  it). An email that already has a Supabase account is not re-invited. The link opens "Finish your account"
  (username + password) because the page reads `type=invite` from the URL before Supabase consumes it. Not yet run
  against the live project. Supabase's dashboard "Invite user" button skips EveryDoc's list; use the admin API.
- Failed email links (`#error_code=otp_expired`) and any session-start error are now shown on the sign-in screen.
- Accounts keep a stable `users.id` (the owner_id) and store the Supabase id in `users.auth_sub` (migration 0009).
  Found live: deleting a Supabase user and signing in again (Google) gives a new `sub` for the same email, which
  first returned 409. A verified email under a new `sub` now re-links to the same account and its documents. This
  relies on "Confirm email" staying on (unconfirmed emails never get a session).

## D24. Cloudflare R2 file storage (M-Prod part 4) — added 2026-12-03

**Problem.** The Drive store (D17) holds every file in one Google account behind a local consent flow; a hosted,
multi-user service needs a private bucket the server reaches with its own credentials.

**Choice: R2 through its S3 API over `httpx` (already a dependency), SigV4 signed in `backend/storage/r2.py`; no new
dependency.** The store needs four calls: HeadObject, GetObject (with `Range`), PutObject, DeleteObject. Not chosen:
`boto3` (Apache-2.0, synchronous: a thread per call in our async API/worker) and `aioboto3`/`aiobotocore`
(Apache-2.0, pins exact `botocore` versions). `STORAGE_BACKEND` = `gdrive` (default, local dev) or `r2`.

**Facts used (Cloudflare docs, read 2026-12-03).** Endpoint `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`;
jurisdictional buckets only through `https://<ACCOUNT_ID>.<eu|fedramp|us>.r2.cloudflarestorage.com` (r2/api/s3/api,
r2/reference/data-location). Region `auto`; `us-east-1` and empty alias to it (r2/api/s3/api). PutObject with
conditional headers, GetObject with `Range`, HeadObject, DeleteObject implemented (r2/api/s3/api). Single upload up to
5 GiB, objects up to 5 TiB (r2/platform/limits). Access Key ID = API token id, Secret = SHA-256 of the token value,
permission "Object Read & Write" scoped to buckets (r2/api/tokens). Free monthly usage, from the owner's R2 dashboard
2026-12-03: 10 GB-month storage, 1M Class A and 10M Class B operations, Standard class only; then $0.015/GB-month,
$4.50 and $0.36 per million operations; no egress fees.

**Design.** Keys stay the SHA-256 of the bytes (same contract as Drive). Uploads are one streamed PutObject with
`x-amz-content-sha256` set to that hash (so the content is signed and checked), and `If-None-Match: *`; a `412`
(another upload of the same bytes won) counts as stored. Path-style URLs `/<bucket>/<key>`. No storage class header
(Standard, the free-tier class).

**Measured / verified.** SigV4: matches the AWS "GET Object" example signature
(`f0e8bdb8…bdb41`) and botocore's `S3SigV4Auth` on an R2 PutObject and an EU HeadObject (one-off `uvx --with
botocore`, not a project dependency). 11 unit tests against an in-process fake (`httpx.MockTransport`): dedupe,
signed-hash check, 412, limits before any call, ranged reads, delete, 503 retryable, bad credentials, key validation,
jurisdiction endpoint, missing settings. Backend suite 678 passed, 1 skipped. **Not verified:** any call against a
live R2 bucket (no bucket or token yet); that R2 checks `x-amz-content-sha256` (standard SigV4, not stated on R2's
page); path-style addressing (not stated); `206`/`Content-Range` from R2 (Range is listed, status not stated);
throughput and latency.

## D25. Managed Postgres host (M-Prod part 9) — added 2026-12-03, recommendation only

**What the code needs (from the repo).** Postgres 17 (compose image `pgvector/pgvector:0.8.7-pg17`); `pgvector` with
an HNSW index on 640-dim embeddings (`0001_initial_schema`); generated `tsvector` columns; procrastinate on the same
database, whose worker keeps one `LISTEN` connection (procrastinate docs: "Procrastinate will use one connection to
listen to server-side NOTIFY calls"; `--no-listen-notify` falls back to polling) and claims jobs with
`SELECT FOR UPDATE`; SQLAlchemy `pool_size=10` per process (`backend/core/db.py`, hard-coded). So: a direct or
session-mode connection (transaction poolers drop LISTEN/NOTIFY on Supabase, Neon and Railway per their docs), and
roughly 25 connections per API + worker pair.

**Hosts (official docs and pricing, read 2026-12-03).**
- **Supabase.** Free: 500 MB DB, Nano 0.5 GB RAM, 60 connections, paused after 1 week idle, no automatic backups.
  Pro from $25/month incl. $10 compute credit (Micro: 1 GB RAM, 60 direct / 200 pooler connections; Small: $15,
  2 GB, 90 / 400), 8 GB disk then $0.125/GB, 7 daily backups, PITR $100/month per 7 days, spend cap on by default, no
  idle pause. Direct connection is IPv6 unless the IPv4 add-on (Pro, price not read); the shared pooler's session
  mode (port 5432) is IPv4 on all plans and keeps LISTEN/NOTIFY. pgvector available; its version, HNSW support
  statement, default Postgres version and region list were not found on the pages read.
- **Neon.** Postgres 14–19 (18 default); pgvector with HNSW on every plan. Pooler is PgBouncer transaction mode (no
  LISTEN/NOTIFY); direct 0.25 CU = 112 connections. Free: 1 GB/project, 100 CU-hours, scale to zero after 5 min
  (cannot be disabled; session state such as listeners is lost on suspend). Launch: $0.106/CU-hour, $0.35/GB-month,
  restore window up to 7 days, scale to zero can be disabled. No India region (closest Singapore).
- **DigitalOcean.** Postgres 15–18; pgvector. Cheapest 1 GiB / 1 vCPU $15.15/month + $0.215/GiB (10 GiB min), only 22
  backend connections; PITR 7 days; has Bangalore (BLR1).
- **Render.** Postgres 13–18; pgvector. $6 plan is 256 MB RAM, 100 connections; PITR 3 days (Hobby) / 7 (Pro); no
  India region listed. Larger tiers not read.
- **Railway.** pgvector only as a marketplace template; metered RAM $10/GB-month; versions and regions not stated.

**Recommendation: Supabase Pro, Small compute (~$30/month: $25 plan + $5 above the Micro credit).** Reasons: Supabase
already holds Auth (one vendor, one project); 90 direct connections fit two API + worker pairs; daily backups and a
spend cap are included; no idle pause. Connect the API and worker through the session pooler (IPv4) or direct with
IPv6. Staging: Neon Free or Supabase Free (both lack the backups production needs). DigitalOcean is the pick if India
data residency is required (Bangalore) and pool sizes are lowered to fit 22 connections.

**Code changes needed for any host (not built):** pool size from config instead of the hard-coded 10; TLS in
`DATABASE_URL` (`sslmode=require`); run migrations on the direct/session connection.
**Not verified:** Supabase's pgvector version (HNSW needs 0.5+), Postgres version, Mumbai region and IPv4 add-on price;
procrastinate behind any pooler; latency between the chosen container host and the database region.

---

## D26. OpenTelemetry traces (M-Prod part 8) — added 2026-12-03

**Need.** Brief §9: tracing behind `backend/observability/` so it "can be swapped or supplemented (OpenTelemetry)
later without touching business logic"; M-Prod lists Sentry/OpenTelemetry. LangSmith covers LLM quality; OTel gives
vendor-neutral request/job traces any backend can read (Grafana Tempo, Honeycomb, Jaeger, Sentry's OTLP intake).

**Packages (PyPI JSON, read 2026-12-03; all Apache-2.0).** `opentelemetry-sdk` 1.45.3 (pins `opentelemetry-api`
1.45.3, already installed transitively at 1.45.2, and `opentelemetry-semantic-conventions` 0.66b3);
`opentelemetry-exporter-otlp-proto-http` 1.45.3 (adds `opentelemetry-proto`, `googleapis-common-protos`,
`requests`). Chosen over the gRPC exporter: no `grpcio` wheel, and OTLP/HTTP is what hosted backends accept.
Verified in installed source: `OTLPSpanExporter(endpoint=...)` takes the full signal URL (the `/v1/traces` suffix is
only added when the endpoint comes from `OTEL_EXPORTER_OTLP_ENDPOINT`), so our code adds it;
`opentelemetry.util.re.parse_env_headers` parses the standard header string.

**Not used: `opentelemetry-instrumentation-fastapi` / `-httpx` / `-sqlalchemy`.** They are 0.x beta releases, and
the ASGI one records the raw URL path and query; share tokens and document ids live in our paths. Our own ~30-line
middleware records only the route template, method, status and request id. HTTP client and DB spans are not built.

**Selection.** `backend/observability/otel.py`: `setup_otel` per process (`everydoc-api`, `everydoc-worker`), batch span
processor (export in a background thread; failures are logged by the SDK and never reach a request), parent-based
ratio sampler, W3C `traceparent` continued from incoming requests. `@traced` opens a span for every step it already
wraps; attributes are the step's declared scalar inputs and `trace_metadata`, never `Content` (regardless of
`TRACE_CONTENT`), and failures record the exception type only. Log lines inside a span get `trace_id`/`span_id`.
Verified: unit tests with the SDK's in-memory exporter (`backend/tests/test_otel.py`) and one export to a local fake
OTLP/HTTP receiver that decoded the protobuf (path, auth header, resource, attributes, no content).
**Not verified:** any real tracing backend; overhead under load (part 10); OTel metrics (not built).

Sources: installed package source (`.venv`), <https://pypi.org/pypi/opentelemetry-sdk/json>,
<https://pypi.org/pypi/opentelemetry-exporter-otlp-proto-http/json>. Official OTel docs pages were not read this session.

---

## D28. Upload screening: local NSFW image classifier — added 2026-12-04

**Need.** Owner decision (2026-12-04): every upload is screened for explicit content as its first step, under the
hood. A refused file is not kept, and the user sees one dialog. Must run on CPU within the 8 GB M2 budget, without
AGPL code (hosted service) and without sending files to a new vendor.

**Chosen.** `Falconsai/nsfw_image_detection` (ViT-base patch16-224, two labels `normal`/`nsfw`, Apache-2.0), as the
int8 ONNX conversion `onnx-community/nsfw_image_detection-ONNX` (`onnx/model_int8.onnx`, 87,333,629 bytes, revision
`1ceb3c7f…`, SHA-256 `bdc94149…`; the conversion repo states no licence of its own, base model Apache-2.0). Runs on
the existing `onnxruntime` + `pillow`: no new dependency. Fetched on first use into the models folder by the
existing checksummed `transcription.models.ensure`.

**Measured (M2, CPU, 2026-12-04).** About 42–46 ms per image, batch or single. First call with load ~400 ms. Benign
synthetic images scored 0.0004–0.0206: a text page, a bar chart, a flat skin-tone square, noise, a gradient, a scanned
invoice page, and a photo-like shape. That is far under the 0.85 threshold (`MODERATION_THRESHOLD`).

**Published, not verified here.** The model card reports eval accuracy 0.980 on a held-out split of its own
proprietary ~80k-image set (fp32). There is no independent benchmark. int8 vs fp32 agreement was not checked.
Detection of real explicit images was not tested locally: no such fixtures are kept, by design. False-positive and
false-negative rates on real uploads are unknown. Calibrate the threshold on an owner-approved eval set before launch.

**Rejected.** NudeNet: secondary sources list AGPL-3.0 (not confirmed on its repo), which the hosted path forbids. An
informal thesis also reports up to 17.9% false positives. Hosted APIs (Rekognition, Cloud Vision SafeSearch, Hive)
add cost and send every picture to another vendor. They stay an option if the local model proves too weak.

**Coverage built.** Images: every frame read, plus up to 16 later frames of an animation. PDFs: the largest images per page, plus a page render when an image is
too large or can't be decoded alone (scans included). DOCX/PPTX/XLSX: raster parts under `*/media/`. Video: every
kept frame (1 fps scene sampling), past the scene cap too. At most `MODERATION_MAX_PICTURES` (32) samples per file,
spread evenly. Measured on the M2 (8 GB): ~0.13 s per picture, linear, no gain from batching or 4 threads; 300 samples
made image-heavy uploads wait ~40 s before indexing, 32 keeps it under ~4 s.

**Not covered.** Text content (explicit or harmful writing), audio, vector pictures (EMF/WMF/SVG), files embedded
inside Office files, and files that fail extraction before screening (except images-only Office files, which are
screened). CSAM hash
matching (PhotoDNA / Cloudflare CSAM Scanning Tool) is also not covered: it needs vendor sign-up and a legal
reporting process, an owner decision.

Sources: <https://huggingface.co/Falconsai/nsfw_image_detection>,
<https://huggingface.co/onnx-community/nsfw_image_detection-ONNX>, the repos' `config.json` /
`preprocessor_config.json`, <https://dev.to/aiengine/nsfw-detection-api-vs-nudenet-for-content-moderation-3n82>,
<https://norma.ncirl.ie/7961/1/rohitprasannakumar.pdf>.

---

## D29. LaTeX in answers: KaTeX — added 2026-12-04

**Need.** Answers about papers must show equations as typeset math. Model output is untrusted, so the renderer must
not run links or HTML from it, and the page must not slow down for answers without math.

**Chosen.** KaTeX 0.19.1 (npm, MIT, published 2026-10-23; its only runtime dependency, `commander`, is for the CLI).
`renderToString` with `trust: false`, `throwOnError: false`, `strict: 'ignore'`. The JS and CSS load lazily on the
first answer with math: Vite emits a separate `katex` chunk of 262 KB plus 30 KB CSS and fonts, and the main bundle
does not grow beyond the call site. A test confirmed that `\href{javascript:…}` renders as an error, never as a link.
The live site serves the KaTeX fonts as `font/woff2` and the CSS as `text/css` (checked 2026-12-04).

**Rejected.** MathJax 3: Apache-2.0 and broader TeX coverage, but larger and slower for many small inline spans.
markdown-it plugins: the answer view uses its own offset-keeping parser (citations, retractions, word reveal), so
math is parsed there.

**Model side (measured with live Gemini, 2026-12-04, `main.pdf`).** Answer text was correctly double-escaped, but
quotes held single-escaped `\begin` and `\text`, which JSON decodes to backspace and tab. Those quotes would fail to
match the block. `answering/tex.py` restores control characters, and `\n` before known command names, before
streaming and validation. The model sometimes omits `\[ \]` around `\begin{aligned}`, so a bare environment is also
displayed.

**Limits.** Exact equations depend on the PDF: this arXiv file carries LaTeX source in its text layer, so the model
copies it. Most PDFs give flattened glyphs, and there the model rebuilds the math from only the symbols present. That
rebuild is not guaranteed to be exact. Quotes in citation cards stay raw text. A `|` inside math breaks a table cell.

## D30. Retrieval: exact per-version vector search, budget-filled hybrid — added 2026-12-04
**Change.** (1) Drop the global HNSW index on `chunks.embedding` (migration 0017). (2) Replace the fixed top-8
chunks with "RRF hits best first until the token budget is full". (3) `FULL_CONTEXT_TOKEN_BUDGET` default 120k → 30k.

**Evidence.** pgvector applies `WHERE` filters after an approximate index scan, which visits about `hnsw.ef_search`
(default 40) candidates (pgvector README, "Filtering"). Every vector query here filters to one document version, so
with many documents that scan can return few or none of that version's chunks. Without the index, Postgres uses
`ix_chunks_version_id` and ranks that version's chunks exactly (a few thousand 640-dim vectors per document).
No other query orders by embedding (`grep cosine_distance`). The fixed top 8 sent about 4k tokens for any document
over the budget, while documents under it were sent whole: a cliff at the budget.

**Not verified.** `EXPLAIN ANALYZE` on production-size data; answer quality at 30k vs 120k (M2 eval set still
blocked). The budget stays config, so it can be raised without code changes.

## D31. Live dictation on Parakeet (no new dependency) — added 2026-12-04
**Choice.** Parakeet TDT 0.6B v2 (already used for audio files, D20) through sherpa-onnx's offline recogniser, made
live by re-decoding the phrase being spoken; Silero VAD (also already used) seals phrases at pauses.

**Why not a streaming model.** sherpa-onnx runs Parakeet only offline. Moonshine v2 streaming (`moonshine-voice`,
alpha) and sherpa-onnx's Nemotron streaming 0.6B are true streaming but not downloaded; the owner chose Parakeet
(2026-12-04) for its measured accuracy (3.8% clean WER here vs 11.4% for Moonshine base, D20). The engine sits behind
`LiveDictation`, so a streaming model can replace it without touching the socket or the UI.

**Measured (M2, 2 threads, macOS TTS speech fed at real time).** Decode ≈ 70 ms per second of audio (1 s 93 ms,
4 s 290 ms, 6.8 s 473 ms); load 3.2 s; RSS 0.9 GB. Text trails speech by 0.1–0.5 s; final whole-clip decode
0.5–0.7 s for 6–7 s clips. Two dictations at once: same lag, correct text for both.

**Cost.** Re-decoding costs ≈ 0.7 core per person while they speak, so one 4-core box serves about 5 at once
(`DICTATION_CONCURRENCY` queues the rest). Scale out by moving `/api/dictation` to its own service, or swap in a
streaming model if CPU per person becomes the limit.

**Not verified.** Real microphones, accents and noisy rooms; browsers other than Chromium (AudioWorklet resampling
was written for any input rate but not run on Safari/Firefox).


## D32. Postgres Row Level Security as the second isolation layer (no new dependency) — added 2026-12-04
**Choice.** RLS policies (migration 0018) on every owner-held table, `ENABLE` + `FORCE`. Every app transaction sets,
in one statement, `role = everydoc_app` (NOLOGIN, NOBYPASSRLS) and `everydoc.owner_id` / `everydoc.workspace_id`
(or `everydoc.scope = 'system'`) with `set_config(..., true)`, so all of it ends with the transaction and pooled
connections never carry a scope over. A session with no scope sees no rows (fail closed). `invites` has no owner and
no RLS.

**Why.** App-level `WHERE owner_id` alone fails open: one forgotten filter leaks another owner's rows. With RLS, a
mutation test that drops the owner filter from `api/documents.py:_load` still returns 404 to an intruder.

**Why switch role.** Superusers bypass RLS, even `FORCE`d, and the local Docker login role is a superuser. Running
each transaction as a non-superuser role makes the policies apply to every login role. PostgREST sets the role the
same way (`set_config('role', ..., true)`). `test_isolation.py` checks `current_user` is `everydoc_app` inside a
scoped session.

**Measured (M2, local Docker Postgres 17, 500 transactions each).** Plain 2.4–2.8 ms per transaction vs scoped
2.7–2.9 ms. That is about 0.1–0.3 ms per transaction for the extra `set_config` round trip.

**Cross-owner paths** use `system_session()`, allowed only in the modules listed in `test_isolation.py:SYSTEM_SCOPE`
(auth lookup, public share tokens, admin, shared-storage reference count, the worker's first lookup, the trace
sequence). The worker switches to the version owner's scope before it reads or writes anything.

**Not verified.** That the production Postgres lets the migration user `CREATE ROLE` and `GRANT everydoc_app TO
CURRENT_USER` (managed hosts differ; Supabase not tried). If it doesn't, create the role once as an admin before
`alembic upgrade head`. Not measured: `EXPLAIN` of policy predicates on production-size data. The policies compare
against `current_setting`, which is stable, so the existing `owner_id` indexes should still be usable.

## D33. Rate limits in Postgres, transactional email on Resend (no new Python dependency) — added 2026-12-04
**Rate limits (M-Prod part 6).** Fixed windows in an `UNLOGGED` Postgres table (`rate_limits`, migration 0019), one
upsert per limited request: `INSERT … ON CONFLICT DO UPDATE SET hits = hits + 1 RETURNING hits`. Keys are SHA-256
of `name:subject`, truncated to 16 bytes; no owner id or IP is stored. Limits are named in `RATE_LIMITS` (config.json
LIMITS), per signed-in owner or per visitor IP.
- *Why not in memory* (the old `security/ratelimit.py`): each process kept its own count. Behind nginx every visitor
  also shared nginx's IP. *Why not Redis*: a new service for the same job. SUBSCRIPTION.md §5 already put counters in
  Postgres.
- `UNLOGGED` skips WAL. A crash forgets recent counts, which is fine for burst limits. The daily job sweeps windows
  older than 2 days.
- The visitor IP comes only from `CLIENT_IP_HEADER`, a header our proxy overwrites (nginx `X-Real-IP $remote_addr`,
  or `CF-Connecting-IP` behind Cloudflare Tunnel). Without it, the socket peer is used. A test checks that a
  client-sent header changes nothing when none is configured.
- Not measured: the upsert's cost under load (part 10). Expect about one round trip per limited request, like the
  D32 scope query.

**Email.** Resend's HTTP API called with httpx, which is already a dependency. Sources read 2026-12-04:
`resend.com/docs/api-reference/emails/send-email.md` and `/introduction.md`:
- `POST https://api.resend.com/emails` with `Authorization: Bearer`; body `from`, `to` (string or array, max 50),
  `subject`, `html`, `text`; 200 returns `{"id"}`.
- `Idempotency-Key` header: up to 256 characters, kept 24 h. We use one key per message, e.g.
  `retention-warning/<owner>/<date>`, so a retried job never sends twice.
- A `User-Agent` header is required (otherwise 403). The default rate limit is 10 requests per second per team.
- Free plan: 3,000 emails a month, 100 a day, according to third-party pricing pages that agree with each other. The
  official pricing page was only partly read, so re-check it before launch.

*Why not Amazon SES*: its free tier ended for new customers on 2026-07-21 (AWS announcement), and it needs an AWS
account and SigV4. *Why not Supabase*: it only sends auth emails. With no key, `send` skips and logs only the kind
of message.

**Supabase identity deletion** for account purge: `DELETE {SUPABASE_URL}/auth/v1/admin/users/{id}` with the secret
key, body `{"should_soft_delete": false}`. This is auth-js `GoTrueAdminApi.deleteUser`, read from source 2026-12-04.
A 404 means already gone.

**Not verified.** A live Resend send (needs an account, a key and a verified everydocai.com domain). Deleting a real
Supabase user. Delivery and spam placement of the emails.

## D34. Malware scan with ClamAV clamd over TCP (no new Python dependency) — added 2026-12-04
**Choice.** Each upload is streamed to `clamd` with the INSTREAM command before any parser reads it
(`backend/moderation/malware.py`, about 90 lines on asyncio streams). The daemon is the official Cisco Talos image
`clamav/clamav-debian:1.5`, a compose service in the `full` and `scan` profiles.
- *Licence*: ClamAV is GPL-2.0. It runs unmodified as a separate service and we speak to it over a socket, so no GPL
  code is linked into ours. The hosted-path rule (no AGPL/SSPL) is met.
- *Why our own client*: the PyPI clients (`clamd`, `pyclamd`) are old, synchronous and unmaintained. The protocol
  fits in a few lines.
- *Why not a cloud scanner* (VirusTotal and similar): it would send users' private files to a third party. Our
  promise is that files leave only for the model calls the user asked for.

**Protocol, verified 2026-12-04** (docs.clamav.net/manual/Usage/ClamdProtocol.html and the clamd man page):
- `zINSTREAM\0`, then chunks, each "a 4-byte unsigned length in network byte order" followed by the data. End
  "with a zero-length chunk: `00 00 00 00`".
- Replies use the same terminator (NUL): `stream: OK` or `stream: <name> FOUND`. Over `StreamMaxLength` clamd replies
  `INSTREAM size limit exceeded` and closes the connection.
- "clamd does not currently protect or authenticate traffic coming over the TCP socket": the port is published on
  127.0.0.1 only, and otherwise stays on the compose network.

**Image, verified 2026-12-04.**
- Docker Hub tag lists: `clamav/clamav:1.5` is amd64 only. `clamav/clamav-debian:1.5` has amd64, arm64 and ppc64le.
  That covers the M2 and an Oracle Ampere demo host.
- Its Dockerfile and entrypoint (github.com/Cisco-Talos/clamav-docker, `clamav/1.5/debian`) set `TCPSocket 3310` and
  write any `CLAMD_CONF_<Option>` env var into clamd.conf. It also runs freshclam, which checks for new signatures
  once a day (`FRESHCLAM_CHECKS`), and has `HEALTHCHECK --start-period=6m`. The `1.5` tag ships with signatures
  preloaded.
- RAM, from Cisco's Docker docs (figures dated 2020): "upwards of 1.2 GiB" to load signatures, doubled briefly
  during a reload. Minimum 3 GiB, preferred 4 GiB per container. We set `ConcurrentDatabaseReload no`, which keeps
  RAM at a single copy: scans wait during the reload and the worker retries.

**Configuration** (compose env; defaults from clamd.conf.sample, main branch):
- `StreamMaxLength` and `MaxFileSize` are both 520M (defaults 100M). `CLAMD_STREAM_MAX_MB=520` must match, and a
  settings check refuses a value below the largest upload (video, 500 MB).
- `MaxScanSize 1500M` (default 400M) applies to the data inside archives.
- `AlertExceedsMax yes`: a file over a limit gets `Heuristics.Limits.Exceeded…`. The docs don't say what clamd
  returns for an oversized file without this option (the clamscan docs say "skipped and assumed clean"). So we
  turn it on and refuse such a file (`scan_incomplete`), never pass it. That covers zip bombs and deep nesting.
  Over 2 GB clamd can't scan at all; uploads stop at 500 MB.

**Behaviour.**
- Clean: the file is read. FOUND: `malware_found`. Over a limit: `scan_incomplete`. Both refusals keep nothing,
  like moderation refusals: the original is deleted, the names are blanked, and an audit row records only the
  reason. The open conversation shows the dialog.
- Unreachable, timeout (`CLAMD_TIMEOUT_S`, 300 s) or an `… ERROR` reply: `TransientError`, retried 4 times with
  waits of 5 s, 25 s, ~2 min and ~10 min. On the last attempt the version fails with `unavailable` and the quota is
  given back. A file is never skipped.
- Reuse of an identical earlier upload only matches a version built while scanning was on (`reuse.stamp`).
- Shared document links serve only `ready` versions.

**Measured 2026-12-04** (ClamAV 1.5.5, signatures 28197, arm64 Docker on the M2, 3.8 GiB VM):
- Ready (PONG) about 30 s after start; about 1.0 GiB RAM.
- EICAR → `malware_found`, bare (0.64 s) and zipped (0.01 s). Clean text 0.03 s.
- A random 200 MB file: clean in 7.3 s. attention.pdf (2.2 MB): 10.3 s on its first scan, then 0.06–0.29 s.
- 243 backend tests (API, moderation, PPTX, XLSX, video, shares) passed with CLAMD_ADDRESS pointing at it.

**Not verified.** Scan time for a real 500 MB video, large real-world Office files hitting
`Heuristics.Limits.Exceeded`, RAM during a daily reload.

## D35. Sentry error reports (sentry-sdk 3.0.2, @sentry/browser 11.23.0) and the redaction policy — added 2026-12-04
**Need.** M-Prod part 8: Sentry for errors, and a LangSmith redaction policy (brief §9: "Production use requires a
redaction policy"). The policy is `docs/OBSERVABILITY.md`.

**Packages.** Read 2026-12-04 from the PyPI JSON and the npm registry.
- `sentry-sdk` 3.0.2: MIT. Requires certifi and urllib3, both already present through other packages.
- `@sentry/browser` 11.23.0: MIT. Brings `@sentry/core`, `browser-utils`, `replay`, `feedback` and `conventions`.
  We import only `init` and three integrations.
- No AGPL or SSPL licence in the hosted path.

**Python SDK 3.x, read from the installed source and the 2.x→3.x migration guide.**
- `send_default_pii`, `include_local_variables` and `include_source_context` are gone. The `data_collection` option
  replaces them, and its defaults are "more permissive than `send_default_pii=False`" (frame variables are collected
  unless turned off).
- `_AUTO_ENABLING_INTEGRATIONS` includes `google_genai` (gen_ai inputs and outputs, our prompts), `httpx`,
  `sqlalchemy` and `huggingface_hub`.
- So we set `default_integrations=False` and `auto_enabling_integrations=False`. We add back only Logging (events at
  ERROR, breadcrumbs from INFO, no Sentry Logs), Asyncio (`task_spans=False`), Threading, Excepthook, Dedupe and
  Atexit. Everything in `data_collection` is set to off, including `stack_frame_variables` and
  `frame_context_lines: 0`.
- `before_send` blanks exception values. It keeps our own log name and extras, and keeps only "log error" for other
  libraries' logs. It drops request and user data and adds the request id.
- `before_breadcrumb` keeps only `backend.*` loggers. uvicorn's access log, for example, holds share tokens in its
  paths.
- No performance tracing (`traces_sample_rate=None`): traces stay in OpenTelemetry (D26).
- A crashed request is logged inside the request-id middleware (`unhandled_error`), so the event and the logs share
  one request id. Dedupe drops uvicorn's second report of the same exception.

**Browser SDK, read from the installed types and docs.sentry.io options/integrations.**
- `defaultIntegrations: false` ("no default integrations are added"), then `globalHandlersIntegration`,
  `linkedErrorsIntegration` and `dedupeIntegration`. This leaves out httpContext (page URL and user agent) and
  breadcrumbs (console, DOM, fetch URLs).
- `beforeSend` scrubs as on the backend, with the page path tokenised. `beforeBreadcrumb` returns null.
- Loaded with a dynamic import only when `VITE_SENTRY_DSN` is set. Measured: with no DSN, the build contains no
  Sentry code. With one, a lazy chunk of 93 KB (32 KB gzip). A namespace import was 441 KB (149 KB gzip), because it
  pulls in replay and feedback.

**Vendor facts for the policy** (docs read 2026-12-04):
- LangSmith retention: 14 days base, 180 extended (cloud). Datasets are kept forever. There is a delete API for
  runs.
- Sentry: 30–90 day lookback by plan. US or EU storage, fixed at org creation. Server-side scrubbing on by default.
  Single events can't be deleted, only whole issues.

**Live check 2026-12-04.** Org `everydoc-ai`, projects `everydoc-server` (python-fastapi) and `everydoc-frontend`
(javascript-react), created with the Sentry CLI 4.0.1.
- The running API was given a temporary route that raised `SentryTestError("CONFIDENTIAL-MARKER … /s/tok_…")`. It
  arrived as one issue (`EVERYDOC-SERVER-1`; Dedupe dropped uvicorn's copy). The exception value was empty, and the
  frames included the throwing function, with no vars or context. Tags: `request_id`, `role=api`, `environment`.
  The marker and token appeared nowhere in the stored event.
- A frontend event through the real SDK and `scrub` (`EVERYDOC-FRONTEND-2`) had an empty value and `page=/s/:token`.
- Found live: Sentry derived a city from the connecting IP even with "Prevent storing IP addresses" on. Its docs
  say: "Geographic information is extracted from the user's IP address. This occurs even if the setting to stop
  storing IP addresses is turned on." Fixed in three ways:
  - both scrubs send `user: {ip_address: null}` ("If you set `ip_address: null`, the IP address won't be inferred");
  - the browser SDK has `dataCollection.userInfo: false`;
  - both projects have the Advanced Data Scrubbing rule `$user.geo.**` → remove, plus `scrubIPAddresses`.
  Re-checked: `geo: {}` on both.
- Bug found and fixed: the role tag was set on the init-time scope, so request events lacked it. It is now on the
  global scope.

**Not verified.**
- LangSmith's EU endpoint.
- React render errors reaching the global handler in a real browser: Playwright has no browser here and Chrome isn't
  installed.
- Readable production browser stack traces. Source maps aren't uploaded, which would need `@sentry/vite-plugin`
  and a build-time auth token.

## D36. Deploy: one-host compose behind Cloudflare Tunnel, pg_dump backups to R2 (no new Python dependency) — added 2026-12-05
**Choice.** `docker-compose.prod.yml` runs the whole stack on one host (the owner's demo target: Oracle Ampere A1 plus
Cloudflare Tunnel, decided 2026-12-03). The host publishes no port: `cloudflared` (image
`cloudflare/cloudflared:2026.12.0`) connects outwards, and the tunnel's public hostname points at `web:80`. Backups
are `pg_dump --format=custom`, run by the worker each day (a procrastinate periodic task, like maintenance). Each
dump is uploaded to a separate R2 bucket by `backend/backup/store.py`, which reuses the SigV4 signer from D24 for
PUT, ListObjectsV2, GET and DELETE. New in the image: Debian's `postgresql-client` (PostgreSQL licence) for
`pg_dump` and `pg_restore`. With `APP_ENV=production`, `backend/core/prod_checks.py` stops migrate, api and worker on
dev defaults.

**Why.**
- *Postgres in the stack, not managed:* the brief names managed Postgres, but the owner chose a free demo host, and
  the app needs pgvector and a role switch (D32) that managed hosts may restrict. `DATABASE_URL` can point at a
  managed server later with no code change.
- *Backups:* `pg_dump` beats volume snapshots because it is consistent while the app writes, portable across
  hosts and Postgres minor versions, and restorable table by table.
- *A separate bucket with its own token:* a leaked app token can't delete backups, unless the operator leaves the
  `BACKUP_R2_*` keys empty and reuses it.
- *No boto3:* one dump a day is a single PutObject (R2 takes up to 5 GiB per request, per D24), so the existing
  signer is enough.
- *The worker, not cron:* there is no extra container or host crontab, and a failure logs `backup_failed` to
  Sentry.
- *Tunnel:* free TLS, no inbound firewall rule, and `CF-Connecting-IP` is set by Cloudflare's edge, so it is safe
  for `CLIENT_IP_HEADER` because the tunnel is the only way in.

**Checked 2026-12-05.**
- `python:3.13-slim` is Debian 13.8, and its `postgresql-client` is 17.12, matching the server's major version.
- A real round trip with the built image: the dev database was dumped (2.1 MB) and restored into a fresh database.
  Row counts, 16 forced RLS policies, `everydoc_app` grants and pgvector 0.8.7 were the same, and an unscoped
  transaction still saw 0 rows. A restore onto an existing schema was refused without `--clean`, and replaced it
  with `--clean`.
- `test_backup.py` passed in the image, the real round trip included (8/8).
- `docker compose config` resolves the prod file. A missing `IMAGE_TAG`, `POSTGRES_PASSWORD` or `TUNNEL_TOKEN`
  stops it with a message.
- Migrate in the image with `APP_ENV=production` and dev settings refused to start, listing 9 problems by setting
  name with no values.
- Found by the real run, not by the tests: `name` in a log `extra` is a reserved `LogRecord` key and crashed the
  backup log call. Renamed to `dump`, and the test now logs at INFO.

**Not verified.**
- Upload to a real R2 bucket (tested against an in-process S3 fake only).
- The prod stack started end to end on the Oracle host.
- The cloudflared tunnel with this compose file.
- Dumps over 5 GiB would need a multipart upload; they are refused with a clear error for now.
- Cloudflare's request-body cap is 100 MB on the Free and Pro plans (Workers limits page, read 2026-12-05). Tunnel
  traffic is proxied, so videos over 100 MB will very likely be refused at the edge. Not tried.
