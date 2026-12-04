import asyncio
import json
import uuid
from collections.abc import AsyncGenerator
from typing import Any, cast

import pytest

from backend.api.app import app
from backend.core.config import get_settings
from backend.ingestion.pipeline import ingest
from backend.security.auth import Principal, get_principal
from backend.tests.pdfgen import sample_report

pytestmark = pytest.mark.usefixtures("database")


async def _upload(client: Any, data: bytes, name: str = "report.pdf") -> dict[str, Any]:
    r = await client.post("/api/documents", params={"filename": name}, content=data)
    assert r.status_code == 201, r.text
    out: dict[str, Any] = r.json()
    return out


async def _ready_doc(client: Any) -> dict[str, Any]:
    doc = await _upload(client, sample_report())
    assert doc["status"] == "queued" and doc["ingested_at"] is None
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "ready", doc
    assert doc["ingested_at"] is not None and doc["ingested_at"] >= doc["created_at"]
    return {**doc, "sid": await _session(client, doc["id"])}


async def _session(client: Any, document_id: str) -> str:
    r = await client.post("/api/sessions", json={"document_id": document_id})
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for frame in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in frame.splitlines())
        out.append((lines["event"], json.loads(lines["data"])))
    return out


async def test_upload_ingest_ask_cite(client: Any) -> None:
    doc = await _ready_doc(client)
    assert doc["page_count"] == 2 and doc["format"] == "pdf"

    r = await client.get(doc["file_url"], headers={"Range": "bytes=0-7"})
    assert r.status_code == 206 and r.content == b"%PDF-1.7"

    r = await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "What was third quarter revenue?"})
    assert r.headers["content-type"].startswith("text/event-stream")
    events = _sse(r.text)
    kinds = [k for k, _ in events]
    assert kinds[0] == "meta" and kinds[-1] == "done"
    assert events[0][1]["route"] == "full_context"
    cite = next(d["citation"] for k, d in events if k == "citation")
    assert cite["page"] == 1 and cite["location"]["kind"] == "pdf"
    assert cite["block_id"].startswith("pdf:1:")  # alias shown to the model mapped back to the real id
    assert cite["location"]["regions"][0]["rects"]
    assert events[-1][1]["status"] == "answered"
    asks = next(d["questions"] for k, d in events if k == "followups")

    hist = (await client.get(f"/api/sessions/{doc['sid']}/messages")).json()
    assert [m["role"] for m in hist] == ["user", "assistant"]
    assert hist[1]["followups"] == asks and hist[0]["followups"] is None
    assert hist[1]["segments"][0]["citations"][0]["block_id"] == cite["block_id"]


async def test_hybrid_route_when_over_budget(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings

    doc = await _ready_doc(client)
    ask = f"/api/sessions/{doc['sid']}/messages"
    monkeypatch.setattr(get_settings(), "full_context_token_budget", 30)  # the sample is 62 tokens
    events = _sse((await client.post(ask, json={"question": "fourth quarter revenue outlook"})).text)
    assert events[0][1]["route"] == "hybrid"
    cite = next(d["citation"] for k, d in events if k == "citation")
    assert cite["page"] == 2

    # The budget also caps what passage search sends (Groq's free plan): best hits first, never nothing.
    monkeypatch.setattr(get_settings(), "full_context_token_budget", 1)
    events = _sse((await client.post(ask, json={"question": "fourth quarter revenue outlook"})).text)
    assert events[0][1]["route"] == "hybrid" and events[0][1]["blocks"] == 1


async def test_hybrid_fills_the_budget(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings

    body = "\n\n".join(
        f"## Part {i}\n\nZebra fact {i}: plains zebras in herd {i} graze the grassland and drink at dawn."
        for i in range(40)
    )
    doc = await _ready(client, f"# Zebras\n\n{body}\n".encode(), "zebras.md", "markdown")
    monkeypatch.setattr(get_settings(), "full_context_token_budget", 600)  # the file is about 1,000 tokens
    events = _sse((await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "zebra herd"})).text)
    meta = events[0][1]
    assert meta["route"] == "hybrid" and 30 < meta["blocks"] < 81  # many more hits than a fixed top 8, not all


async def test_owner_scoping(client: Any) -> None:
    doc = await _ready_doc(client)
    other = Principal(uuid.uuid4(), uuid.uuid4(), "intruder")
    app.dependency_overrides[get_principal] = lambda: other
    try:
        for path in ("", "/file", "/outline"):
            assert (await client.get(f"/api/documents/{doc['id']}{path}")).status_code == 404
        assert (await client.get(f"/api/sessions/{doc['sid']}/messages")).status_code == 404
        assert (await client.patch(f"/api/sessions/{doc['sid']}", json={"title": "x"})).status_code == 404
        assert (await client.delete(f"/api/sessions/{doc['sid']}")).status_code == 404
        assert (await client.post("/api/sessions", json={"document_id": doc["id"]})).status_code == 404
        assert all(x["id"] != doc["sid"] for x in (await client.get("/api/sessions")).json())
        r = await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "revenue?"})
        assert _sse(r.text)[0][0] == "error"
        assert all(d["id"] != doc["id"] for d in (await client.get("/api/documents")).json())
    finally:
        app.dependency_overrides.clear()


async def test_malformed_pdf_fails_gracefully(client: Any) -> None:
    doc = await _upload(client, b"%PDF-1.7\n" + b"\x00garbage" * 200, "broken.pdf")
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "failed"
    assert doc["error"]["code"] == "malformed_pdf"
    doc["sid"] = await _session(client, doc["id"])
    r = await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "anything"})
    assert _sse(r.text)[0] == (
        "error",
        {"code": "not_ready", "message": "This document is still being processed."},
    )


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("x.pdf", b"PK\x03\x04notpdf", "type_mismatch"),
        ("x.exe", b"MZ\x90\x00", "unsupported_format"),
        ("x.txt", b"", "empty_file"),
        ("x.pdf", b"", "empty_file"),
    ],
)
async def test_upload_validation(client: Any, name: str, data: bytes, code: str) -> None:
    r = await client.post("/api/documents", params={"filename": name}, content=data)
    assert r.status_code == 422 and r.json()["error"]["code"] == code


async def test_cancel_and_retry(client: Any) -> None:
    doc = await _upload(client, sample_report())
    r = await client.post(f"/api/documents/{doc['id']}/cancel")
    assert r.status_code == 202 and r.json()["status"] == "cancelled"
    await ingest(uuid.UUID(client.enqueued[-1]))  # late job is a no-op
    assert (await client.get(f"/api/documents/{doc['id']}")).json()["status"] == "cancelled"
    r = await client.post(f"/api/documents/{doc['id']}/retry")
    assert r.status_code == 202 and r.json()["status"] == "queued"
    await ingest(uuid.UUID(client.enqueued[-1]))
    assert (await client.get(f"/api/documents/{doc['id']}")).json()["status"] == "ready"
    assert (await client.post(f"/api/documents/{doc['id']}/cancel")).status_code == 409


