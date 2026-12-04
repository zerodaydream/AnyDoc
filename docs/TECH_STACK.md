# EveryDoc tech stack: what it takes to run in production

This page lists everything a production (or demo) deploy needs: the server, its software, outside accounts and keys,
the services in the stack, and the app's own stack. The steps are in `docs/runbooks/first-deploy.md`.
Sizes marked *estimate* are worked out from the configured limits. They have not been measured on a running server.

## 1. Server

| Need | Minimum | Recommended | Why |
| --- | --- | --- | --- |
| CPU | 4 cores, arm64 or amd64 | 8 cores | OCR, speech and embeddings run on the CPU (no GPU is used) |
| RAM | 8 GB *estimate* | 16 GB | ClamAV ~1.2 GB. Each document job is capped: 1 GB parsing, 2 GB OCR, 3 GB speech. The worker runs 2 jobs at once (`WORKER_CONCURRENCY`). The embedding and moderation models also stay in memory |
| Disk | 40 GB SSD *estimate* | 80 GB | Images (~2 GB to download, LibreOffice and ffmpeg included), speech models ~520 MB, embedding model ~536 MB, ClamAV signatures, Postgres. Files themselves live in R2, not on the disk |
| OS | Linux with Docker Engine and the compose plugin | Ubuntu 24.04 LTS | Tested image base: `python:3.13-slim` (Debian 13) |
| Network | Outbound HTTPS only | Inbound: SSH only | Cloudflare Tunnel connects outwards. The stack publishes no port |

Hosts that fit:
- **Oracle Cloud Always Free, Ampere A1** (4 OCPU, 24 GB): free, but capacity is often unavailable.
- **Hetzner Cloud CAX31** (8 arm64 vCPU, 16 GB). Billed by the hour, so it can run only around demos.
- **Any 16 GB VPS** (DigitalOcean, AWS Lightsail, and others).
- **A Mac with Docker Desktop**, for a one-off demo only. Give Docker at least 6 GB of memory. An 8 GB Mac is tight with audio, video and OCR.

## 2. Software on the server

| Software | Version | Notes |
| --- | --- | --- |
| Docker Engine + compose plugin | current | `curl -fsSL https://get.docker.com \| sh` |
| git | any | to fetch the release commit |
| openssl | any | to generate `POSTGRES_PASSWORD` and `ADMIN_TOKEN` |

Nothing else is installed on the host. Python, Node, Postgres and ClamAV all run in containers.

## 3. Outside accounts and keys

| Service | Used for | Keys (in `env/<env>/.env`) | Required |
| --- | --- | --- | --- |
| Cloudflare (domain + DNS) | `everydocai.com` | none on the server | yes |
| Cloudflare Tunnel (Zero Trust) | HTTPS to the site with no open port. Public hostname: `<PUBLIC_HOST>` → `http://web:80` | `TUNNEL_TOKEN` | yes |
| Cloudflare R2 | Uploaded files, and daily database backups in a second bucket | `R2_ACCOUNT_ID`, `R2_BUCKET`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `BACKUP_R2_BUCKET`, `BACKUP_R2_ACCESS_KEY_ID`, `BACKUP_R2_SECRET_ACCESS_KEY` | yes (created by `scripts/provision_env.py`) |
| Supabase | Sign-in (email, Google). The Site URL and Redirect URLs must be `https://<PUBLIC_HOST>` | `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SECRET_KEY` | yes |
| Google Gemini API | Answers, routing, vision | `GEMINI_API_KEY` | yes (or Groq) |
| Groq API | Other models in the picker | `GROQ_API_KEY` | optional |
| Tavily | Web search inside answers (falls back to DuckDuckGo) | `TAVILY_API_KEY` | optional |
| Resend | Emails (account deletion, retention warnings). The domain must be verified | `RESEND_API_KEY`, `SUPPORT_EMAIL` | optional |
| Sentry | Error reports: one project for the server, one for the browser | `SENTRY_DSN`, `VITE_SENTRY_DSN` | optional |
| LangSmith / OTLP | Traces | `LANGSMITH_API_KEY`, `LANGSMITH_TRACING`, `OTEL_EXPORTER_OTLP_HEADERS` | optional |
| Razorpay | Pro payments | not built yet | later |

Stack values: `IMAGE_TAG` (the git commit), `PUBLIC_HOST`, `POSTGRES_PASSWORD` (`openssl rand -hex 24`),
`ADMIN_TOKEN` (`openssl rand -hex 32`, or empty to turn `/api/admin` off), `AUTH_SIGNUP_OPEN` and `BACKUP_ENABLED`.
Template: `env/prod/.env.example`. Product settings (models, limits, plans) live in `backend/config.json`, not in env.

## 4. Services in the stack (`docker-compose.prod.yml`)

| Service | Image | Role |
| --- | --- | --- |
| `postgres` | `pgvector/pgvector:0.8.7-pg17` | Data, vectors (pgvector) and the job queue (Procrastinate). Row-level security per owner |
| `clamav` | `clamav/clamav-debian:1.5` | Malware scan of every upload. Signatures update daily |
| `migrate` | backend image | Runs the startup safety checks and the schema migrations (Alembic), then exits |
| `api` | backend image | FastAPI on :8000 (internal): auth, uploads, chat streaming (SSE) |
| `worker` | backend image | Extraction, OCR, speech, vision, embeddings, backups at 02:47 UTC |
| `web` | `infrastructure/docker/web.Dockerfile` | nginx serving the built React app and proxying `/api` to `api`. Body limit 520 MB |
| `cloudflared` | `cloudflare/cloudflared:2026.12.0` | The tunnel: the only way in |

Volumes: `pgdata`, `clamav_db`, `hfcache` (embedding and moderation models), `models` (speech), `handoff` (uploads
passed from the API to the worker).

## 5. Application stack

**Backend** (Python 3.13, uv): FastAPI, Pydantic v2, SQLAlchemy 2 (async) + psycopg 3, Alembic, Procrastinate
(Postgres job queue), pgvector.
- Formats: pypdfium2 (PDF), RapidOCR + onnxruntime (OCR), LibreOffice Impress (PPTX render), sherpa-onnx (speech and
  speakers), ffmpeg (audio and video), Pillow + pi-heif (images, HEIC).
- Search: sentence-transformers + torch on the CPU, with `microsoft/harrier-oss-v1-270m` embeddings (640 dimensions).
  Matching uses rapidfuzz.
- Models: google-genai (Gemini) and groq.
- Web search: Tavily, or ddgs (DuckDuckGo).
- Observability: sentry-sdk, OpenTelemetry, LangSmith.

**Frontend** (TypeScript, Node 22 to build only): React 19, Vite 7, Tailwind CSS 4, TanStack Query 5, Zustand 5,
pdf.js 6, Supabase JS. Served as static files by nginx.

## 6. Known limits

- **Uploads over 100 MB.** Cloudflare's Free and Pro plans cap request bodies at 100 MB, so larger videos will very
  likely be refused at the edge. Fixing it needs chunked uploads.
- **First upload of each kind is slow.** It downloads that kind's models once (embedding, moderation, speech, OCR).
  They stay in the volumes after that.
- **Not yet tried:** the stack on a real server, through the tunnel, or against the real R2 buckets end to end.
