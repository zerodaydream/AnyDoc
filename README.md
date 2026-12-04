# EveryDoc

Open a document, ask it questions, and click any answer to see the exact evidence highlighted in the original file.

**Status:** M1 (PDF), M3 (TXT, Markdown), M4 (DOCX), M5 (CSV), M6 (XLSX), M7 (JSON), M8 (XML), M9 (PPTX), M10 (images + scanned PDFs, local OCR), M11 (audio, local speech recognition + speaker labels) and M12 (video: speech + on-screen text) built and tested; M2 waits for evaluation documents. Formats: PDF, `.txt`, `.md`, `.docx`, `.csv`/`.tsv`, `.xlsx`, `.json`/`.jsonc`, `.jsonl`/`.ndjson`, XML (`.xml .xsd .xsl .rss .atom .gpx .kml .plist`), `.pptx`, images (`.png .jpg .jpeg .webp .tif .tiff .gif .bmp .heic .heif`), audio (`.mp3 .wav .m4a .flac .ogg .opus .webm`, English, up to 60 min); video (`.mp4 .mov .m4v .webm .mkv`, up to 500 MB and 60 min); scanned PDF pages are OCR'd locally (RapidOCR, CPU, no download). Pictures and handwriting/signatures the OCR can't read are described by the vision model (`VISION` in `backend/config.json`) and labelled as AI readings. PPTX slides are rendered by LibreOffice when it is installed (`brew install --cask libreoffice`; set `SOFFICE_PATH` if it isn't on `PATH`); without it, slides show in a simplified layout and everything stays searchable and citable. See `PROGRESS.md`.

## Run locally (default: Postgres in Docker, API + worker native)

Prerequisites: Docker Desktop running, `uv` ≥ 0.13, Python 3.13, Node 22, and `ffmpeg` for audio and video (`brew install ffmpeg`;
set `FFMPEG_PATH`/`FFPROBE_PATH` in `config.json` if it isn't on `PATH`).

```bash
cp env/dev/.env.example env/dev/.env  # set GEMINI_API_KEY (empty => offline fake model)
docker compose up -d postgres
uv sync --all-extras
uv run python -m backend.migrate     # app schema + job-queue schema (idempotent)

# three terminals
uv run uvicorn backend.api.app:app --port 8000
uv run python -m backend.workers     # first start downloads the embedding model (~536 MB)
# optional: fetch the speech models now (~520 MB) instead of on the first audio upload
uv run python -m scripts.fetch_models
cd frontend/web && npm install && npm run dev   # http://localhost:5173
```

Configuration: every setting is required, and a missing one stops startup with its name. Secrets (`GEMINI_API_KEY`,
`DATABASE_URL`, … every key in `env/dev/.env.example`) go in `env/<env>/.env`. Everything else lives in
`backend/config.json`. `EVERYDOC_ENV=dev|demo|prod` picks `env/dev/.env`, `env/demo/.env` or `env/prod/.env` (default `dev`). That includes `MODELS_ENABLED` (model →
`"low,medium*,high"`, where `*` marks the default thinking level), `LLM_ANSWER_MODEL` (the default model),
`WEB_SEARCH_ENABLED`, limits, tracing on/off, and `ENABLED_FEATURES` (uploads per format by name, e.g.
`"xml": false`; unlisted formats stay on, stored documents keep working). A key set in the env file or the environment overrides `config.json`.
Restart the API and worker after editing.

Groq: set `GROQ_API_KEY` in `env/dev/.env` and the model picker gets a Groq tab next to Gemini (`LLM_PROVIDER=groq` makes it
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

Audio (`AUDIO` in `config.json`): recordings are transcribed on this machine (Parakeet TDT 0.6B v2) and split by
speaker (pyannote segmentation + CAM++), all on CPU through sherpa-onnx; nothing is sent anywhere. An hour of audio
takes roughly 13–15 minutes on an M2. Speakers are anonymous ("Speaker 2"). Words the recogniser was unsure of are
underlined in the transcript, and citations from them are marked low-confidence: a transcript is never verbatim
truth. Models are fetched once into `ASR_MODEL_DIR` (default `~/.cache/everydoc/models`) and checked by SHA-256.

Help page text (the sidebar's help icon) lives in `backend/help.json`, one entry per format; formats turned off in
`ENABLED_FEATURES` disappear from it, and limits in its text come from settings. Restart the API after editing it.

Video (`VIDEO` in `config.json`): the soundtrack goes through the same speech pipeline; scene changes are found in one
pass over the picture and their on-screen text is read by OCR (frames with almost no text are described by the vision
model, labelled AI). The viewer plays an H.264 MP4 copy: H.264 originals are only repackaged (seconds), others are
converted (about 12 minutes an hour on an M2). Phone metadata such as GPS is left out of the copy.

## Run everything in Docker

```bash
docker compose --profile full up --build     # http://localhost:8080
```

Containers cannot use the Apple GPU, so embeddings run on CPU there (about 15× slower; see `docs/TECHNOLOGY_EVALUATION.md`).

## Production

`docker-compose.prod.yml` runs the full stack on one host behind Cloudflare Tunnel, with daily database backups to
R2. Settings come from `env/prod/.env` (template `env/prod/.env.example`). With `APP_ENV=production` the services refuse dev
defaults. Runbooks: `docs/runbooks/` (first deploy, update and rollback, restore, key rotation, incidents).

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

## Third-party models
- Speech recognition: NVIDIA [Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2), licensed
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), used as the int8 ONNX export published by the
  [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) project. NVIDIA does not endorse EveryDoc.
- Speaker diarization: [pyannote segmentation 3.0](https://huggingface.co/pyannote/segmentation-3.0) (MIT) and
  [3D-Speaker CAM++](https://github.com/modelscope/3D-Speaker) English VoxCeleb (Apache-2.0).
- Voice activity detection: [Silero VAD](https://github.com/snakers4/silero-vad) v5 (MIT).

## Privacy
Traces sent to LangSmith hide document text and questions by default (`TRACE_CONTENT=true` opts in, dev test documents only). Embeddings run locally; only the blocks used to answer a question are sent to the LLM provider. Do not use a Gemini free-tier key with private documents: Google may use free-tier content to improve its products. With Groq, enable Zero Data Retention.
