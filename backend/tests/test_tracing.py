"""Tracing: top-level traces are run_<n>, steps keep their names, inputs/outputs are shaped, content is opt-in."""

import asyncio
from typing import Any
from unittest.mock import MagicMock

import pytest

from backend.core.config import get_settings
from backend.observability import tracing
from backend.observability.tracing import Content, traced


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mock = MagicMock()
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setattr(tracing, "_client", lambda: mock)

    async def run_name() -> str:
        return "run_7"

    monkeypatch.setattr(tracing, "_run_name", run_name)
    return mock


def _calls(client: MagicMock, method: str) -> list[Any]:
    return [c.kwargs for c in client.method_calls if c[0] == method]


def _pipeline() -> tuple[Any, list[str]]:
    closed: list[str] = []

    @traced("child", inputs=lambda q, **_: {"q": Content(q), "n": 2}, outputs=lambda r: {"len": len(r)})
    async def child(q: str) -> str:
        return q * 2

    @traced("answer", inputs=lambda q, **_: {"q": Content(q), "k": 1}, outputs=lambda ev: {"items": len(ev)})
    async def answer(q: str) -> Any:
        try:
            yield await child(q)
            yield "b"
        finally:
            closed.append("answer")

    return answer, closed


async def _consume(gen: Any) -> None:
    async for _ in gen:
        pass


def test_root_is_numbered_steps_keep_names_and_content_is_dropped(client: MagicMock) -> None:
    answer, _ = _pipeline()
    asyncio.run(_consume(answer("hi")))
    root, child = _calls(client, "create_run")
    assert root["name"] == "run_7" and root["extra"]["metadata"]["operation"] == "answer" and "answer" in root["tags"]
    assert root["inputs"] == {"k": 1} and "parent_run_id" not in root  # no question text by default
    assert child["name"] == "child" and child["inputs"] == {"n": 2} and child["parent_run_id"] == root["id"]
    outputs = {u["name"]: u["outputs"] for u in _calls(client, "update_run")}
    assert outputs == {"child": {"len": 4}, "run_7": {"items": 2}}


def test_content_is_sent_only_when_opted_in(client: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "trace_content", True)
    answer, _ = _pipeline()
    asyncio.run(_consume(answer("hi")))
    assert [c["inputs"] for c in _calls(client, "create_run")] == [{"q": "hi", "k": 1}, {"q": "hi", "n": 2}]


def test_closing_the_stream_still_runs_the_generators_cleanup(client: MagicMock) -> None:
    """langsmith's generator wrapper doesn't forward aclose(); the inner generator is finalised by the event loop
    (as before this wrapper existed), so answer_stream's stop handling still runs."""
    answer, closed = _pipeline()

    async def first_then_close() -> None:
        gen = answer("hi")
        await gen.__anext__()
        await gen.aclose()  # what a client disconnect does to a streaming response

    asyncio.run(first_then_close())  # asyncio.run finalises open async generators before returning
    assert closed == ["answer"]


def test_a_step_without_shapes_sends_nothing(client: MagicMock) -> None:
    @traced("bare")
    async def bare(secret: str) -> str:
        return secret

    assert asyncio.run(bare("document text")) == "document text"
    (run,) = _calls(client, "create_run")
    assert run["inputs"] == {} and all(u["outputs"] in ({}, None) for u in _calls(client, "update_run"))


# --- redaction policy (docs/OBSERVABILITY.md) ----------------------------------------------------------------------


def test_content_is_dropped_at_any_depth(monkeypatch: pytest.MonkeyPatch) -> None:
    shaped = {"n": 1, "hits": [{"id": "b1", "quote": Content("secret text")}, Content("q")], "m": {"a": Content("x")}}
    assert tracing._clean(shaped) == {"n": 1, "hits": [{"id": "b1"}], "m": {}}
    monkeypatch.setattr(get_settings(), "trace_content", True)
    assert tracing._clean(shaped)["hits"][0]["quote"] == "secret text"


def test_trace_content_is_ignored_outside_local(client: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "trace_content", True)
    monkeypatch.setattr(get_settings(), "app_env", "production")
    assert not tracing.content_allowed()
    answer, _ = _pipeline()
    asyncio.run(_consume(answer("hi")))
    assert [c["inputs"] for c in _calls(client, "create_run")] == [{"k": 1}, {"n": 2}]


# Argument names that carry document or user text: a traced step must wrap them in Content.
TEXT_NAMES = {"question", "query", "text", "reply", "answer", "content", "quote", "filename", "title", "history"}


def _traced_shapes() -> list[tuple[str, Any]]:
    import ast
    from pathlib import Path

    found = []
    for path in sorted(Path("backend").rglob("*.py")):
        if "tests" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "traced":
                for kw in node.keywords:
                    if kw.arg in ("inputs", "outputs") and isinstance(kw.value, ast.Lambda):
                        found.append((f"{path}:{node.lineno} {kw.arg}", kw.value.body))
    return found


def _leaks(value: Any) -> bool:
    """A shape value that reads a text-named argument or attribute without Content (or a count of it)."""
    import ast

    if isinstance(value, ast.Call) and getattr(value.func, "id", None) == "Content":
        return False
    names = {n.id for n in ast.walk(value) if isinstance(n, ast.Name)}
    names |= {n.attr for n in ast.walk(value) if isinstance(n, ast.Attribute)}
    calls = {getattr(n.func, "id", None) for n in ast.walk(value) if isinstance(n, ast.Call)}
    return bool(names & TEXT_NAMES) and not calls & {"len", "bool", "Content", "sum", "int"}


def test_the_static_check_catches_a_leak() -> None:
    import ast

    def value(src: str) -> Any:
        return ast.parse(src, mode="eval").body

    assert _leaks(value("question")) and _leaks(value("r.reply")) and _leaks(value("question.strip()"))
    assert not _leaks(value("Content(question)")) and not _leaks(value("len(question)")) and not _leaks(value("v.id"))


def test_every_traced_step_wraps_text_in_content() -> None:
    """A static check of each @traced shape: a value read from a text-named argument or attribute is Content."""
    import ast

    shapes = _traced_shapes()
    assert len(shapes) >= 8  # the scan really finds the steps
    bad = []
    for where, body in shapes:
        for d in (n for n in ast.walk(body) if isinstance(n, ast.Dict)):
            bad += [f"{where}: {ast.unparse(v)}" for v in d.values if v is not None and _leaks(v)]
    assert not bad, bad