@pytest.mark.reuse
async def test_reupload_reuses_the_index_without_reading_again(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.ingestion import pipeline

    first = await _ready_doc(client)

    def read_again(*a: Any, **kw: Any) -> None:
        raise AssertionError("an identical upload was read again")

    monkeypatch.setattr(pipeline, "run_sandboxed", read_again)
    second = await _upload(client, sample_report())
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{second['id']}")).json()
    assert doc["status"] == "ready" and doc["page_count"] == first["page_count"]
    outline = [(await client.get(f"/api/documents/{d['id']}/outline")).json() for d in (first, second)]
    assert outline[0] == outline[1] and outline[1]
    from sqlalchemy import func, select

    from backend.core.db import get_sessionmaker
    from backend.core.models import Chunk, DocumentVersion

    async with get_sessionmaker()() as db:  # chunks (with their embeddings) came along too
        counts = [
            await db.scalar(
                select(func.count(Chunk.id))
                .join(DocumentVersion, DocumentVersion.id == Chunk.version_id)
                .where(DocumentVersion.document_id == uuid.UUID(d["id"]), Chunk.embedding.is_not(None))
            )
            for d in (first, second)
        ]
    assert counts[0] == counts[1] and counts[1]


async def test_abort_while_processing(client: Any) -> None:
    doc = await _upload(client, sample_report())
    await ingest(uuid.UUID(client.enqueued[-1]), should_abort=lambda: True)
    assert (await client.get(f"/api/documents/{doc['id']}")).json()["status"] == "cancelled"


async def test_cancelled_job_task_marks_cancelled_and_stops_reading(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # procrastinate aborts a running async job by cancelling its task; the reader thread must stop too.
    import threading
    import time

    from backend.ingestion import pipeline

    started, stopped = threading.Event(), threading.Event()

    def reading(fn: Any, *a: Any, check: Any, **kw: Any) -> Any:
        started.set()
        try:
            for _ in range(1000):
                check()
                time.sleep(0.01)
        finally:
            stopped.set()

    monkeypatch.setattr(pipeline, "run_sandboxed", reading)
    doc = await _upload(client, sample_report())
    task = asyncio.create_task(ingest(uuid.UUID(client.enqueued[-1])))
    assert await asyncio.to_thread(started.wait, 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (await client.get(f"/api/documents/{doc['id']}")).json()["status"] == "cancelled"
    assert await asyncio.to_thread(stopped.wait, 2)


async def test_stream_failure_retracts_unvalidated_text(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import engine
    from backend.core.errors import TransientError

    class Flaky:
        model_id = "flaky"

        async def stream_json(self, system: str, prompt: str, schema: object, usage: dict[str, Any], **kw: Any) -> Any:
            yield ("text", '{"status":"answered","segments":[{"text":"Unverified claim')
            raise TransientError("gemini 503")

    doc = await _ready_doc(client)
    monkeypatch.setattr(engine, "get_llm", lambda: Flaky())
    events = _sse((await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "revenue?"})).text)
    kinds = [k for k, _ in events]
    assert kinds.index("segment_retracted") < kinds.index("error")
    assert ("segment_retracted", {"segment": 0, "reason": "interrupted"}) in events
    assistant = (await client.get(f"/api/sessions/{doc['sid']}/messages")).json()[-1]
    assert assistant["status"] == "error" and assistant["segments"] == [] and assistant["content"] == ""
    assert assistant["error"].startswith("The AI model is busy right now.")


async def test_retrieval_failure_still_saves_a_readable_reply(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import engine

    async def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("embedder exploded")

    doc = await _ready_doc(client)
    monkeypatch.setattr(engine, "retrieve", broken)
    q = {"question": "What does section 2 say?"}
    events = _sse((await client.post(f"/api/sessions/{doc['sid']}/messages", json=q)).text)
    assert [k for k, _ in events] == ["meta", "error"]
    msgs = (await client.get(f"/api/sessions/{doc['sid']}/messages")).json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]  # every question gets a reply
    assert msgs[1]["id"] == events[0][1]["message_id"] and msgs[1]["status"] == "error"
    assert msgs[1]["error"] == events[1][1]["message"]
    assert "embedder" not in msgs[1]["error"]  # internals never reach the reader


def test_cors_origins_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import Settings

    monkeypatch.setenv("CORS_ORIGINS", "http://a.test, http://b.test")
    assert Settings().cors_origins == ["http://a.test", "http://b.test"]


async def test_mid_stream_failure_restarts_once(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import engine
    from backend.core.errors import TransientError
    from backend.llm.providers.fake import FakeProvider

    fake, calls = FakeProvider(), []

    class FlakyOnce:
        model_id = "flaky-once"

        async def stream_json(self, system: str, prompt: str, schema: Any, usage: dict[str, Any], **kw: Any) -> Any:
            if schema.__name__ == "AnswerOut":
                calls.append(1)
            if len(calls) == 1 and schema.__name__ == "AnswerOut":
                yield ("text", '{"status":"answered","segments":[{"text":"Partial')
                raise TransientError("503")
            async for d in fake.stream_json(system, prompt, schema, usage, **kw):
                yield d

    doc = await _ready_doc(client)
    monkeypatch.setattr(engine, "get_llm", lambda: FlakyOnce())
    events = _sse(
        (await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "third quarter revenue"})).text
    )
    kinds = [k for k, _ in events]
    assert "reset" in kinds and kinds[-1] == "done" and events[-1][1]["status"] == "answered"
    after = kinds[kinds.index("reset") :]
    assert "citation" in after and "segment_retracted" not in kinds


async def test_sessions_do_not_share_context(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import engine
    from backend.llm.providers.fake import FakeProvider

    prompts: list[str] = []
    fake = FakeProvider()

    class Spy:
        model_id = "spy"

        async def stream_json(self, system: str, prompt: str, schema: Any, usage: dict[str, Any], **kw: Any) -> Any:
            if schema.__name__ == "AnswerOut":  # the answer prompt, not routing or planning
                prompts.append(prompt)
            async for d in fake.stream_json(system, prompt, schema, usage, **kw):
                yield d

    doc = await _ready_doc(client)
    monkeypatch.setattr(engine, "get_llm", lambda: Spy())
    other = await _session(client, doc["id"])
    await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "zebra third quarter revenue?"})
    await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "and operating costs?"})
    await client.post(f"/api/sessions/{other}/messages", json={"question": "fourth quarter outlook?"})
    assert "zebra" in prompts[1]  # follow-up sees its own session's history
    assert "zebra" not in prompts[2]  # a new session on the same document starts clean
    assert len((await client.get(f"/api/sessions/{other}/messages")).json()) == 2

    listed = {x["id"]: x for x in (await client.get("/api/sessions")).json()}
    assert listed[doc["sid"]]["title"] == "zebra third quarter revenue?"
    assert listed[other]["document_title"] == "report"
    assert listed[other]["document_filename"] == "report.pdf"  # hover shows the extension
    assert list(listed)[0] == other  # most recently active first


async def test_rename_and_delete_session(client: Any) -> None:
    doc = await _ready_doc(client)
    await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "revenue?"})
    r = await client.patch(f"/api/sessions/{doc['sid']}", json={"title": "  Q3   numbers "})
    assert r.json()["title"] == "Q3 numbers"
    await _session(client, doc["id"])  # a second conversation about the same document
    r = await client.delete(f"/api/sessions/{doc['sid']}")
    assert r.status_code == 200 and r.json() == {"document_deleted": False}
    assert (await client.get(f"/api/sessions/{doc['sid']}/messages")).status_code == 404
    assert (await client.get(f"/api/documents/{doc['id']}")).json()["status"] == "ready"  # the other one uses it


async def test_deleting_the_last_conversation_erases_the_document(client: Any) -> None:
    from sqlalchemy import func, select

    from backend.core.db import get_sessionmaker
    from backend.core.models import AuditLog, Block, Chunk, DocumentVersion, Message
    from backend.storage import get_storage

    data = f"Region,Revenue\nWest,120\nEast,{uuid.uuid4().int % 1000}\n".encode()  # bytes no other test stores
    doc = await _ready_csv(client, data, "erase.csv")
    await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "What is the Revenue for West?"})
    async with get_sessionmaker()() as db:
        key, vid = (
            await db.execute(
                select(DocumentVersion.storage_key, DocumentVersion.id).where(DocumentVersion.document_id == doc["id"])
            )
        ).one()

    r = await client.delete(f"/api/sessions/{doc['sid']}")
    assert r.status_code == 200 and r.json() == {"document_deleted": True}
    assert (await client.get(f"/api/documents/{doc['id']}")).status_code == 404
    assert doc["id"] not in [d["id"] for d in (await client.get("/api/documents")).json()]
    async with get_sessionmaker()() as db:
        for model in (Block, Chunk, Message):
            assert await db.scalar(select(func.count()).select_from(model).where(model.version_id == vid)) == 0
        actions = list(await db.scalars(select(AuditLog.action).where(AuditLog.target == doc["id"])))
        assert "document.delete" in actions  # the record says it happened, with no content
    assert not await get_storage().exists(key)


async def test_deleting_a_conversation_while_its_document_is_processing_is_refused(client: Any) -> None:
    doc = await _upload(client, sample_report())
    sid = await _session(client, doc["id"])
    r = await client.delete(f"/api/sessions/{sid}")
    assert r.status_code == 409 and r.json()["error"]["code"] == "still_processing"
    assert (await client.get(f"/api/sessions/{sid}/messages")).status_code == 200  # nothing was deleted


async def test_outline_lists_headings(client: Any) -> None:
    doc = await _ready_doc(client)
    items = (await client.get(f"/api/documents/{doc['id']}/outline")).json()
    assert [(i["text"], i["page"]) for i in items] == [("Quarterly Report", 1), ("Outlook", 2)]
    assert items[0]["location"]["kind"] == "pdf"


def test_session_title_cuts_at_word_boundary() -> None:
    from backend.answering.engine import session_title

    assert session_title("short  question ") == "short question"
    t = session_title("word " * 40)
    assert t.endswith("…") and len(t) <= 81 and not t.endswith(" …")


async def test_models_endpoint_lists_env_choices(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "models_enabled", {"gemini-x": "low,high*", s.llm_answer_model: ""})
    monkeypatch.setattr(s, "llm_thinking_levels", ["LOW", "high"])
    body = (await client.get("/api/models")).json()
    assert [m["id"] for m in body["models"]] == [s.llm_answer_model, "gemini-x"]  # default first, no duplicates
    assert body["thinking_levels"] == ["low", "high"]
    assert body["max_question_chars"] == s.max_question_chars
    assert body["models"][0]["input_token_limit"] > 0


