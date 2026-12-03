"""OpenTelemetry: off by default, @traced steps and API requests become spans, and no text or raw path leaks in."""

import logging
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from backend.core.config import get_settings
from backend.observability import otel
from backend.observability.tracing import Content, trace_metadata, traced

TOKEN = "s3cr3t-share-token"  # noqa: S105 - a fake share token that must never reach a span
SECRET_TEXT = "the confidential clause"


@pytest.fixture
def spans() -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    assert otel.setup_otel(get_settings(), "api", exporter=exporter)
    yield exporter
    otel.shutdown_otel()


def _finished(exporter: InMemorySpanExporter) -> list[ReadableSpan]:
    assert otel._provider is not None
    otel._provider.force_flush()  # BatchSpanProcessor exports from a thread; wait for it
    return list(exporter.get_finished_spans())


def _everything(span: ReadableSpan) -> str:
    """All text a span would send: name, attributes, status, events."""
    return repr((span.name, dict(span.attributes or {}), span.status.description, span.events))


@traced("child", inputs=lambda q, **_: {"q": Content(q), "k": 3, "model": "m-1"})
async def _child(q: str) -> str:
    trace_metadata(blocks=2, note=Content(q), ids=["b1"])
    return q.upper()


@traced("answer", inputs=lambda q, **_: {"q": Content(q), "session_id": "s-9"})
async def _answer(q: str) -> Any:
    yield await _child(q)
    yield "done"


@traced("fails")
async def _fails() -> None:
    raise ValueError(SECRET_TEXT)


def test_off_by_default() -> None:
    s = get_settings()
    assert not s.otel_enabled
    assert not otel.setup_otel(s, "api")
    assert not otel.enabled()


def test_enabled_without_endpoint_stays_off() -> None:
    assert not otel.setup_otel(get_settings().model_copy(update={"otel_enabled": True}), "api")


async def test_traced_runs_untouched_when_off() -> None:
    assert [x async for x in _answer("hi")] == ["HI", "done"]


async def test_traced_steps_become_nested_spans_without_content(spans: InMemorySpanExporter) -> None:
    assert [x async for x in _answer(SECRET_TEXT)] == [SECRET_TEXT.upper(), "done"]
    by_name = {s.name: s for s in _finished(spans)}
    answer, child = by_name["answer"], by_name["child"]
    # The child ran inside the generator's step, so it is nested under it in the same trace.
    assert child.parent is not None and child.parent.span_id == answer.context.span_id
    assert child.context.trace_id == answer.context.trace_id
    assert dict(answer.attributes or {}) == {"everydoc.session_id": "s-9"}
    # Declared scalar inputs and metadata kept; Content and lists dropped.
    assert dict(child.attributes or {}) == {"everydoc.k": 3, "everydoc.model": "m-1", "everydoc.blocks": 2}
    for s in (answer, child):
        assert SECRET_TEXT not in _everything(s)
        assert s.resource.attributes["service.name"] == "everydoc-api"


async def test_failure_records_type_not_message(spans: InMemorySpanExporter) -> None:
    with pytest.raises(ValueError):
        await _fails()
    [span] = _finished(spans)
    assert span.status.status_code is StatusCode.ERROR
    assert span.status.description == "ValueError"
    assert span.attributes is not None and span.attributes["exception.type"] == "ValueError"
    assert SECRET_TEXT not in _everything(span)


async def test_generator_closed_early_is_not_a_failure(spans: InMemorySpanExporter) -> None:
    gen = _answer("x")
    assert await anext(gen) == "X"
    await gen.aclose()  # the client went away mid-answer
    answer = next(s for s in _finished(spans) if s.name == "answer")
    assert answer.status.status_code is not StatusCode.ERROR
    assert answer.end_time is not None


def _app() -> FastAPI:
    app = FastAPI()
    app.middleware("http")(otel.http_middleware)

    @app.get("/api/public/shares/{token}")
    async def share(token: str) -> dict[str, str]:
        return {"ok": token}

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/boom")
    async def boom() -> None:
        raise RuntimeError(SECRET_TEXT)

    return app


async def _get(path: str, **headers: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        return await c.get(path, headers=headers)


async def test_request_span_uses_route_template_never_the_path(spans: InMemorySpanExporter) -> None:
    assert (await _get(f"/api/public/shares/{TOKEN}?q={TOKEN}")).status_code == 200
    [span] = _finished(spans)
    assert span.name == "GET /api/public/shares/{token}"
    attrs = dict(span.attributes or {})
    assert attrs["http.route"] == "/api/public/shares/{token}"
    assert attrs["http.response.status_code"] == 200
    assert TOKEN not in _everything(span)


async def test_unmatched_path_and_health(spans: InMemorySpanExporter) -> None:
    assert (await _get(f"/nope/{TOKEN}")).status_code == 404
    assert (await _get("/api/health")).status_code == 200  # probes are skipped
    [span] = _finished(spans)
    assert span.name == "GET"
    assert TOKEN not in _everything(span)


async def test_server_error_marks_span(spans: InMemorySpanExporter) -> None:
    assert (await _get("/api/boom")).status_code == 500
    [span] = _finished(spans)
    assert span.status.status_code is StatusCode.ERROR
    assert SECRET_TEXT not in _everything(span)


async def test_incoming_traceparent_is_continued(spans: InMemorySpanExporter) -> None:
    trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
    await _get("/api/health")
    await _get("/api/public/shares/x", traceparent=f"00-{trace_id}-00f067aa0ba902b7-01")
    [span] = _finished(spans)
    assert format(span.context.trace_id, "032x") == trace_id


async def test_logs_inside_a_span_carry_the_trace_id(
    spans: InMemorySpanExporter, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.handler.addFilter(otel._TraceIdFilter())  # setup_otel adds it to the handlers that existed at startup

    @traced("logs")
    async def logs() -> None:
        logging.getLogger("t").warning("inside")

    with caplog.at_level(logging.INFO):
        await logs()
    [record] = [r for r in caplog.records if r.getMessage() == "inside"]
    [span] = _finished(spans)
    assert getattr(record, "trace_id", None) == format(span.context.trace_id, "032x")


def test_otlp_exporter_gets_signal_path_and_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    import opentelemetry.exporter.otlp.proto.http.trace_exporter as mod

    seen: dict[str, Any] = {}

    class Recorder(InMemorySpanExporter):
        def __init__(self, endpoint: str, headers: dict[str, str]) -> None:
            super().__init__()
            seen.update(endpoint=endpoint, headers=headers)

    monkeypatch.setattr(mod, "OTLPSpanExporter", Recorder)
    s = get_settings().model_copy(
        update={
            "otel_enabled": True,
            "otel_exporter_otlp_endpoint": "https://otlp.example.com/",
            "otel_exporter_otlp_headers": "Authorization=Basic%20abc",
        }
    )
    try:
        assert otel.setup_otel(s, "worker")
    finally:
        otel.shutdown_otel()
    assert seen == {"endpoint": "https://otlp.example.com/v1/traces", "headers": {"authorization": "Basic abc"}}
