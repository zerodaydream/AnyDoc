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