@pytest.mark.parametrize(
    "payload",
    [{"question": "q", "model": "not-enabled"}, {"question": "q", "thinking": "ultra"}, {"question": "x" * 5000}],
)
async def test_ask_rejects_options_outside_allow_lists(client: Any, payload: dict[str, Any]) -> None:
    doc = await _ready_doc(client)
    assert (await client.post(f"/api/sessions/{doc['sid']}/messages", json=payload)).status_code == 422


async def test_thinking_streams_and_persists(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import engine
    from backend.llm.providers.fake import FakeProvider

    seen: dict[str, Any] = {}
    fake = FakeProvider()

    class Spy:
        model_id = "spy"

        async def stream_json(self, system: str, prompt: str, schema: Any, usage: dict[str, Any], **kw: Any) -> Any:
            seen.update(kw)
            async for d in fake.stream_json(system, prompt, schema, usage, **kw):
                yield d

    doc = await _ready_doc(client)
    monkeypatch.setattr(engine, "get_llm", lambda: Spy())
    r = await client.post(
        f"/api/sessions/{doc['sid']}/messages", json={"question": "third quarter revenue", "thinking": "HIGH"}
    )
    events = _sse(r.text)
    assert seen == {"model": None, "thinking": "high"}
    assert events[0][1]["thinking"] == "high"
    kinds = [k for k, _ in events]
    assert kinds.index("thinking_delta") < kinds.index("text_delta")
    msg = (await client.get(f"/api/sessions/{doc['sid']}/messages")).json()[-1]
    assert msg["reasoning"] == "Looking for the passage that answers the question."
    assert msg["thinking_level"] == "high" and msg["thinking_ms"] is not None

    await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "revenue?", "thinking": "off"})
    assert seen["thinking"] is None


async def test_unsupported_option_is_explained(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import engine
    from backend.llm.base import UnsupportedOption

    class Picky:
        model_id = "picky"

        async def stream_json(self, *a: Any, **kw: Any) -> Any:
            raise UnsupportedOption("picky rejected this request: thinking level xhigh is not supported.")
            yield  # pragma: no cover

    doc = await _ready_doc(client)
    monkeypatch.setattr(engine, "get_llm", lambda: Picky())
    events = _sse((await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "revenue?"})).text)
    assert events[-1][0] == "error" and events[-1][1]["code"] == "unsupported_option"
    assert "xhigh" in events[-1][1]["message"]


@pytest.mark.parametrize(
    ("level", "supported", "want"),
    [
        ("minimal", ["low", "medium", "high"], "low"),
        ("xhigh", ["low", "medium", "high"], "high"),
        ("xhigh", ["minimal", "low", "medium", "high"], "high"),
        ("medium", ["low", "high"], "low"),  # tie goes to the cheaper level
        ("high", ["low", "medium", "high", "xhigh"], "high"),
    ],
)
def test_clamp_level(level: str, supported: list[str], want: str) -> None:
    from backend.core.config import clamp_level

    assert clamp_level(level, supported) == want


def test_per_model_thinking_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import Settings

    monkeypatch.setenv("MODELS_ENABLED", '{"neon": "low,medium,high*,xhigh", "lite": "minimal*,low,medium,high"}')
    monkeypatch.setenv("LLM_THINKING_LEVELS", "minimal,low,medium,high")  # global list still caps levels
    s = Settings()
    assert s.thinking_for("neon") == (["low", "medium", "high"], "high")
    assert s.thinking_for("lite") == (["minimal", "low", "medium", "high"], "minimal")
    assert s.thinking_for("unlisted") == (["minimal", "low", "medium", "high"], "medium")


