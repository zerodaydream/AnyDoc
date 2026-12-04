"""Tracing boundary. Business code uses @traced / trace_metadata / Content only; LangSmith stays in here.

@traced also opens an OpenTelemetry span (observability/otel.py) when OTel is on, so both backends see the same steps.

Each traced step declares its own inputs and outputs (ids, models, counts, statuses). Text from documents or users is
wrapped in Content and sent only when TRACE_CONTENT=true and APP_ENV=local (docs/OBSERVABILITY.md); a step that
declares nothing sends nothing. Every top-level
trace is named run_<n> from the `trace_runs` sequence, with its operation ("answer", "ingest") in metadata and tags.
"""

import contextlib
import inspect
import logging
import os
from collections.abc import AsyncIterator, Callable
from functools import lru_cache, wraps
from typing import Any, TypeVar, cast

from backend.core.config import Settings
from backend.observability.otel import set_attributes, wrap_traced

log = logging.getLogger(__name__)
F = TypeVar("F", bound=Callable[..., Any])
_CONFIGURED = False
CONTENT_ENVS = frozenset({"local"})  # the only APP_ENV where TRACE_CONTENT applies: a hosted one never sends text
_DROP = object()


def configure_tracing_env(s: Settings) -> None:
    """Sync process env for the LangSmith SDK (agent workspace or legacy project)."""
    global _CONFIGURED
    if s.trace_content and s.app_env not in CONTENT_ENVS:
        log.warning("trace_content_ignored", extra={"env": s.app_env})  # the redaction policy wins over the flag
    if not (s.langsmith_tracing and s.langsmith_api_key):
        return
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_API_KEY"] = s.langsmith_api_key
    if s.langsmith_endpoint:
        os.environ["LANGSMITH_ENDPOINT"] = s.langsmith_endpoint
    if s.langsmith_agent_id:
        os.environ["LANGSMITH_AGENT_ID"] = s.langsmith_agent_id
        os.environ["LANGSMITH_AGENT_ENVIRONMENT"] = s.langsmith_agent_environment or "local"
        os.environ.pop("LANGSMITH_PROJECT", None)
        os.environ.pop("LANGCHAIN_PROJECT", None)
    elif s.langsmith_project:
        os.environ["LANGSMITH_PROJECT"] = s.langsmith_project
    if _CONFIGURED:
        _client.cache_clear()
    _CONFIGURED = True


@lru_cache
def _client() -> Any | None:
    from backend.core.config import get_settings

    s = get_settings()
    if not (s.langsmith_tracing and s.langsmith_api_key):
        return None
    try:
        from langsmith import Client
        from langsmith.anonymizer import create_secret_anonymizer

        # Inputs and outputs are filtered per step by _clean (Content needs TRACE_CONTENT); secrets are masked anyway.
        kwargs: dict[str, Any] = {"api_key": s.langsmith_api_key, "anonymizer": create_secret_anonymizer()}
        if s.langsmith_endpoint:
            kwargs["api_url"] = s.langsmith_endpoint
        return Client(**kwargs)
    except Exception:  # tracing must never break the app
        log.warning("langsmith_init_failed", exc_info=True)
        return None


def flush_tracing(timeout: float | None = 3.0) -> None:
    """Drain queued spans before process exit."""
    client = _client()
    if client is None:
        return
    try:
        client.flush(timeout=timeout)
    except Exception:
        log.debug("langsmith_flush_failed", exc_info=True)


def _traceable_kwargs(s: Settings, client: Any) -> dict[str, Any]:
    from langsmith import agent_address

    kw: dict[str, Any] = {"client": client}
    if s.langsmith_agent_id:
        kw["address"] = agent_address(
            s.langsmith_agent_id,
            s.langsmith_agent_environment or "local",
        )
    else:
        kw["project_name"] = s.langsmith_project
    return kw


class Content(str):
    """Text from a document or a user. Sent to LangSmith only when content_allowed()."""


Shape = Callable[..., dict[str, Any]]


