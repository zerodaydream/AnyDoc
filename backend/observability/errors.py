"""Error reports to Sentry (D35, docs/OBSERVABILITY.md). Only errors: unhandled ones and ERROR logs, sent as exception
types, stack frames and ids. Never request data, local variables, log arguments, exception messages or third-party
breadcrumbs, which can hold document text, questions or share tokens."""

import logging
from typing import TYPE_CHECKING, Any, cast

from backend.core.config import Settings

if TYPE_CHECKING:
    from sentry_sdk.types import Event, Hint

log = logging.getLogger(__name__)
_ON = False
OWN = "backend"  # loggers whose messages and extras follow our no-content rule; everyone else's are cut to the name


def setup_errors(s: Settings, role: str, transport: Any = None) -> bool:
    """Start Sentry when SENTRY_DSN is set. `transport` is for tests. Returns whether reports are on."""
    global _ON
    if not s.sentry_dsn:
        return False
    import sentry_sdk
    from sentry_sdk.integrations.asyncio import AsyncioIntegration
    from sentry_sdk.integrations.atexit import AtexitIntegration
    from sentry_sdk.integrations.dedupe import DedupeIntegration
    from sentry_sdk.integrations.excepthook import ExcepthookIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration
    from sentry_sdk.integrations.threading import ThreadingIntegration

    sentry_sdk.init(
        dsn=s.sentry_dsn,
        environment=s.app_env,
        release=s.sentry_release or None,
        sample_rate=s.sentry_sample_rate,
        transport=transport,
        # No auto integrations: google_genai would record prompts, httpx and sqlalchemy URLs and queries.
        default_integrations=False,
        auto_enabling_integrations=False,
        integrations=[
            LoggingIntegration(level=None, event_level=logging.ERROR, breadcrumb_level=logging.INFO),
            AsyncioIntegration(task_spans=False),
            ThreadingIntegration(),
            ExcepthookIntegration(),
            DedupeIntegration(),
            AtexitIntegration(),
        ],
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "off"}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "gen_ai": {"inputs": False, "outputs": False},
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": False,
            "frame_context_lines": 0,  # file, function and line only; the release names the code
        },
        traces_sample_rate=None,  # traces go to OpenTelemetry (D26), not Sentry
        before_send=scrub,
        before_breadcrumb=crumb,
        server_name=role,
    )
    sentry_sdk.get_global_scope().set_tag("role", role)  # global: every request and job scope inherits it
    _ON = True
    log.info("sentry_started", extra={"role": role, "environment": s.app_env})
    return True


def scrub(sent: "Event", hint: "Hint") -> "Event | None":
    """Keep exception types and frames; blank messages; drop request, user and others' log text; add the request id."""
    from backend.core.logging import request_id

    event = cast(dict[str, Any], sent)

    for exc in (event.get("exception") or {}).get("values") or []:
        exc["value"] = ""
        for frame in (exc.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    for thread in (event.get("threads") or {}).get("values") or []:
        for frame in (thread.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    if entry := event.get("logentry"):
        ours = str(event.get("logger") or "").startswith(OWN)
        event["logentry"] = {"message": str(entry.get("message") or "")[:200]} if ours else {"message": "log error"}
        if not ours:
            event.pop("extra", None)
    event.pop("message", None)
    for key in ("request", "breadcrumbs_dropped"):
        event.pop(key, None)
    event["user"] = {"ip_address": None}  # null, not absent: Sentry then infers neither the IP nor a location
    if rid := request_id.get():
        event.setdefault("tags", {})["request_id"] = rid
    return sent


def crumb(breadcrumb: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    """Only our own log lines become breadcrumbs: uvicorn's access log, for one, carries share tokens in its paths."""
    if breadcrumb.get("category") is None or not str(breadcrumb.get("category")).startswith(OWN):
        return None
    return breadcrumb


def flush_errors(timeout: float = 2.0) -> None:
    """Send queued reports before the process exits."""
    if not _ON:
        return
    import sentry_sdk

    sentry_sdk.flush(timeout=timeout)