async def test_models_and_ask_use_per_model_levels(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import engine
    from backend.core.config import get_settings
    from backend.llm.providers.fake import FakeProvider

    s = get_settings()
    monkeypatch.setattr(s, "models_enabled", {"capped": "low,medium*,high"})
    by_id = {m["id"]: m for m in (await client.get("/api/models")).json()["models"]}
    assert by_id["capped"]["thinking_levels"] == ["low", "medium", "high"]
    assert by_id["capped"]["default_thinking"] == "medium"

    seen: list[str | None] = []
    fake = FakeProvider()

    class Spy:
        model_id = "spy"

        async def stream_json(self, system: str, prompt: str, schema: Any, usage: dict[str, Any], **kw: Any) -> Any:
            if schema.__name__ == "AnswerOut":
                seen.append(kw["thinking"])
            async for d in fake.stream_json(system, prompt, schema, usage, **kw):
                yield d

    doc = await _ready_doc(client)
    monkeypatch.setattr(engine, "get_llm", lambda: Spy())
    url = f"/api/sessions/{doc['sid']}/messages"
    await client.post(url, json={"question": "revenue?", "model": "capped", "thinking": "xhigh"})
    await client.post(url, json={"question": "revenue?", "model": "capped", "thinking": "minimal"})
    await client.post(url, json={"question": "revenue?", "model": "capped"})
    assert seen == ["high", "low", "medium"]


NOTES_MD = (
    "# Field notes\n\nThe pump station runs on a 48 volt battery bank.\n\n"
    "## Maintenance\n\nReplace the intake filter every 90 days.\n"
)


async def test_markdown_upload_ingest_ask_cite(client: Any) -> None:
    doc = await _upload(client, NOTES_MD.encode(), "notes.md")
    assert doc["format"] == "markdown"
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "ready", doc
    assert doc["page_count"] is None and doc["extent"] == "7 lines"

    r = await client.get(doc["file_url"])
    assert r.headers["content-type"].startswith("text/markdown") and r.content == NOTES_MD.encode()

    items = (await client.get(f"/api/documents/{doc['id']}/outline")).json()
    assert [(i["text"], i["ref"]) for i in items] == [("Field notes", "line 1"), ("Maintenance", "line 5")]

    sid = await _session(client, doc["id"])
    r = await client.post(
        f"/api/sessions/{sid}/messages", json={"question": "How often is the intake filter replaced?"}
    )
    events = _sse(r.text)
    cite = next(d["citation"] for k, d in events if k == "citation")
    assert cite["block_id"].startswith("md:7:")
    assert cite["location"]["kind"] == "text" and cite["ref"] == "line 7" and cite["page"] is None
    region = cite["location"]["regions"][0]
    assert NOTES_MD[region["char_start"] : region["char_end"]] == cite["quote"]
    assert events[-1][1]["status"] == "answered"


async def test_text_file_with_binary_content_is_rejected(client: Any) -> None:
    r = await client.post(
        "/api/documents", params={"filename": "a.txt"}, content=b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "type_mismatch"


async def test_undecodable_text_fails_gracefully(client: Any) -> None:
    # Passes the head sniff (valid UTF-8 start), fails the full parse test later in the file.
    doc = await _upload(client, b"fine start\n" * 500 + b"\x81\x8d broken tail", "log.txt")
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "failed" and doc["error"]["code"] == "unsupported_encoding"


async def test_formats_endpoint(client: Any) -> None:
    got = (await client.get("/api/formats")).json()
    assert [(f["name"], f["extensions"]) for f in got] == [
        ("pdf", [".pdf"]),
        ("text", [".txt"]),
        ("markdown", [".md", ".markdown"]),
        ("docx", [".docx"]),
        ("csv", [".csv", ".tsv"]),
        ("xlsx", [".xlsx"]),
        ("json", [".json", ".jsonc"]),
        ("jsonl", [".jsonl", ".ndjson"]),
        ("xml", [".xml", ".xsd", ".xsl", ".rss", ".atom", ".gpx", ".kml", ".plist"]),
        ("pptx", [".pptx"]),
        ("image", [".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".gif", ".bmp", ".heic", ".heif"]),
        ("video", [".mp4", ".mov", ".m4v", ".webm", ".mkv"]),
        ("audio", [".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".webm"]),
    ]


async def test_disabled_format_is_hidden_and_refused(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings

    monkeypatch.setattr(get_settings(), "enabled_features", {"xml": False})
    assert "xml" not in [f["name"] for f in (await client.get("/api/formats")).json()]
    r = await client.post("/api/documents", params={"filename": "feed.xml"}, content=b"<r/>")
    assert r.status_code == 422 and r.json()["error"]["code"] == "format_disabled"


async def test_docx_upload_ingest_ask_cite(client: Any) -> None:
    from backend.tests.docxgen import _paragraph_texts, sample_agreement

    data = sample_agreement()
    doc = await _upload(client, data, "msa.docx")
    assert doc["format"] == "docx"
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "ready", doc
    assert doc["page_count"] is None and doc["extent"].endswith(" words")

    r = await client.get(doc["file_url"])
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats") and r.content == data

    items = (await client.get(f"/api/documents/{doc['id']}/outline")).json()
    assert ("1. Scope", "paragraph 3") in [(i["text"], i["ref"]) for i in items]

    sid = await _session(client, doc["id"])
    r = await client.post(f"/api/sessions/{sid}/messages", json={"question": "What is the monthly fee?"})
    events = _sse(r.text)
    cite = next(d["citation"] for k, d in events if k == "citation")
    assert cite["block_id"].startswith("docx:") and cite["location"]["kind"] == "docx" and cite["page"] is None
    assert cite["ref"].startswith(("paragraph", "table"))
    paras = _paragraph_texts(data)
    got = " ".join(paras[g["para"]][g["char_start"] : g["char_end"]] for g in cite["location"]["regions"])
    assert got and got in cite["quote"].replace(" | ", " ").replace("\n", " ") or cite["quote"].startswith(got)
    assert events[-1][1]["status"] == "answered"


async def test_renamed_zip_as_docx_fails_gracefully(client: Any) -> None:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("notes.txt", "not a word file")
    doc = await _upload(client, buf.getvalue(), "notes.docx")
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "failed" and doc["error"]["code"] == "type_mismatch"


async def _ready_csv(client: Any, data: bytes, name: str = "orders.csv") -> dict[str, Any]:
    doc = await _upload(client, data, name)
    assert doc["format"] == "csv"
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "ready", doc
    return {**doc, "sid": await _session(client, doc["id"])}


async def test_csv_upload_ingest_ask_cites_computed_result(client: Any) -> None:
    from backend.tests.csvgen import sample_orders

    data = sample_orders()
    doc = await _ready_csv(client, data)
    assert doc["page_count"] is None and doc["extent"] == "120 rows, 11 columns"
    r = await client.get(doc["file_url"])
    assert r.headers["content-type"].startswith("text/csv") and r.content == data

    r = await client.post(
        f"/api/sessions/{doc['sid']}/messages", json={"question": "What is the sum of Units for West?"}
    )
    events = _sse(r.text)
    cites = [d["citation"] for k, d in events if k == "citation"]
    assert cites and all(c["location"]["kind"] == "csv" and c["page"] is None for c in cites)
    cite = cites[0]
    assert cite["block_id"].startswith("csvq:")  # the computed result, not a guess from rows
    assert cite["ref"] == "47 rows, Region and Units" and cite["location"]["rows"] == 47
    done = events[-1][1]
    assert done["status"] == "answered" and done["usage"]["computed"]["queries"] == 1
    assert done["usage"]["computed"]["results"] == 1

    # History keeps the validated citation; the computed block itself is never stored.
    msgs = (await client.get(f"/api/sessions/{doc['sid']}/messages")).json()
    assert msgs[-1]["segments"][0]["citations"][0]["block_id"] == cite["block_id"]


async def test_csv_lookup_without_computation_cites_rows(client: Any) -> None:
    from backend.tests.csvgen import sample_orders

    doc = await _ready_csv(client, sample_orders())
    r = await client.post(
        f"/api/sessions/{doc['sid']}/messages", json={"question": "Which order mentions warranty ticket?"}
    )
    events = _sse(r.text)
    cite = next(d["citation"] for k, d in events if k == "citation")
    assert cite["block_id"].startswith("csv:") and cite["location"]["kind"] == "csv"
    assert events[-1][1]["usage"]["computed"]["queries"] == 0


async def test_csv_planning_failure_still_answers(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import computed
    from backend.tests.csvgen import sample_orders

    doc = await _ready_csv(client, sample_orders())

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("sandbox down")

    monkeypatch.setattr(computed, "run_sandboxed", broken)
    r = await client.post(
        f"/api/sessions/{doc['sid']}/messages", json={"question": "What is the sum of Units for West?"}
    )
    events = _sse(r.text)
    done = events[-1]
    assert done[0] == "done" and done[1]["usage"]["computed"]["error"] == "RuntimeError"
    assert all(d["citation"]["block_id"].startswith("csv:") for k, d in events if k == "citation")


async def test_tsv_and_binary_csv(client: Any) -> None:
    doc = await _ready_csv(client, b"id\tname\n1\talpha\n2\tbeta\n", "items.tsv")
    assert doc["extent"] == "2 rows, 2 columns"
    r = await client.post("/api/documents", params={"filename": "photo.csv"}, content=b"\x89PNG\r\n\x1a\n\x00\x00")
    assert r.status_code == 422 and r.json()["error"]["code"] == "type_mismatch"


async def test_malformed_csv_fails_gracefully(client: Any) -> None:
    doc = await _upload(client, b'a,b\n"never closed,1\n2,3\n', "broken.csv")
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "failed" and doc["error"]["code"] == "malformed_csv"
    assert "never closed" in doc["error"]["message"]


async def test_xlsx_upload_renditions_ask_cites_computed_formula_result(client: Any) -> None:
    import gzip

    from backend.tests.xlsxgen import sample_workbook

    data = sample_workbook()
    doc = await _upload(client, data, "fernleaf.xlsx")
    assert doc["format"] == "xlsx"
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "ready" and doc["extent"] == "3 sheets, 72 rows"
    assert doc["renditions_url"] == f"/api/documents/{doc['id']}/renditions"

    r = await client.get(f"{doc['renditions_url']}/sheet-1.json")
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
    sheet = json.loads(gzip.decompress(r.content)) if r.content[:2] == b"\x1f\x8b" else r.json()
    assert sheet["name"] == "Summary" and "4:1" in sheet["computed"]
    assert (await client.get(f"{doc['renditions_url']}/nope.json")).status_code == 404

    sid = await _session(client, doc["id"])
    r = await client.post(f"/api/sessions/{sid}/messages", json={"question": "What is the total Revenue for West?"})
    events = _sse(r.text)
    cites = [d["citation"] for k, d in events if k == "citation"]
    assert cites and all(c["location"]["kind"] == "xlsx" for c in cites)
    done = events[-1][1]
    computed = done["usage"]["computed"]
    assert done["status"] == "answered" and (computed["queries"], computed["results"]) == (1, 1)


async def test_deleting_an_xlsx_removes_its_renditions(client: Any) -> None:
    from sqlalchemy import select

    from backend.core.db import get_sessionmaker
    from backend.core.models import DocumentVersion
    from backend.storage import get_storage
    from backend.tests.xlsxgen import XSheet, build

    s = XSheet("S")
    s.set("A1", "Name")
    s.set("B1", "Value")
    s.set("A2", "only this test")
    s.set("B2", uuid.uuid4().int % 10_000)  # bytes (and renditions) no other test stores
    doc = await _upload(client, build([s]), "erase.xlsx")
    await ingest(uuid.UUID(client.enqueued[-1]))
    sid = await _session(client, doc["id"])
    async with get_sessionmaker()() as db:
        meta = await db.scalar(select(DocumentVersion.meta).where(DocumentVersion.document_id == doc["id"]))
    assert meta is not None
    keys = list(meta["renditions"].values())
    assert keys and all([await get_storage().exists(k) for k in keys])
    r = await client.delete(f"/api/sessions/{sid}")
    assert r.json() == {"document_deleted": True}
    assert not any([await get_storage().exists(k) for k in keys])


async def test_password_protected_xlsx_fails_gracefully(client: Any) -> None:
    from backend.extraction.ooxml import CFB_MAGIC

    doc = await _upload(client, CFB_MAGIC + b"\x00" * 1024, "locked.xlsx")
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "failed" and doc["error"]["code"] == "encrypted"
    assert "password" in doc["error"]["message"]


async def test_stopped_answer_is_recorded_without_unverified_text(client: Any) -> None:
    from backend.answering.engine import answer_stream
    from backend.core.config import get_settings

    doc = await _ready_doc(client)
    s = get_settings()
    me = Principal(s.local_owner_id, s.local_workspace_id, "local")
    stream = cast(
        AsyncGenerator[dict[str, Any]],
        answer_stream(me, uuid.UUID(doc["sid"]), "What was third quarter revenue?", None, None),
    )
    async for e in stream:
        if e["event"] == "text_delta":
            break  # the reader presses Stop while text is streaming, before its citations validate
    await stream.aclose()

    hist = (await client.get(f"/api/sessions/{doc['sid']}/messages")).json()
    assert [(m["role"], m["status"]) for m in hist] == [("user", "complete"), ("assistant", "stopped")]
    assert hist[1]["segments"] == [] and hist[1]["content"] == ""  # streamed-but-unverified text is not kept
    assert hist[1]["followups"] is None


def test_config_json_is_valid_and_env_overrides_it(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import _CONFIG_JSON, Settings

    monkeypatch.setenv("EVERYDOC_CONFIG_FILE", str(_CONFIG_JSON))
    s = Settings()
    assert s.models_enabled and s.llm_answer_model in s.allowed_models
    for model in s.allowed_models:
        levels, default = s.thinking_for(model)
        assert levels and default in levels, model
    assert isinstance(s.web_search_enabled, bool) and isinstance(s.langsmith_tracing, bool)
    monkeypatch.setenv("APP_ENV", "staging")  # an env var still wins over config.json
    assert Settings().app_env == "staging"


class _Engine:
    name = "Test search"

    def __init__(self, fail: str | None = None) -> None:
        self.fail, self.queries = fail, []  # type: ignore[var-annotated]

    async def search(self, query: str, max_results: int) -> list[Any]:
        from backend.websearch.base import SearchHit, SearchUnavailable

        self.queries.append(query)
        if self.fail:
            raise SearchUnavailable(self.fail)
        return [
            SearchHit(
                "Zebra facts",
                "https://example.org/zebra",
                "example.org",
                "Plains zebras migrate up to 500 km each year across the Serengeti.",
            )
        ]


def _use_engine(monkeypatch: pytest.MonkeyPatch, engine: _Engine) -> _Engine:
    from backend.answering import engine as answer_engine
    from backend.core.config import get_settings

    monkeypatch.setattr(answer_engine, "get_web_search", lambda: engine)
    monkeypatch.setattr(get_settings(), "web_search_enabled", True)
    return engine


async def test_web_lookup_runs_when_document_cannot_answer(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    doc = await _ready_doc(client)
    engine = _use_engine(monkeypatch, _Engine())
    r = await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "zebra migration patterns"})
    events = _sse(r.text)
    kinds = [k for k, _ in events]
    assert kinds.index("web_searching") < kinds.index("web") < kinds.index("done")
    web = dict(events)["web"]
    assert web["status"] == "answered" and web["query"] == "zebra migration patterns"
    assert web["segments"][0]["sources"] == [0] and web["sources"][0]["uri"].startswith("https://")
    assert "500 km" in web["segments"][0]["text"] and web["engine"] == "Test search"
    assert engine.queries == ["zebra migration patterns"]
    assert events[-1][1]["usage"]["web_engine"] == "Test search"
    assert events[-1][1]["status"] == "insufficient_evidence"  # the document answer is still an abstention
    assert not any(k == "citation" for k in kinds)  # web text never becomes a document citation

    hist = (await client.get(f"/api/sessions/{doc['sid']}/messages")).json()
    assert hist[1]["web"]["status"] == "answered" and hist[1]["segments"] == []


async def test_web_lookup_off_by_flag_and_skipped_when_answered(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    doc = await _ready_doc(client)
    url = f"/api/sessions/{doc['sid']}/messages"
    kinds = [k for k, _ in _sse((await client.post(url, json={"question": "zebra migration patterns"})).text)]
    assert "web_searching" not in kinds  # flag off (the default)
    engine = _use_engine(monkeypatch, _Engine())
    kinds = [k for k, _ in _sse((await client.post(url, json={"question": "What was third quarter revenue?"})).text)]
    assert "citation" in kinds and "web_searching" not in kinds  # answered from the document, no web query
    assert engine.queries == []


async def test_no_web_lookup_for_questions_about_table_rows(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import computed

    doc = await _ready_csv(client, b"Q,R\n1,2\n3,4\n", "tiny.csv")
    engine = _use_engine(monkeypatch, _Engine())

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("sandbox down")

    monkeypatch.setattr(computed, "run_sandboxed", broken)  # the plan has a query, but nothing gets computed
    url = f"/api/sessions/{doc['sid']}/messages"
    events = _sse((await client.post(url, json={"question": "What is the sum of Q?"})).text)
    kinds = [k for k, _ in events]
    done = events[-1][1]
    assert done["status"] == "insufficient_evidence" and done["usage"]["computed"]["queries"] == 1
    assert "web_searching" not in kinds and engine.queries == []  # the web can't know this file's rows

    # A question the planner doesn't turn into a query still falls back to the web.
    events = _sse((await client.post(url, json={"question": "zebra migration patterns"})).text)
    assert "web_searching" in [k for k, _ in events] and engine.queries == ["zebra migration patterns"]


async def test_web_lookup_needs_the_models_query(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import engine as answer_engine
    from backend.answering.web import web_lookup as real

    doc = await _ready_doc(client)
    engine = _use_engine(monkeypatch, _Engine())
    url = f"/api/sessions/{doc['sid']}/messages"
    events = _sse((await client.post(url, json={"question": "What does section 9 say about zebras?"})).text)
    assert events[-1][1]["status"] == "insufficient_evidence"
    assert "web_searching" not in [k for k, _ in events] and engine.queries == []  # no web_query: no raw search

    asked: list[str] = []

    async def spy(llm: Any, eng: Any, question: str, *args: Any) -> Any:
        asked.append(question)
        return await real(llm, eng, question, *args)

    monkeypatch.setattr(answer_engine, "web_lookup", spy)
    await client.post(url, json={"question": "zebra herds"})
    await client.post(url, json={"question": "and migration routes"})
    assert asked[-1] == "zebra herds migration routes"  # the web answer sees the follow-up's standalone form


async def test_web_lookup_failure_degrades(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _use_engine(monkeypatch, _Engine(fail="Web search quota is used up for now."))
    doc = await _ready_doc(client)
    events = _sse((await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "zebra herds"})).text)
    web = dict(events)["web"]
    assert web["status"] == "unavailable" and "quota" in web["note"] and web["segments"] == []
    assert events[-1][0] == "done" and events[-1][1]["status"] == "insufficient_evidence"


# --- admin ----------------------------------------------------------------------------------------------------


async def test_admin_delete_document_removes_everything(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy import func, select

    from backend.core.config import get_settings
    from backend.core.db import get_sessionmaker
    from backend.core.models import Block, ChatSession, Chunk, DocumentVersion, Message
    from backend.storage import get_storage

    data = f"Region,Revenue\nWest,120\nEast,{uuid.uuid4().int % 1000}\n".encode()  # bytes no other test stores
    doc = await _ready_csv(client, data, "admin.csv")
    twin = await _ready_csv(client, data, "admin.csv")  # same bytes: shares the stored file
    await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "What is the Revenue for West?"})
    url = f"/api/admin/documents/{doc['id']}"

    assert (await client.delete(url)).status_code == 404  # ADMIN_TOKEN unset: the endpoint doesn't exist
    monkeypatch.setattr(get_settings(), "admin_token", "s3cret")
    assert (await client.delete(url)).status_code == 403
    assert (await client.delete(url, headers={"X-Admin-Token": "wrong"})).status_code == 403
    assert (await client.get(f"/api/documents/{doc['id']}")).status_code == 200

    async with get_sessionmaker()() as db:
        key, vid = (
            await db.execute(
                select(DocumentVersion.storage_key, DocumentVersion.id).where(DocumentVersion.document_id == doc["id"])
            )
        ).one()
        for model in (Block, Chunk, Message):  # there is something to delete
            assert await db.scalar(select(func.count()).select_from(model).where(model.version_id == vid))
    assert await get_storage().exists(key)

    admin = {"X-Admin-Token": "s3cret"}
    assert (await client.delete(url, headers=admin)).status_code == 204
    assert (await client.get(f"/api/documents/{doc['id']}")).status_code == 404
    assert (await client.delete(url, headers=admin)).status_code == 404
    async with get_sessionmaker()() as db:
        assert not await db.scalar(select(func.count()).where(DocumentVersion.document_id == doc["id"]))
        assert not await db.scalar(select(func.count()).where(ChatSession.document_id == doc["id"]))
        for model in (Block, Chunk, Message):
            assert await db.scalar(select(func.count()).select_from(model).where(model.version_id == vid)) == 0
    assert await get_storage().exists(key)  # the twin still uses these bytes

    assert (await client.delete(f"/api/admin/documents/{twin['id']}", headers=admin)).status_code == 204
    assert not await get_storage().exists(key)  # last reference gone: the file goes too


async def test_admin_delete_refuses_a_document_still_processing(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings

    monkeypatch.setattr(get_settings(), "admin_token", "s3cret")
    doc = await _upload(client, sample_report())
    r = await client.delete(f"/api/admin/documents/{doc['id']}", headers={"X-Admin-Token": "s3cret"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "still_processing"


async def _ready(client: Any, data: bytes, name: str, fmt: str) -> dict[str, Any]:
    doc = await _upload(client, data, name)
    assert doc["format"] == fmt
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "ready", doc
    return {**doc, "sid": await _session(client, doc["id"])}


async def test_json_upload_ingest_ask_cites_computed_result(client: Any) -> None:
    from backend.tests.jsongen import sample_store

    data = sample_store()
    doc = await _ready(client, data, "store.json", "json")
    assert doc["page_count"] is None and doc["extent"] == "83 lines"
    r = await client.get(doc["file_url"])
    assert r.headers["content-type"].startswith("application/json") and r.content == data

    r = await client.post(
        f"/api/sessions/{doc['sid']}/messages", json={"question": "What is the total stock of Tents?"}
    )
    events = _sse(r.text)
    cite = next(d["citation"] for k, d in events if k == "citation")
    assert cite["block_id"].startswith("jsonq:") and cite["location"]["kind"] == "json"
    assert cite["ref"].startswith("$.products[") and cite["location"]["regions"][0]["keys"] == ["category", "stock"]
    assert events[-1][1]["usage"]["computed"]["queries"] == 1


async def test_json_config_without_arrays_skips_planning(client: Any) -> None:
    data = b'{\n  // app settings\n  "theme": {"mode": "dark", "accent": "teal"},\n  "retries": 3,\n}\n'
    doc = await _ready(client, data, "settings.jsonc", "json")
    r = await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "Which accent colour (teal?)"})
    events = _sse(r.text)
    cite = next(d["citation"] for k, d in events if k == "citation")
    assert cite["block_id"].startswith("json:") and cite["ref"].startswith("$.theme")
    assert "computed" not in events[-1][1]["usage"]  # no arrays of objects: no planning call


async def test_jsonl_upload_and_malformed_json(client: Any) -> None:
    lines = b"".join(b'{"id": %d, "ms": %d}\n' % (i, i * 10) for i in range(5))
    doc = await _ready(client, lines, "log.jsonl", "jsonl")
    assert doc["extent"] == "5 records"
    doc = await _upload(client, b'{"a": [1, 2,, 3]}', "broken.json")
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "failed" and doc["error"]["code"] == "malformed_json"
    assert "line 1, column 13" in doc["error"]["message"]
    r = await client.post("/api/documents", params={"filename": "photo.json"}, content=b"\x89PNG\r\n\x1a\n\x00\x00")
    assert r.status_code == 422 and r.json()["error"]["code"] == "type_mismatch"


async def test_xml_upload_ingest_ask_cites_computed_result(client: Any) -> None:
    from backend.tests.xmlgen import sample_catalogue

    data = sample_catalogue()
    doc = await _ready(client, data, "catalogue.xml", "xml")
    assert doc["page_count"] is None and doc["extent"] == "71 lines"
    r = await client.get(doc["file_url"])
    assert r.headers["content-type"].startswith("application/xml") and r.content == data

    r = await client.post(
        f"/api/sessions/{doc['sid']}/messages", json={"question": "What is the total stock of Herbs?"}
    )
    events = _sse(r.text)
    cite = next(d["citation"] for k, d in events if k == "citation")
    assert cite["block_id"].startswith("xmlq:") and cite["location"]["kind"] == "xml"
    assert cite["ref"].startswith("/catalogue/seeds/seed[") and cite["location"]["regions"][0]["keys"] == [
        "category",
        "stock",
    ]
    assert events[-1][1]["usage"]["computed"]["queries"] == 1


async def test_xml_prose_and_refused_entities(client: Any) -> None:
    from backend.tests.xmlgen import sample_article

    doc = await _ready(client, sample_article(), "article.xml", "xml")
    r = await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "Which crops self-pollinate?"})
    events = _sse(r.text)
    cite = next(d["citation"] for k, d in events if k == "citation")
    assert cite["block_id"].startswith("xml:") and cite["ref"].startswith("/article/")
    assert "computed" not in events[-1][1]["usage"]  # no repeated records: no planning call
    bomb = b'<!DOCTYPE l [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><l>&b;</l>'
    doc = await _upload(client, bomb, "bomb.xml")
    await ingest(uuid.UUID(client.enqueued[-1]))
    doc = (await client.get(f"/api/documents/{doc['id']}")).json()
    assert doc["status"] == "failed" and doc["error"]["code"] == "dtd_entities"


async def test_pptx_upload_ingest_ask_cites_slide(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import gzip

    from backend.tests.pptxgen import sample_deck

    monkeypatch.setenv("SOFFICE_PATH", "/nonexistent/soffice")  # fallback view: no render, deck.json only
    doc = await _ready(client, sample_deck(), "review.pptx", "pptx")
    session = next(s for s in (await client.get("/api/sessions")).json() if s["id"] == doc["sid"])
    assert session["document_format"] == "pptx"  # drives the file icon beside the conversation
    assert doc["page_count"] == 6 and doc["extent"] == "6 slides" and doc["renditions_url"]
    r = await client.get(f"{doc['renditions_url']}/deck.json")
    assert r.headers["content-encoding"] == "gzip"
    deck = json.loads(r.content if r.content[:1] == b"{" else gzip.decompress(r.content))
    assert len(deck["slides"]) == 6 and deck["rendered"] is False
    assert (await client.get(f"{doc['renditions_url']}/slides.pdf")).status_code == 404

    r = await client.post(
        f"/api/sessions/{doc['sid']}/messages", json={"question": "How many hours did volunteers log?"}
    )
    events = _sse(r.text)
    cite = next(d["citation"] for k, d in events if k == "citation")
    assert cite["location"]["kind"] == "pptx" and cite["ref"] == "slide 2" and cite["location"]["regions"][0]["box"]

    r = await client.post(
        f"/api/sessions/{doc['sid']}/messages", json={"question": "What is the total Amount of Donors?"}
    )
    assert _sse(r.text)[-1][1]["usage"]["computed"]["queries"] == 1  # the slide table is planned over


async def test_pptx_rendered_slides_are_served_with_ranges(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.extraction.formats.pptx import extractor
    from backend.extraction.formats.pptx.render import Rendered
    from backend.tests.pdfgen import Page, make_pdf
    from backend.tests.pptxgen import Box, SlideSpec, make_pptx

    pdf = make_pdf([Page([], media=(0, 0, 960, 540))])
    # A fake render can't reach the sandbox child (it imports modules afresh): extract in-process here.
    monkeypatch.setattr(extractor, "render_pdf", lambda path: Rendered(pdf, "", "fake"))
    import backend.ingestion.pipeline as pipeline

    monkeypatch.setattr(pipeline, "run_sandboxed", lambda fn, *a, **kw: fn(*a))
    doc = await _ready(client, make_pptx([SlideSpec([Box("title", paras=["Only slide"])])]), "one.pptx", "pptx")
    url = f"{doc['renditions_url']}/slides.pdf"
    r = await client.get(url)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content == pdf
    assert "content-encoding" not in r.headers
    r = await client.get(url, headers={"Range": "bytes=0-7"})
    assert r.status_code == 206 and r.content == pdf[:8]


async def test_small_talk_is_answered_by_the_router_without_waiting_for_retrieval(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.answering import engine

    async def slow(*_: Any, **__: Any) -> Any:
        await asyncio.sleep(60)  # the speculative search must be cancelled, not awaited

    doc = await _ready_doc(client)
    monkeypatch.setattr(engine, "retrieve", slow)
    events = _sse((await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "Thanks!"})).text)
    assert [k for k, _ in events] == ["meta", "text_delta", "done"]
    assert events[0][1]["route"] == "small_talk" and events[2][1]["status"] == "answered"
    intent = events[2][1]["usage"]["intent"]
    assert intent["intent"] == "small_talk" and intent["model"] == get_settings().llm_fast_model
    assert events[2][1]["usage"]["total_ms"] < 5000
    msgs = (await client.get(f"/api/sessions/{doc['sid']}/messages")).json()
    assert msgs[-1]["content"].startswith("Hello!") and msgs[-1]["segments"][0]["citations"] == []


async def test_follow_up_is_searched_as_a_standalone_question(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import engine
    from backend.retrieval.retriever import retrieve as real

    searched: list[str] = []

    async def spy(db: Any, principal: Any, version_id: Any, q: str, *rest: Any) -> Any:
        searched.append(q)
        return await real(db, principal, version_id, q, *rest)

    doc = await _ready_doc(client)
    monkeypatch.setattr(engine, "retrieve", spy)
    url = f"/api/sessions/{doc['sid']}/messages"
    await client.post(url, json={"question": "third quarter revenue?"})
    events = _sse((await client.post(url, json={"question": "and operating costs?"})).text)
    assert events[-1][1]["usage"]["intent"]["intent"] == "follow_up"
    assert searched[-1] == "third quarter revenue? operating costs?"  # the fake router's restatement
    assert events[-1][1]["status"] == "answered"


async def test_routing_failure_answers_as_a_document_question(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import engine
    from backend.llm.providers.fake import FakeProvider

    fake = FakeProvider()

    class BrokenRouter:
        model_id = "broken-router"

        async def stream_json(self, system: str, prompt: str, schema: Any, usage: dict[str, Any], **kw: Any) -> Any:
            if schema.__name__ == "IntentOut":
                await asyncio.sleep(60)  # never answers: the timeout must route it as a document question
            async for d in fake.stream_json(system, prompt, schema, usage, **kw):
                yield d

    doc = await _ready_doc(client)
    monkeypatch.setattr(engine, "get_llm", lambda: BrokenRouter())
    monkeypatch.setattr(get_settings(), "intent_timeout_s", 0.2)
    events = _sse(
        (await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "third quarter revenue"})).text
    )
    done = events[-1][1]
    assert done["usage"]["intent"] == {
        **done["usage"]["intent"],
        "intent": "document_question",
        "error": "TimeoutError",
    }
    assert any(k == "citation" for k, _ in events)  # answered from the document as usual


async def test_table_planning_runs_on_the_fast_model(client: Any) -> None:
    from backend.tests.csvgen import sample_orders

    doc = await _ready_csv(client, sample_orders())
    r = await client.post(
        f"/api/sessions/{doc['sid']}/messages", json={"question": "What is the sum of Units for West?"}
    )
    usage = _sse(r.text)[-1][1]["usage"]
    assert usage["computed"]["model"] == get_settings().llm_fast_model and usage["computed"]["queries"] == 1


async def test_image_upload_ingest_ask_cites_vision_reading(client: Any) -> None:
    from backend.tests.ocrgen import save, scribble, text_page

    img, _ = text_page(["Board minutes for 30 November 2026", "Signature:"], size=(1200, 600))
    scribble(img, 260, 190)
    doc = await _ready(client, save(img, "PNG"), "minutes.png", "image")
    assert doc["extent"] == "1,200 × 600 px" and doc["page_count"] == 1 and doc["renditions_url"]
    r = await client.get(doc["file_url"])
    assert r.headers["content-type"] == "application/octet-stream"  # the browser never renders the original
    r = await client.get(f"{doc['renditions_url']}/page-1.webp")
    assert (
        r.headers["content-type"] == "image/webp" and "content-encoding" not in r.headers and r.content[:4] == b"RIFF"
    )
    r = await client.get(f"{doc['renditions_url']}/ocr.json")
    assert r.headers["content-encoding"] == "gzip"

    r = await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "Who approved the minutes?"})
    cite = next(d["citation"] for k, d in _sse(r.text) if k == "citation")
    # The fake vision model read the scribble as "Approved by the board": cited, located, flagged as an AI reading.
    assert cite["location"]["kind"] == "image" and cite["ref"] == "the image"
    assert "ai_vision" in cite["flags"] and cite["location"]["regions"][0]["rects"]


async def test_scanned_pdf_upload_is_ocrd_and_cited(client: Any) -> None:
    from backend.tests.ocrgen import scanned_pdf, text_page

    img, _ = text_page(["The deposit is held by Heron Quay Lettings for twelve months"], size=(1275, 1650))
    doc = await _ready(client, scanned_pdf([img]), "scan.pdf", "pdf")
    r = await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "Who holds the deposit?"})
    cite = next(d["citation"] for k, d in _sse(r.text) if k == "citation")
    assert cite["location"]["kind"] == "pdf" and cite["page"] == 1 and cite["location"]["regions"][0]["rects"]
    assert "ai_vision" not in cite["flags"]


async def test_audio_upload_ingest_ask_cites_a_timed_speaker_turn(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil
    from pathlib import Path

    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    import backend.ingestion.pipeline as pipeline
    from backend.tests.audiogen import FakeDiarizer, FakeRecogniser, energy_spans, tones
    from backend.transcription import diarize, engine, models
    from backend.transcription.types import SpeakerTurn

    # Fake engines can't reach the sandbox child (it imports modules afresh): extract in-process here.
    monkeypatch.setattr(pipeline, "run_sandboxed", lambda fn, *a, **kw: fn(*a))
    monkeypatch.setattr(engine, "speech_spans", energy_spans)
    rec = FakeRecogniser(["The kickoff is on Monday.", "The deposit is 2,500 pounds, paid by Heron Quay."])
    monkeypatch.setattr(engine, "Parakeet", lambda: rec)
    monkeypatch.setattr(
        diarize, "Pyannote", lambda: FakeDiarizer([SpeakerTurn(0, 2600, 0), SpeakerTurn(3400, 6000, 1)])
    )
    monkeypatch.setattr(models, "ensure", lambda m, on_fetch=None: Path("/nonexistent"))
    doc = await _ready(client, tones([(0.5, 2.5), (3.5, 5.5)], 6.0), "call.wav", "audio")
    assert doc["page_count"] is None and doc["extent"] == "0:06, 2 speakers" and doc["renditions_url"]
    r = await client.get(doc["file_url"])
    assert r.headers["content-type"] == "application/octet-stream"  # the browser plays the rendition, not the upload
    url = f"{doc['renditions_url']}/audio.m4a"
    full = await client.get(url)
    assert full.headers["content-type"] == "audio/mp4" and "content-encoding" not in full.headers
    part = await client.get(url, headers={"Range": "bytes=0-15"})
    assert part.status_code == 206 and part.content == full.content[:16]  # seeking needs ranges
    assert (await client.get(f"{doc['renditions_url']}/transcript.json")).headers["content-encoding"] == "gzip"

    r = await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "Who paid the deposit?"})
    cite = next(d["citation"] for k, d in _sse(r.text) if k == "citation")
    loc = cite["location"]
    assert loc["kind"] == "audio" and loc["speaker"] == "Speaker 2" and cite["ref"].startswith("Speaker 2, 0:0")
    assert loc["regions"][0]["start_ms"] >= 3400 and loc["regions"][0]["word_start"] >= 5


async def test_video_upload_ingest_plays_and_cites_speech_or_screen(
    client: Any, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil
    from pathlib import Path

    from backend.tests.ocrgen import FONT

    if not shutil.which("ffmpeg") or not Path(FONT).is_file():  # noqa: ASYNC240 - test guard
        pytest.skip("needs ffmpeg and the test font")
    import backend.ingestion.pipeline as pipeline
    from backend.tests.audiogen import FakeDiarizer, FakeRecogniser, energy_spans, tones
    from backend.tests.videogen import slide, video
    from backend.transcription import diarize, engine, models
    from backend.transcription.types import SpeakerTurn

    monkeypatch.setattr(pipeline, "run_sandboxed", lambda fn, *a, **kw: fn(*a))
    monkeypatch.setattr(engine, "speech_spans", energy_spans)
    rec = FakeRecogniser(["The deposit is 2,500 pounds.", "Heron Quay paid the deposit on Monday."])
    monkeypatch.setattr(engine, "Parakeet", lambda: rec)
    monkeypatch.setattr(
        diarize, "Pyannote", lambda: FakeDiarizer([SpeakerTurn(0, 3500, 0), SpeakerTurn(4000, 8000, 1)])
    )
    monkeypatch.setattr(models, "ensure", lambda m, on_fetch=None: Path("/nonexistent"))
    stills = [(slide("Deposit", ["2,500 pounds due"]), 4.0), (slide("Payment", ["Paid by Heron Quay"]), 4.0)]
    data = video(tmp_path, stills, tones([(0.5, 3.0), (4.5, 7.0)], 8.0))
    doc = await _ready(client, data, "call.mp4", "video")
    assert doc["extent"] == "0:08, 2 speakers" and doc["correctable"] is True

    url = f"{doc['renditions_url']}/video.mp4"
    full = await client.get(url)
    assert full.headers["content-type"] == "video/mp4" and full.content[4:8] == b"ftyp"
    part = await client.get(url, headers={"Range": "bytes=0-15"})
    assert part.status_code == 206 and part.content == full.content[:16]
    assert (await client.get(f"{doc['renditions_url']}/frames.webp")).headers["content-type"] == "image/webp"

    r = await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "Who paid the deposit?"})
    cite = next(d["citation"] for k, d in _sse(r.text) if k == "citation")
    loc = cite["location"]
    assert loc["kind"] == "video" and (loc["regions"] or loc["frames"])
    assert cite["ref"].startswith(("Speaker", "on screen at"))


async def test_video_has_its_own_upload_cap(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings

    monkeypatch.setattr(get_settings(), "max_video_mb", 1)
    head = b"\0\0\0\x18ftypisom" + b"\0" * 2048
    r = await client.post("/api/documents", params={"filename": "big.mp4"}, content=head + b"\0" * (2 << 20))
    assert r.status_code == 413 or r.json()["error"]["code"] == "too_large"
    assert "Video files can be up to 1 MB" in r.text


async def test_formats_carry_their_upload_cap(client: Any) -> None:
    caps = {f["name"]: f["max_mb"] for f in (await client.get("/api/formats")).json()}
    assert caps["video"] == 500 and caps["pdf"] == 100 and caps["audio"] == 100


async def test_help_lists_enabled_formats_with_live_limits(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.api.help_page import _content
    from backend.core.config import get_settings
    from backend.extraction.registry import HANDLERS

    assert {h.name for h in HANDLERS} == set(_content()["formats"]), "every format has help text, and nothing else"
    got = (await client.get("/api/help")).json()
    assert got["title"] and got["intro"] and got["notes"]
    by = {f["name"]: f for f in got["formats"]}
    assert [f["name"] for f in got["formats"]] == [h.name for h in HANDLERS]
    assert by["video"]["max_mb"] == 500 and ".mov" in by["video"]["extensions"] and by["video"]["how"]
    assert by["audio"]["limit"] == "Up to 100 MB and 60 minutes" and by["audio"]["notes"] == ["English speech."]
    assert by["pdf"]["limit"] == "Up to 100 MB and 500 pages" and by["csv"]["limit"] == "Up to 100 MB"
    assert by["docx"]["title"] == "Word" and by["docx"]["label"] == "Word (.docx)" and by["pdf"]["title"] == "PDF"
    assert all("{" not in line for f in got["formats"] for line in [f["limit"], f["summary"], *f["how"], *f["notes"]])

    monkeypatch.setattr(get_settings(), "enabled_features", {"video": False, "xml": False})
    monkeypatch.setattr(get_settings(), "max_audio_minutes", 30)
    monkeypatch.setattr(get_settings(), "max_upload_mb", 250)
    got = (await client.get("/api/help")).json()
    names = [f["name"] for f in got["formats"]]
    assert "video" not in names and "xml" not in names and "audio" in names
    by = {f["name"]: f for f in got["formats"]}
    assert by["audio"]["limit"] == "Up to 250 MB and 30 minutes" and by["docx"]["limit"] == "Up to 250 MB"

    monkeypatch.setattr(get_settings(), "enabled_features", {})
    monkeypatch.setattr(get_settings(), "max_video_mb", 750)
    monkeypatch.setattr(get_settings(), "max_video_minutes", 90)
    video = next(f for f in (await client.get("/api/help")).json()["formats"] if f["name"] == "video")
    assert video["limit"] == "Up to 750 MB and 90 minutes" and video["max_mb"] == 750


async def test_editing_a_question_replaces_it_and_everything_after(client: Any) -> None:
    doc = await _ready_doc(client)
    ask = f"/api/sessions/{doc['sid']}/messages"
    for q in ("What was third quarter revenue?", "And the second quarter?"):
        assert (await client.post(ask, json={"question": q})).status_code == 200
    hist = (await client.get(ask)).json()
    first_q = hist[0]["id"]

    r = await client.post(ask, json={"question": "What was revenue in Q3?", "replace_from": first_q})
    assert r.status_code == 200 and "event: done" in r.text
    hist = (await client.get(ask)).json()
    assert [m["role"] for m in hist] == ["user", "assistant"]  # the old turns after the edited question are gone
    assert hist[0]["content"] == "What was revenue in Q3?" and hist[0]["id"] != first_q

    gone = await client.post(ask, json={"question": "x", "replace_from": first_q})
    assert gone.status_code == 404  # an id that no longer exists (or another user's) edits nothing


async def test_a_question_from_another_conversation_cannot_be_edited_here(client: Any) -> None:
    doc = await _ready_doc(client)
    other = await _session(client, doc["id"])
    await client.post(f"/api/sessions/{other}/messages", json={"question": "Revenue?"})
    foreign = (await client.get(f"/api/sessions/{other}/messages")).json()[0]["id"]
    r = await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "x", "replace_from": foreign})
    assert r.status_code == 404
    assert len((await client.get(f"/api/sessions/{other}/messages")).json()) == 2  # untouched


async def test_rating_an_answer_is_saved_shown_in_history_and_clearable(client: Any) -> None:
    doc = await _ready_doc(client)
    ask = f"/api/sessions/{doc['sid']}/messages"
    await client.post(ask, json={"question": "What was third quarter revenue?"})
    q, a = (await client.get(ask)).json()
    rate = f"{ask}/{a['id']}/feedback"

    up = await client.put(rate, json={"rating": "up", "reasons": ["incomplete"], "note": "x"})
    assert up.json() == {
        "rating": "up",
        "reasons": [],
        "note": "",
    }  # reasons describe a problem: not kept on a thumbs up
    down = await client.put(rate, json={"rating": "down", "reasons": ["wrong_source"], "note": "  Page 4, not 3. "})
    assert down.status_code == 200
    saved = (await client.get(ask)).json()[1]["feedback"]
    assert saved == {"rating": "down", "reasons": ["wrong_source"], "note": "Page 4, not 3."}

    assert (await client.put(rate, json={"rating": None})).status_code == 200
    assert (await client.get(ask)).json()[1]["feedback"] is None
    assert (await client.put(rate, json={"rating": "meh"})).status_code == 422
    assert (
        await client.put(f"{ask}/{q['id']}/feedback", json={"rating": "up"})
    ).status_code == 404  # questions aren't rated


async def test_an_answer_from_another_conversation_cannot_be_rated_here(client: Any) -> None:
    doc = await _ready_doc(client)
    other = await _session(client, doc["id"])
    await client.post(f"/api/sessions/{other}/messages", json={"question": "Revenue?"})
    foreign = (await client.get(f"/api/sessions/{other}/messages")).json()[1]["id"]
    r = await client.put(f"/api/sessions/{doc['sid']}/messages/{foreign}/feedback", json={"rating": "down"})
    assert r.status_code == 404


async def test_an_answer_can_be_asked_again_in_another_style(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.answering import engine
    from backend.llm.prompts import REWRITE_STYLES
    from backend.llm.providers.fake import FakeProvider

    prompts: list[str] = []
    fake = FakeProvider()

    class Spy:
        model_id = "spy"

        async def stream_json(self, system: str, prompt: str, schema: Any, usage: dict[str, Any], **kw: Any) -> Any:
            prompts.append(prompt)
            async for d in fake.stream_json(system, prompt, schema, usage, **kw):
                yield d

    doc = await _ready_doc(client)
    monkeypatch.setattr(engine, "get_llm", lambda: Spy())
    ask = f"/api/sessions/{doc['sid']}/messages"
    await client.post(ask, json={"question": "What was third quarter revenue?"})
    answer = (await client.get(ask)).json()[1]
    prompts.clear()

    r = await client.post(ask, json={"rewrite_of": answer["id"], "style": "shorter", "question": "ignored"})
    assert r.status_code == 200 and "event: done" in r.text
    assert _sse(r.text)[0][1]["route"] == "cited"  # shorter stays on the passages the answer cited
    sent = prompts[-1]
    assert REWRITE_STYLES["shorter"] in sent and f"<previous_answer>\n{answer['content']}" in sent
    assert "<question>\nWhat was third quarter revenue?\n</question>" in sent  # the saved question, not the client's
    hist = (await client.get(ask)).json()
    assert [m["role"] for m in hist] == ["user", "assistant", "user", "assistant"]  # a new turn; the old one stays
    assert hist[2]["content"] == "What was third quarter revenue?" and hist[2]["rewrite"] == {"style": "shorter"}
    assert hist[0]["rewrite"] is None and hist[3]["segments"][0]["citations"]

    await client.post(ask, json={"rewrite_of": answer["id"], "style": "detail"})
    assert REWRITE_STYLES["detail"] in prompts[-1]


async def test_rewrites_need_an_answer_with_text_in_this_conversation(client: Any) -> None:
    doc = await _ready_doc(client)
    ask = f"/api/sessions/{doc['sid']}/messages"
    await client.post(ask, json={"question": "zebra migration patterns"})  # the document can't answer: abstains
    q, abstained = (await client.get(ask)).json()[:2]
    assert (await client.post(ask, json={"rewrite_of": abstained["id"], "style": "simpler"})).status_code == 409
    assert (await client.post(ask, json={"rewrite_of": q["id"], "style": "simpler"})).status_code == 404  # a question
    assert (await client.post(ask, json={"style": "simpler", "question": "x"})).status_code == 422  # no answer named
    assert (await client.post(ask, json={"rewrite_of": abstained["id"], "style": "longer"})).status_code == 422

    other = await _session(client, doc["id"])
    await client.post(f"/api/sessions/{other}/messages", json={"question": "What was third quarter revenue?"})
    foreign = (await client.get(f"/api/sessions/{other}/messages")).json()[1]["id"]
    assert (await client.post(ask, json={"rewrite_of": foreign, "style": "detail"})).status_code == 404
