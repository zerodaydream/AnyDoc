"""JobQueue boundary: procrastinate on the same Postgres (ADR-0003). Callers use enqueue/cancel only."""

import uuid

import procrastinate
from procrastinate import JobContext, RetryStrategy

from backend.core.config import get_settings
from backend.core.errors import TransientError

app = procrastinate.App(connector=procrastinate.PsycopgConnector(conninfo=get_settings().psycopg_dsn))


RETRIES = 4  # waits 5 s, 25 s, ~2 min, ~10 min: rides out a scanner or storage restart


@app.task(
    name="ingest",
    queue="ingest",
    pass_context=True,
    retry=RetryStrategy(max_attempts=RETRIES, exponential_wait=5, retry_exceptions={TransientError}),
)
async def ingest_task(context: JobContext, version_id: str) -> None:
    from backend.ingestion.pipeline import ingest

    final = context.job.attempts >= RETRIES  # procrastinate stops retrying once attempts reach max_attempts
    await ingest(uuid.UUID(version_id), should_abort=context.should_abort, final_attempt=final)


@app.periodic(cron="17 3 * * *")  # daily, 03:17 UTC (off the hour, when the queue is quiet)
@app.task(name="maintenance", queue="maintenance", queueing_lock="maintenance")
async def maintenance_task(timestamp: int) -> None:
    from backend.lifecycle.maintenance import run_daily

    await run_daily()


async def enqueue_ingest(version_id: uuid.UUID) -> int:
    # queueing_lock: at most one waiting job per version (idempotent enqueue).
    return await ingest_task.configure(queueing_lock=str(version_id)).defer_async(version_id=str(version_id))


async def cancel(job_id: int) -> bool:
    return await app.job_manager.cancel_job_by_id_async(job_id, abort=True)
