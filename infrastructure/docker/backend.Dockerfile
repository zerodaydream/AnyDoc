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
# shortcut: locked PyPI torch is CPU-only on linux/arm64 (Docker on Apple silicon) but bundles CUDA on
# linux/amd64; pin a CPU index in the lock before building amd64 production images.
RUN uv sync --frozen --no-dev --extra ml --no-install-project
COPY alembic.ini ./
COPY migrations ./migrations
COPY backend ./backend
ENV PATH="/app/.venv/bin:$PATH"
# Speech models are fetched on first use into ASR_MODEL_DIR; mount a volume there to keep them across restarts.
ENV ASR_MODEL_DIR=/data/models
RUN useradd --create-home --uid 10001 app && mkdir -p /data && chown app /data
USER app
