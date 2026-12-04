# API, worker and migrate share this image. CPU torch in containers (no Apple GPU in Docker on macOS).
FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv
# PPTX rendering (ADR-0012): LibreOffice Impress headless, plus metric-compatible and CJK fonts (D18: CJK did not
# render on macOS; Noto CJK on Linux is the intended fix). Not built or measured yet: awaiting the owner's OK.
# Audio and video (ADR-0014, ADR-0016): ffmpeg runs as a separate program to probe, decode and make playback copies
# (video transcodes use its libx264 encoder; Debian builds ffmpeg with it, not yet checked in a built image).
RUN apt-get update && apt-get install -y --no-install-recommends \
        libreoffice-impress fonts-crosextra-carlito fonts-crosextra-caladea fonts-noto-core fonts-noto-cjk ffmpeg \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml uv.lock ./
# Linux resolves torch from the PyTorch CPU index (pyproject [tool.uv.sources]), so amd64 images carry no CUDA.
RUN uv sync --frozen --no-dev --extra ml --no-install-project
# Backups (backend/backup): pg_dump/pg_restore. Debian 13's client is PostgreSQL 17, the server's major version. Its own
# layer after the dependencies, so changing it doesn't rebuild them.
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client \
    && rm -rf /var/lib/apt/lists/*
COPY alembic.ini ./
COPY migrations ./migrations
COPY backend ./backend
ENV PATH="/app/.venv/bin:$PATH"
# Speech models are fetched on first use into ASR_MODEL_DIR; mount a volume there to keep them across restarts.
ENV ASR_MODEL_DIR=/data/models
# Folders the compose volumes mount over: made here, owned by `app`, so a fresh named volume is writable (Docker
# copies the image folder's owner into an empty volume). Embedding and moderation models live in the HF cache.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data/models /home/app/.cache/huggingface /home/app/.cache/everydoc/handoff \
    && chown -R app /data /home/app/.cache
USER app