def content_allowed() -> bool:
    """TRACE_CONTENT is honoured only in local development, for the owner's own test documents."""
    from backend.core.config import get_settings

    s = get_settings()
    return s.trace_content and s.app_env in CONTENT_ENVS


def _clean(d: dict[str, Any]) -> dict[str, Any]:
    """Drop Content at any depth (or unwrap it when allowed); everything else passes as declared."""
    keep = content_allowed()

    def walk(v: Any) -> Any:
        if isinstance(v, Content):
            return str(v) if keep else _DROP
        if isinstance(v, dict):
            return {k: w for k, x in v.items() if (w := walk(x)) is not _DROP}
        if isinstance(v, list | tuple):
            return [w for x in v if (w := walk(x)) is not _DROP]
        return v

    out: dict[str, Any] = walk(d)
    return out


async def _run_name() -> str | None:
    """run_<n> for a new top-level trace, from a Postgres sequence shared by the API, the worker and scripts."""
    try:
        from sqlalchemy import text

        from backend.core.db import system_session

        async with system_session() as db:  # a shared sequence, no owner rows
            n = await db.scalar(text("SELECT nextval('trace_runs')"))
        return f"run_{n}"
    except Exception:  # no number: the trace keeps its operation name
        log.debug("trace_run_number_failed", exc_info=True)
        return None


async def _root_extra(name: str) -> dict[str, Any]:
    from langsmith import get_current_run_tree

    if get_current_run_tree() is not None:
        return {}
    run = await _run_name()
    return {"name": run, "metadata": {"operation": name}, "tags": [name]} if run else {"tags": [name]}


def traced(
    name: str,
    run_type: str = "chain",
    inputs: Shape | None = None,
    outputs: Callable[[Any], dict[str, Any]] | None = None,
) -> Callable[[F], F]:
    """Trace an async function or async generator. `inputs` gets the call's arguments by name, `outputs` its result
    (for a generator: the list of yielded items); both return what LangSmith shows, with Content for text."""

    def deco(fn: F) -> F:
        # OTel span innermost: it gets the declared inputs (minus Content) and works with or without LangSmith.
        fn = wrap_traced(fn, name, inputs)
        client = _client()
        if client is None:
            return fn
        from langsmith import traceable

        from backend.core.config import get_settings

        params = list(inspect.signature(fn).parameters)
        is_gen = inspect.isasyncgenfunction(fn)

        def shape_in(raw: dict[str, Any]) -> dict[str, Any]:
            try:
                return _clean(inputs(**{k: v for k, v in raw.items() if k in params})) if inputs else {}
            except Exception:
                return {}

        def shape_out(raw: Any) -> dict[str, Any]:
            try:
                return _clean(outputs(raw)) if outputs else {}
            except Exception:
                return {}

        opts: dict[str, Any] = {"process_inputs": shape_in}
        # A generator's items are collected by reduce_fn; a coroutine's result goes through process_outputs.
        opts["reduce_fn" if is_gen else "process_outputs"] = shape_out
        wrapped: Any = cast(Any, traceable)(
            name=name, run_type=run_type, **opts, **_traceable_kwargs(get_settings(), client)
        )(fn)

        if is_gen:

            @wraps(fn)
            async def gen(*args: Any, **kwargs: Any) -> AsyncIterator[Any]:
                extra = await _root_extra(name)
                # aclosing: a client disconnect (GeneratorExit here) still closes the traced generator inside.
                async with contextlib.aclosing(wrapped(*args, langsmith_extra=extra, **kwargs)) as it:
                    async for item in it:
                        yield item

            return cast(F, gen)

        @wraps(fn)
        async def call(*args: Any, **kwargs: Any) -> Any:
            return await wrapped(*args, langsmith_extra=await _root_extra(name), **kwargs)

        return cast(F, call)

    return deco


def trace_metadata(**kv: Any) -> None:
    """Attach metadata to the current run (and the current OTel span). Never pass document text here."""
    set_attributes(kv)
    if _client() is None:
        return
    try:
        from langsmith import get_current_run_tree

        run = get_current_run_tree()
        if run is not None:
            run.metadata.update(kv)
    except Exception:
        log.debug("trace_metadata_failed", exc_info=True)
