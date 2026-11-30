# AnyDoc

Open a document, ask it questions, and click any answer to see the exact evidence highlighted in the original file.

**Status:** M1 (PDF), M3 (TXT, Markdown), M4 (DOCX), M5 (CSV), M6 (XLSX), M7 (JSON), M8 (XML), M9 (PPTX) and M10 (images + scanned PDFs, local OCR) built and tested; M2 waits for evaluation documents. Formats: PDF, `.txt`, `.md`, `.docx`, `.csv`/`.tsv`, `.xlsx`, `.json`/`.jsonc`, `.jsonl`/`.ndjson`, XML (`.xml .xsd .xsl .rss .atom .gpx .kml .plist`), `.pptx`, images (`.png .jpg .jpeg .webp .tif .tiff .gif .bmp .heic .heif`); scanned PDF pages are OCR'd locally (RapidOCR, CPU, no download). Pictures and handwriting/signatures the OCR can't read are described by the vision model (`VISION` in `backend/config.json`) and labelled as AI readings. PPTX slides are rendered by LibreOffice when it is installed (`brew install --cask libreoffice`; set `SOFFICE_PATH` if it isn't on `PATH`); without it, slides show in a simplified layout and everything stays searchable and citable. See `PROGRESS.md`.

## Run locally (default: Postgres in Docker, API + worker native)

Prerequisites: Docker Desktop running, `uv` ≥ 0.13, Python 3.13, Node 22.

```bash
cp .env.example .env                 # set GEMINI_API_KEY (empty => offline fake model)
docker compose up -d postgres
uv sync --all-extras
uv run python -m backend.migrate     # app schema + job-queue schema (idempotent)

# three terminals
uv run uvicorn backend.api.app:app --port 8000
uv run python -m backend.workers     # first start downloads the embedding model (~536 MB)
cd frontend/web && npm install && npm run dev   # http://localhost:5173
```

Configuration: secrets and machine-specific values (`GEMINI_API_KEY`, `GROQ_API_KEY`, `LANGSMITH_API_KEY`, `DATABASE_URL`, …) go in
`.env`; product settings live in `backend/config.json`. That includes `MODELS_ENABLED` (model →
`"low,medium*,high"`, where `*` marks the default thinking level), `LLM_ANSWER_MODEL` (the default model),
`WEB_SEARCH_ENABLED`, limits, tracing on/off, and `ENABLED_FEATURES` (uploads per format by name, e.g.
`"xml": false`; unlisted formats stay on, stored documents keep working). A key set in `.env` or the environment overrides `config.json`.
Restart the API and worker after editing.

Groq: set `GROQ_API_KEY` in `.env` and the model picker gets a Groq tab next to Gemini (`LLM_PROVIDER=groq` makes it
the default). Each request goes to the provider of the model picked. Groq models and their thinking levels come from
`GROQ_MODELS_ENABLED` in `config.json` (`"off*"` makes answering directly the default). Each Groq answer is one
JSON-mode call, so it appears at once rather than streamed. `GROQ_CONTEXT_TOKEN_BUDGET`
(default 4000) caps the document text per answer, because the free plan allows 7,000 input tokens a minute.

Web lookup (`WEB_SEARCH_ENABLED`): when the document can't answer, or the answer model asks for a search
(`web_query`), a web search tool runs the query and the picked model (Gemini or Groq) answers from the numbered hits,
quoting them; only segments whose quotes are found in their sources are kept. It appears under the document answer
as "From the web", with source links, and is never mixed into document citations. Engine (`WEB_SEARCH_PROVIDER`):
`auto` uses Tavily when `TAVILY_API_KEY` is set (free plan: 1,000 searches a month, no card), otherwise keyless
`ddgs` (DuckDuckGo and other engines; free but often throttled). The search query goes to the engine and the hits'
text to the model; document text is never sent to the engine.

The worker uses the Apple GPU (MPS, bf16) when run natively. Startup fails loudly if a configured Gemini or Groq model does not exist or the key is invalid; an overloaded model (HTTP 503) only logs a warning.

## Run everything in Docker

```bash
docker compose --profile full up --build     # http://localhost:8080
```

Containers cannot use the Apple GPU, so embeddings run on CPU there (about 15× slower; see `docs/TECHNOLOGY_EVALUATION.md`).

## Tests

```bash
uv run pytest                                  # backend (needs the postgres container)
uv run ruff check backend && uv run mypy backend --exclude backend/tests
cd frontend/web && npx vitest run && npx tsc -b && npx eslint src
# end-to-end against a running stack, using any installed Chromium-based browser:
BROWSER="/Applications/Brave Browser.app/Contents/MacOS/Brave Browser" node e2e/smoke.mjs "" /tmp
```

## Evaluation

```bash
uv run python -m eval.runners.run_eval eval/datasets/attention_synthetic.jsonl
```

Results land in `eval/results/`. The bundled set is synthetic (agent-written on a public paper); real targets wait for the owner's documents (`docs/EVAL_TARGETS.md`).

## Docs
`MISSION.md` · `ARCHITECTURE.md` · `docs/TECHNOLOGY_EVALUATION.md` · `docs/DESIGN.md` · `docs/adr/` · `PROGRESS.md`

## Privacy
Traces sent to LangSmith hide document text and questions by default (`TRACE_CONTENT=true` opts in, dev test documents only). Embeddings run locally; only the blocks used to answer a question are sent to the LLM provider. Do not use a Gemini free-tier key with private documents: Google may use free-tier content to improve its products. With Groq, enable Zero Data Retention.
