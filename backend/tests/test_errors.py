"""Sentry error reports (M-Prod part 8b): what an event carries, and everything it must never carry."""

import logging
from collections.abc import Iterator
from typing import Any

import pytest
import sentry_sdk
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from backend.core.config import get_settings
from backend.core.logging import request_id
from backend.observability import errors

SECRET = "Patient Jane Roe, diagnosis: confidential"  # stands in for document text


class Capture(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict[str, Any]] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        if (event := envelope.get_event()) is not None:
            self.events.append(dict(event))


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:
    monkeypatch.setattr(get_settings(), "sentry_dsn", "https://public@o0.ingest.sentry.io/1")
    transport = Capture()
    assert errors.setup_errors(get_settings(), "worker", transport=transport)
    yield transport.events
    sentry_sdk.get_client().close()
    monkeypatch.setattr(errors, "_ON", False)


def _fail(text: str) -> None:
    document_text = text  # a local variable holding content: must not be sent
    raise ValueError(f"could not parse {document_text}")


def test_off_without_a_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "sentry_dsn", "")
    assert not errors.setup_errors(get_settings(), "api")


def test_an_error_log_is_sent_as_type_frames_and_ids_only(
    sent: list[dict[str, Any]], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)  # as setup_logging does in the app
    log = logging.getLogger("backend.ingestion.pipeline")
    token = request_id.set("req-123")
    try:
        log.info("reading_started", extra={"version_id": "v1"})  # our own line: kept as a breadcrumb
        logging.getLogger("uvicorn.access").info('GET /api/public/shares/tok_SECRET HTTP/1.1" 200')
        try:
            _fail(SECRET)
        except ValueError:
            log.exception("ingest_failed", extra={"version_id": "v1"})
    finally:
        request_id.reset(token)
    sentry_sdk.flush()
    [event] = sent
    body = repr(event)
    assert SECRET not in body and "tok_SECRET" not in body and "document_text" not in body
    exc = event["exception"]["values"][0]
    assert exc["type"] == "ValueError" and exc["value"] == ""
    assert any(f["function"] == "_fail" for f in exc["stacktrace"]["frames"])  # where it broke is kept
    assert all("vars" not in f for f in exc["stacktrace"]["frames"])
    assert event["logentry"] == {"message": "ingest_failed"} and event["extra"]["version_id"] == "v1"
    assert event["tags"]["request_id"] == "req-123" and event["tags"]["role"] == "worker"
    assert [c["category"] for c in event["breadcrumbs"]["values"]] == ["backend.ingestion.pipeline"]
    assert "request" not in event and event["user"] == {"ip_address": None}


def test_a_library_error_log_keeps_only_its_exception_type(sent: list[dict[str, Any]]) -> None:
    try:
        _fail(SECRET)
    except ValueError:
        logging.getLogger("uvicorn.error").error("Exception in %s", SECRET, exc_info=True, extra={"text": SECRET})
    sentry_sdk.flush()
    [event] = sent
    assert SECRET not in repr(event)
    assert event["logentry"] == {"message": "log error"} and "extra" not in event


def test_only_the_chosen_integrations_run(sent: list[dict[str, Any]]) -> None:
    on = set(sentry_sdk.get_client().integrations)
    assert on <= {"logging", "asyncio", "threading", "excepthook", "dedupe", "atexit"}
    assert not on & {"google_genai", "httpx", "sqlalchemy", "fastapi", "starlette", "stdlib"}


async def test_a_crashing_request_is_reported_with_its_request_id(
    sent: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    from backend.api import app as app_module

    async def boom() -> dict[str, str]:
        _fail(SECRET)
        return {}

    monkeypatch.setattr(app_module.app.router, "routes", list(app_module.app.router.routes))
    app_module.app.add_api_route("/api/test-crash", boom)
    transport = httpx.ASGITransport(app=app_module.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        r = await c.get("/api/test-crash?q=" + "tok_SECRET", headers={"x-request-id": "req-9"})
    assert r.status_code == 500
    sentry_sdk.flush()
    [event] = [e for e in sent if e.get("logger") == "backend.api"]
    assert event["tags"]["request_id"] == "req-9" and event["tags"]["role"] == "worker"
    assert event["logentry"] == {"message": "unhandled_error"}
    assert SECRET not in repr(event) and "tok_SECRET" not in repr(event)
