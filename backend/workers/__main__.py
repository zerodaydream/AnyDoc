"""Worker entrypoint: `uv run python -m backend.workers`."""

import asyncio
import logging

from backend.core.config import get_settings
from backend.core.logging import setup_logging
from backend.core.prod_checks import enforce
from backend.observability.errors import flush_errors, setup_errors
from backend.observability.otel import setup_otel, shutdown_otel
from backend.workers.queue import app

log = logging.getLogger("backend.worker")


async def main() -> None:
    setup_logging()
    s = get_settings()
    enforce(s, "worker")
    if not s.clamd_address:  # fine in dev; a hosted worker must scan (D34)
        log.warning("malware_scan_off")
    setup_errors(s, "worker")  # failed jobs log at ERROR (ingest_failed), which Sentry reports
    setup_otel(s, "worker")  # ingest jobs are @traced, so each job becomes a trace with its stages as spans
    if s.embed_provider == "local":
        from backend.indexing.embeddings import get_embedder

        await get_embedder().embed_documents(["warmup"])  # load the model before taking jobs
    try:
        async with app.open_async():
            log.info("worker_started", extra={"concurrency": s.worker_concurrency})
            await app.run_worker_async(queues=["ingest", "maintenance"], concurrency=s.worker_concurrency)
    finally:
        shutdown_otel()
        flush_errors()  # flush the last jobs' spans on stop


if __name__ == "__main__":
    asyncio.run(main())
