"""Tracing boundary. Business code uses @traced / trace_metadata only; LangSmith stays in here.

Default: inputs and outputs are hidden; only metadata (ids, scores, timings, tokens) is sent.
TRACE_CONTENT=true opts in to full content for dev test documents.
"""

import logging
import os
from collections.abc import Callable
from functools import lru_cache
from typing import Any, TypeVar, cast

from backend.core.config import Settings

log = logging.getLogger(__name__)
F = TypeVar("F", bound=Callable[..., Any])
_CONFIGURED = False


def configure_tracing_env(s: Settings) -> None:
    """Sync process env for the LangSmith SDK (agent workspace or legacy project)."""
    global _CONFIGURED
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

        hide = not s.trace_content
        kwargs: dict[str, Any] = {
            "api_key": s.langsmith_api_key,
            "hide_inputs": hide,
            "hide_outputs": hide,
            "anonymizer": create_secret_anonymizer(),
        }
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


def traced(name: str, run_type: str = "chain") -> Callable[[F], F]:
    def deco(fn: F) -> F:
        client = _client()
        if client is None:
            return fn
        from langsmith import traceable

        from backend.core.config import get_settings

        wrap: Any = cast(Any, traceable)(
            name=name,
            run_type=run_type,
            **_traceable_kwargs(get_settings(), client),
        )
        return cast(F, wrap(fn))

    return deco


def trace_metadata(**kv: Any) -> None:
    """Attach metadata to the current run. Never pass document text here."""
    if _client() is None:
        return
    try:
        from langsmith import get_current_run_tree

        run = get_current_run_tree()
        if run is not None:
            run.metadata.update(kv)
    except Exception:
        log.debug("trace_metadata_failed", exc_info=True)
