"""OpenTelemetry boundary: spans for HTTP requests and @traced steps, exported over OTLP/HTTP to any backend.

Off unless OTEL_ENABLED and OTEL_EXPORTER_OTLP_ENDPOINT are both set. Spans carry names, ids, route templates, status
codes and timings only; never document or user text, URL paths, query strings or exception messages (TRACE_CONTENT
does not apply here).
"""

import contextlib
import inspect
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from functools import wraps
from typing import Any, cast

from opentelemetry import propagate, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import Span, Status, StatusCode
from starlette.requests import Request
from starlette.responses import Response

from backend.core.config import Settings

log = logging.getLogger(__name__)

# Our own provider rather than only the global one: the global can be set once per process, tests need a fresh one.
_provider: TracerProvider | None = None
# Paths that would only add noise (load balancer and uptime probes hit them every few seconds).
_SKIP_PATHS = frozenset({"/api/health"})
# Plain values only: anything else (lists, dicts, objects) could smuggle text into a span.
_SCALAR = (str, int, float, bool)


def setup_otel(s: Settings, role: str, exporter: SpanExporter | None = None) -> bool:
    """Start exporting spans for this process (`role` is "api" or "worker", appended to the service name).

    Returns False and changes nothing when OpenTelemetry is off. `exporter` replaces the OTLP exporter (tests).
    Called once at startup; a second call is ignored so a reload never stacks two exporters.
    """
    global _provider
    if _provider is not None:
        return True
    if exporter is None and not (s.otel_enabled and s.otel_exporter_otlp_endpoint):
        return False
    try:
        if exporter is None:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            from opentelemetry.util.re import parse_env_headers

            # Same meaning as the standard env var: a base URL, so the signal path is ours to add.
            base = s.otel_exporter_otlp_endpoint.rstrip("/")
            endpoint = base if base.endswith("/v1/traces") else f"{base}/v1/traces"
            # "key=value,key2=value2" with URL-encoded values, exactly like OTEL_EXPORTER_OTLP_HEADERS.
            headers = parse_env_headers(s.otel_exporter_otlp_headers, liberal=True)
            exporter = OTLPSpanExporter(endpoint=endpoint, headers=headers)
        resource = Resource.create(
            {"service.name": f"{s.otel_service_name}-{role}", "deployment.environment.name": s.app_env}
        )
        # ParentBased: a request that arrives already sampled (traceparent from a proxy) keeps its decision.
        sampler = ParentBased(TraceIdRatioBased(s.otel_traces_sampler_ratio))
        provider = TracerProvider(resource=resource, sampler=sampler)
        # Batching exports from a background thread: a slow or unreachable collector never delays a request.
        provider.add_span_processor(BatchSpanProcessor(exporter))
    except Exception:  # tracing must never stop the app from starting
        log.warning("otel_init_failed", exc_info=True)
        return False
    _provider = provider
    with contextlib.suppress(Exception):  # only the first provider in a process can be global; ours works either way
        trace.set_tracer_provider(provider)
    _install_log_correlation()
    log.info("otel_started", extra={"service": f"{s.otel_service_name}-{role}"})
    return True


def shutdown_otel() -> None:
    """Flush queued spans and stop the exporter (process exit)."""
    global _provider
    if _provider is None:
        return
    try:
        _provider.shutdown()
    except Exception:
        log.debug("otel_shutdown_failed", exc_info=True)
    _provider = None


def enabled() -> bool:
    return _provider is not None


def _tracer() -> trace.Tracer:
    return _provider.get_tracer("everydoc") if _provider is not None else trace.NoOpTracer()


def _fail(span: Span, exc: BaseException) -> None:
    """Mark a span failed with the exception's type only: messages can quote document text."""
    span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
    span.set_attribute("exception.type", type(exc).__qualname__)


def safe_attributes(values: dict[str, Any]) -> dict[str, Any]:
    """Keep plain scalar values, prefixed `everydoc.`; drop Content (document/user text) and everything else."""
    from backend.observability.tracing import Content

    return {
        f"everydoc.{k}": v
        for k, v in values.items()
        if isinstance(v, _SCALAR) and not isinstance(v, Content) and v is not None
    }


def set_attributes(values: dict[str, Any]) -> None:
    """Add safe attributes to the current span, if one is recording (trace_metadata calls this)."""
    span = trace.get_current_span()
    if span.is_recording():
        span.set_attributes(safe_attributes(values))


