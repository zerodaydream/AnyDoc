import asyncio
import logging
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from backend.api import (
    account,
    admin,
    auth,
    chat,
    dictation,
    documents,
    feedback,
    help_page,
    models,
    plans,
    profile,
    shares,
)
from backend.core.config import get_settings
from backend.core.db import get_engine
from backend.core.errors import AppError
from backend.core.logging import request_id, setup_logging
from backend.core.prod_checks import enforce
from backend.extraction.registry import enabled_handlers, unknown_features
from backend.indexing.embeddings import get_embedder
from backend.llm.factory import get_llm
from backend.observability.errors import flush_errors, setup_errors
from backend.observability.otel import http_middleware, setup_otel, shutdown_otel
from backend.observability.tracing import flush_tracing
from backend.workers.queue import app as queue_app

log = logging.getLogger("backend.api")


def _hardware() -> dict[str, object]:
    ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    return {"cpus": os.cpu_count(), "ram_gb": round(ram / 2**30, 1)}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    setup_logging()
    s = get_settings()
    enforce(s, "api")  # APP_ENV=production refuses dev defaults before serving anything
    setup_otel(s, "api")  # after logging: it adds trace ids to the log handlers
    setup_errors(s, "api")
    log.info("startup", extra={"env": s.app_env, **_hardware(), "embed": s.embed_model, "llm": get_llm().model_id})
    log.info("formats", extra={"enabled": [h.name for h in enabled_handlers()]})
    if unknown := unknown_features():
        log.warning("unknown_enabled_features", extra={"keys": unknown})
    # Fails loudly if a configured model is unavailable or structured output is broken.
    log.info("llm_check", extra={"result": await get_llm().check()})
    # Load the embedding model in the background (~18 s on the M2), so the first question or correction doesn't wait.
    warm = asyncio.create_task(get_embedder().embed_documents(["warmup"]))
    warm.add_done_callback(lambda t: t.cancelled() or t.exception())  # a failure resurfaces on first real use
    async with queue_app.open_async():
        yield
    flush_tracing()
    shutdown_otel()
    flush_errors()
    await get_engine().dispose()


app = FastAPI(title="EveryDoc API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "Range"],
    expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
)


# Registered before with_request_id, so it runs inside it and the span can carry the request id.
app.middleware("http")(http_middleware)


@app.middleware("http")
async def with_request_id(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex
    token = request_id.set(rid)
    try:
        response = await call_next(request)
    except Exception:
        # Logged here, inside the request id, so the error report and the logs share it; then the server answers 500.
        log.exception("unhandled_error", extra={"method": request.method})
        raise
    finally:
        request_id.reset(token)
    response.headers["X-Request-ID"] = rid
    return response


@app.exception_handler(AppError)
async def app_error(_: Request, exc: AppError) -> JSONResponse:
    body = {"code": exc.code, "message": exc.message, **exc.extra}
    return JSONResponse({"error": body}, status_code=exc.status_code, headers=exc.headers)


@app.get("/api/health")
async def health() -> dict[str, str]:
    async with get_engine().connect() as c:
        await c.execute(text("SELECT 1"))
    return {"status": "ok"}


app.include_router(documents.router)
app.include_router(documents.formats_router)
app.include_router(chat.router)
app.include_router(dictation.router)
app.include_router(models.router)
app.include_router(admin.router)
app.include_router(help_page.router)
app.include_router(feedback.router)
app.include_router(profile.router)
app.include_router(account.router)
app.include_router(auth.router)
app.include_router(plans.router)
app.include_router(shares.router)
app.include_router(shares.public_router)