@contextlib.contextmanager
def _span(name: str, attributes: dict[str, Any]) -> Iterator[None]:
    with _tracer().start_as_current_span(
        name, attributes=attributes, record_exception=False, set_status_on_exception=False
    ) as span:
        try:
            yield
        except BaseException as exc:
            _fail(span, exc)
            raise


def wrap_traced[F: Callable[..., Any]](fn: F, name: str, inputs: Callable[..., dict[str, Any]] | None) -> F:
    """Give an async function or async generator an OTel span named `name`, with its declared inputs as attributes.

    Checked at call time, not decoration time: modules are imported before setup_otel runs at startup.
    """
    sig = inspect.signature(fn)
    params = list(sig.parameters)

    def attrs(args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
        if inputs is None:
            return {}
        try:
            bound = sig.bind_partial(*args, **kwargs).arguments
            return safe_attributes(inputs(**{k: v for k, v in bound.items() if k in params}))
        except Exception:  # a broken input shape costs attributes, never the call
            return {}

    if inspect.isasyncgenfunction(fn):

        @wraps(fn)
        async def gen(*args: Any, **kwargs: Any) -> AsyncIterator[Any]:
            if not enabled():
                async with contextlib.aclosing(fn(*args, **kwargs)) as it:
                    async for item in it:
                        yield item
                return
            # Not start_as_current_span: a context attached across `yield` is detached in another context and fails.
            # Instead the span is made current only while the generator runs a step, so nested spans still attach.
            span = _tracer().start_span(name, attributes=attrs(args, kwargs))
            agen = fn(*args, **kwargs)
            try:
                while True:
                    with trace.use_span(span, record_exception=False, set_status_on_exception=False):
                        try:
                            item = await agen.__anext__()
                        except StopAsyncIteration:
                            break
                    yield item
            except BaseException as exc:
                # GeneratorExit = the consumer stopped early (client left); that is not a failure of this step.
                if not isinstance(exc, GeneratorExit):
                    _fail(span, exc)
                raise
            finally:
                await agen.aclose()
                span.end()

        return cast(F, gen)

    @wraps(fn)
    async def call(*args: Any, **kwargs: Any) -> Any:
        if not enabled():
            return await fn(*args, **kwargs)
        with _span(name, attrs(args, kwargs)):
            return await fn(*args, **kwargs)

    return cast(F, call)


async def http_middleware(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """One server span per API request, named `METHOD /route/{template}`.

    The raw path is never recorded: share tokens and document ids live in it. For a streamed response the span
    ends when the headers are sent; the streaming steps inside are their own @traced spans.
    """
    if not enabled() or request.url.path in _SKIP_PATHS:
        return await call_next(request)
    from backend.core.logging import request_id

    method = request.method
    # Continue a trace started upstream (W3C traceparent from a proxy or the browser), if one came in.
    parent = propagate.extract(dict(request.headers))
    with _tracer().start_as_current_span(
        method,
        context=parent,
        kind=trace.SpanKind.SERVER,
        attributes={"http.request.method": method, "everydoc.request_id": request_id.get() or ""},
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            response = await call_next(request)
        except BaseException as exc:
            _fail(span, exc)
            raise
        finally:
            # The route template is known only after routing; unmatched paths (404) keep just the method.
            route = getattr(request.scope.get("route"), "path", None)
            if route:
                span.update_name(f"{method} {route}")
                span.set_attribute("http.route", route)
        span.set_attribute("http.response.status_code", response.status_code)
        if response.status_code >= 500:
            span.set_status(Status(StatusCode.ERROR))
        return response


class _TraceIdFilter(logging.Filter):
    """Adds trace_id / span_id to log records written inside a span, so a log line leads to its trace."""

    def filter(self, record: logging.LogRecord) -> bool:
        ctx = trace.get_current_span().get_span_context()
        if ctx.is_valid:
            record.trace_id = format(ctx.trace_id, "032x")
            record.span_id = format(ctx.span_id, "016x")
        return True


def _install_log_correlation() -> None:
    # On the handlers, not the root logger: logger filters skip records propagated up from child loggers.
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, _TraceIdFilter) for f in handler.filters):
            handler.addFilter(_TraceIdFilter())
