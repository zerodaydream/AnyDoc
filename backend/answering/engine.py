"""Streamed answers with per-segment citation validation (ADR-0002).

Events: meta, text_delta, citation, segment_retracted, followups, web_searching, web, done, error.
Every message is first routed (answering/intent.py) while retrieval already runs: small talk gets the router's short
uncited reply (route "small_talk"); a follow-up is searched as its standalone restatement.
Follow-ups are uncited next questions for the reader, sent only for answers that cite something.
When the model asks for a web query and WEB_SEARCH_ENABLED is on, the web search
tool runs (answering/web.py), except for questions the table planner turned into queries over the file's rows.
Its result is a separate `web` event, never mixed into the document answer or its citations.
Text streams immediately; a citation is emitted only after it validates; a segment whose
evidence fails is retracted. Locations come from the IR, never from the model.
"""

import asyncio
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import anyio
from pydantic import ValidationError
from pydantic_core import from_json
from sqlalchemy import func, select

from backend.answering.computed import computed_blocks
from backend.answering.intent import Intent, route_intent
from backend.answering.selection import MIN_TEXT, SelectionIn, area_block, selected_blocks
from backend.answering.tex import repair_escapes
from backend.answering.web import web_lookup
from backend.core.config import get_settings
from backend.core.db import tenant_session
from backend.core.errors import TransientError
from backend.core.models import AuditLog, Block, ChatSession, Document, DocumentVersion, Message
from backend.extraction.registry import describe, handler_for, query_tool
from backend.grounding.validator import EvidenceBlock, validate_segment
from backend.indexing.embeddings import get_embedder
from backend.llm.base import AnswerOut, UnsupportedOption, WebResult
from backend.llm.factory import get_llm
from backend.llm.prompts import SYSTEM, build_prompt
from backend.observability.tracing import Content, trace_metadata, traced
from backend.retrieval.retriever import Retrieved, closest_blocks, retrieve
from backend.security.auth import Principal
from backend.vision.service import read_region
from backend.websearch.factory import get_web_search

log = logging.getLogger(__name__)
Event = dict[str, Any]


def session_title(question: str, limit: int = 80) -> str:
    """First question, cut at a word boundary. shortcut: no LLM title; add one if titles read poorly."""
    q = " ".join(question.split())
    return q if len(q) <= limit else q[:limit].rsplit(" ", 1)[0] + "…"


_MAX_FOLLOWUP = 160  # characters in one follow-up question
_FOLLOWUPS = 3
_MAX_WEB_QUERY = 300
_ALIAS_REF = re.compile(r"\b[Bb]lock\s+b(\d+)\b")


def _alias_ref(aliased: list[tuple[str, Block]], m: re.Match[str]) -> str:
    """Thought summaries mention internal aliases ("Block b130"); show readers where the passage is instead."""
    i = int(m.group(1))
    return f"the passage on {describe(aliased[i][1].source_location)}" if i < len(aliased) else "a passage"


def _drop(task: asyncio.Task[Any]) -> None:
    """Cancel a task whose result is no longer wanted, without leaving an unretrieved exception behind."""
    task.cancel()
    task.add_done_callback(lambda t: t.cancelled() or t.exception())


def _ev(event: str, **data: Any) -> Event:
    return {"event": event, "data": data}


def _after_selection(got: Retrieved, picked: list[Block], budget: int) -> Retrieved:
    """Supporting passages after the selected ones: no repeats, and within what is left of the token budget."""
    seen = {b.block_id for b in picked}
    left = budget - sum(b.token_estimate for b in picked)
    rest: list[Block] = []
    for b in got.blocks:
        if b.block_id in seen:
            continue
        if left - b.token_estimate < 0:
            continue
        left -= b.token_estimate
        rest.append(b)
    return Retrieved(rest, "selection")


@dataclass(frozen=True, slots=True)
class Rewrite:
    """Answering an earlier question again in another style: the earlier answer's text and the blocks it cited."""

    style: str  # a key of REWRITE_STYLES
    previous: str
    cited: list[str]


def _followups(raw: list[str]) -> list[str]:
    """The model's follow-up questions, tidied: whitespace collapsed, empty and repeated ones dropped, at most 3."""
    out: list[str] = []
    for q in raw:
        q = " ".join(str(q).split())[:_MAX_FOLLOWUP]
        if q and q.casefold() not in {o.casefold() for o in out}:
            out.append(q)
    return out[:_FOLLOWUPS]


def _evidence_block(b: Block) -> EvidenceBlock:
    return EvidenceBlock(b.block_id, b.source_location["kind"], b.content, b.page, b.format_metadata, b.confidence)


_UNSETTLED = re.compile(r"\n[A-Za-z]{0,12}$")  # a trailing newline + letters: maybe a LaTeX command


@dataclass(slots=True)
class _State:
    streamed: list[int] = field(default_factory=list)  # chars of text emitted per segment
    verdicts: dict[int, dict[str, Any]] = field(default_factory=dict)  # idx -> {text, citations} | {retracted}
    rejected: int = 0
    followups: list[str] = field(default_factory=list)  # uncited next questions; only for answers that cite
    web_query: str = ""  # model's search query for what the blocks couldn't answer


class AnswerSession:
    def __init__(self, blocks: dict[str, EvidenceBlock], fuzzy_min: float) -> None:
        self.blocks, self.fuzzy_min, self.s = blocks, fuzzy_min, _State()

    def _close(self, idx: int, seg: dict[str, Any]) -> list[Event]:
        text = repair_escapes(str(seg.get("text", "")))
        evidence = [
            {**ev, "quote": repair_escapes(str(ev.get("quote", "")))} if isinstance(ev, dict) else ev
            for ev in seg.get("evidence") or []
        ]
        verdict = validate_segment(text, evidence, self.blocks, self.fuzzy_min)
        self.s.rejected += len(verdict.rejected)
        if not verdict.ok:
            self.s.verdicts[idx] = {"retracted": verdict.reason}
            return [_ev("segment_retracted", segment=idx, reason=verdict.reason)]
        cites = [c.public() for c in verdict.citations]
        self.s.verdicts[idx] = {"text": text, "citations": cites}
        return [_ev("citation", segment=idx, index=i, citation=c) for i, c in enumerate(cites)]

    def feed(self, buf: str) -> list[Event]:
        """Re-parse the accumulated JSON. shortcut: O(n^2) over the answer; fine for answers of a few KB."""
        try:
            obj = from_json(buf, allow_partial="trailing-strings")
        except ValueError:
            return []
        segs = obj.get("segments") if isinstance(obj, dict) else None
        if not isinstance(segs, list):
            return []
        out: list[Event] = []
        for i, seg in enumerate(segs):
            if not isinstance(seg, dict):
                continue
            while len(self.s.streamed) <= i:
                self.s.streamed.append(0)
            text = repair_escapes(str(seg.get("text", "")))
            if i == len(segs) - 1 and (held := _UNSETTLED.search(text)):
                text = text[: held.start()]  # "\nab…" may still become a repaired "\\nabla": wait for it
            if len(text) > self.s.streamed[i]:
                out.append(_ev("text_delta", segment=i, text=text[self.s.streamed[i] :]))
                self.s.streamed[i] = len(text)
            # A segment is complete once the next one (or the follow-ups after the list) has started.
            if (i < len(segs) - 1 or "followups" in obj) and i not in self.s.verdicts:
                out += self._close(i, seg)
        return out

    def finish(self, buf: str) -> tuple[str, list[Event]]:
        answer = AnswerOut.model_validate_json(buf)  # strict: malformed output raises
        out: list[Event] = []
        for i, seg in enumerate(answer.segments):
            text = repair_escapes(seg.text)
            if len(self.s.streamed) <= i:
                self.s.streamed.append(0)
            if len(text) > self.s.streamed[i]:
                out.append(_ev("text_delta", segment=i, text=text[self.s.streamed[i] :]))
                self.s.streamed[i] = len(text)
            if i not in self.s.verdicts:
                out += self._close(i, seg.model_dump())
        valid = [v for v in self.s.verdicts.values() if "text" in v]
        if answer.status == "insufficient_evidence" or not valid:
            status = "insufficient_evidence"
        elif len(valid) < len(answer.segments):
            status = "partial"
        else:
            status = answer.status
        self.s.web_query = " ".join(answer.web_query.split())[:_MAX_WEB_QUERY]
        if status != "insufficient_evidence" and (asks := _followups(answer.followups)):
            self.s.followups = asks
            out.append(_ev("followups", questions=asks))
        return status, out


# Shown to the reader as-is, live and in history. Plain words, what happened, what to do next.
_ERRORS: dict[str, dict[str, str]] = {
    "llm_busy": {
        "code": "llm_busy",
        "message": "The AI model is busy right now. Your question is saved, so try asking again in a moment.",
    },
    "answer_failed": {
        "code": "answer_failed",
        "message": "Something went wrong while answering. Your question is saved, so try asking again.",
    },
}


def _answer_summary(events: list[Event]) -> dict[str, Any]:
    """What a trace shows for one answer: outcome, route, citation counts, and the text (content, opt-in)."""
    done: dict[str, Any] = next((e["data"] for e in reversed(events) if e["event"] in ("done", "error")), {})
    meta: dict[str, Any] = next((e["data"] for e in events if e["event"] == "meta"), {})
    text = "".join(e["data"]["text"] for e in events if e["event"] == "text_delta")
    return {
        "status": done.get("status", "error" if "code" in done else "incomplete"),
        "route": meta.get("route"),
        "model": meta.get("model"),
        "citations": sum(1 for e in events if e["event"] == "citation"),
        "retracted_segments": sum(1 for e in events if e["event"] == "segment_retracted"),
        "web": next((e["data"].get("status") for e in events if e["event"] == "web"), None),
        "answer": Content(text),
    }


@traced(
    "answer",
    inputs=lambda session_id, question, model=None, thinking=None, **_: {
        "session_id": str(session_id),
        "question": Content(question),
        "model": model,
        "thinking": thinking,
    },
    outputs=_answer_summary,
)
async def answer_stream(
    principal: Principal,
    session_id: uuid.UUID,
    question: str,
    model: str | None = None,
    thinking: str | None = None,
    web_allowed: Callable[[], Awaitable[bool]] | None = None,
    rewrite: Rewrite | None = None,
    selection: SelectionIn | None = None,
) -> AsyncIterator[Event]:
    """`model` / `thinking` must already be validated against the configured allow-lists. `web_allowed` (the plan's
    web-search allowance) is asked only when an answer would search the web. `rewrite` answers `question` again in
    another style. `selection` (Pro, checked by the caller) puts what the reader selected first."""
    s = get_settings()
    llm = get_llm()
    started = time.perf_counter()
    async with tenant_session(principal.owner_id, principal.workspace_id) as db:
        row = (
            await db.execute(
                select(ChatSession, Document)
                .join(Document, Document.id == ChatSession.document_id)
                .where(
                    ChatSession.id == session_id,
                    ChatSession.owner_id == principal.owner_id,
                    ChatSession.workspace_id == principal.workspace_id,
                )
            )
        ).first()
        if row is None:
            yield _ev("error", code="not_found", message="Conversation not found.")
            return
        chat, doc = row
        trace_metadata(thread_id=str(session_id), document_id=str(doc.id))
        version = await db.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == doc.id, DocumentVersion.version == doc.current_version
            )
        )
        if version is None or version.status != "ready":
            yield _ev("error", code="not_ready", message="This document is still being processed.")
            return

        prior = (
            await db.scalars(
                select(Message)
                # Context is this conversation only: other sessions on the same document are never shared.
                .where(Message.session_id == chat.id, Message.owner_id == principal.owner_id)
                .order_by(Message.created_at.desc())
                .limit(s.history_turns)
            )
        ).all()
        history = [(m.role, m.content) for m in reversed(prior) if m.content]

        user_msg = Message(
            owner_id=principal.owner_id,
            workspace_id=principal.workspace_id,
            session_id=chat.id,
            version_id=version.id,
            role="user",
            content=question,
            rewrite={"style": rewrite.style} if rewrite else None,
            selection=selection.public() if selection else None,
        )
        db.add(user_msg)
        chat.updated_at = func.now()
        if not chat.title:
            chat.title = session_title(question)
        db.add(
            AuditLog(
                owner_id=principal.owner_id,
                workspace_id=principal.workspace_id,
                actor=principal.actor,
                action="chat.ask",
                target=str(doc.id),
            )
        )
        await db.commit()

        # Everything after the question is saved runs inside the try below, so every question gets an assistant
        # message (an answer, a stop, or a readable error), even if retrieval itself fails.
        assistant_id = uuid.uuid4()
        usage: dict[str, Any] = {"thinking_level": thinking}
        buf = ""
        reasoning: list[str] = []  # model's thought summaries: shown as reasoning, never as evidence
        think_started: float | None = None
        status = "error"
        error: dict[str, str] | None = None
        web: WebResult | None = None
        got: Retrieved | None = None
        session = AnswerSession({}, s.quote_fuzzy_min)
        meta_sent = False
        intent = Intent("document_question", question)
        pending: list[asyncio.Task[Any]] = []
        picked: list[Block] = []  # what the reader selected, shown to the model first

        async def search(q: str) -> Retrieved:
            # Its own DB session: it runs alongside routing and may be cancelled without touching `db`.
            async with tenant_session(principal.owner_id, principal.workspace_id) as rdb:
                return await retrieve(
                    rdb,
                    principal,
                    version.id,
                    q,
                    get_embedder(),
                    s.context_budget(model or llm.model_id),
                )

        async def rewrite_blocks(r: Rewrite) -> Retrieved:
            # Shorter / simpler stay on the passages the earlier answer cited, so the facts don't drift. More detail
            # (or an answer whose evidence isn't stored, e.g. computed table results) searches again, cited first.
            cited = list(
                (
                    await db.scalars(
                        select(Block).where(
                            Block.version_id == version.id,
                            Block.owner_id == principal.owner_id,
                            Block.workspace_id == principal.workspace_id,
                            Block.block_id.in_(r.cited),
                        )
                    )
                ).all()
            )
            if cited and r.style != "detail":
                return Retrieved(sorted(cited, key=lambda b: b.ordinal), "cited")
            async with tenant_session(principal.owner_id, principal.workspace_id) as rdb:
                found = await retrieve(
                    rdb,
                    principal,
                    version.id,
                    f"{question}\n{r.previous}"[:2000],  # what was asked and what was found: its neighbourhood
                    get_embedder(),
                    s.context_budget(model or llm.model_id),
                )
            seen = {b.block_id for b in cited}
            return Retrieved([*cited, *(b for b in found.blocks if b.block_id not in seen)], found.route)

        async def selection_blocks(sel: SelectionIn) -> list[Block]:
            # The text the reader selected names its blocks; an area with (almost) no text is read by vision.
            async with tenant_session(principal.owner_id, principal.workspace_id) as sdb:
                found = await selected_blocks(sdb, principal, version.id, sel.text)
            image = sel.image_bytes()
            textless = sum(len(b.content) for b in found) < MIN_TEXT
            if image and sel.location and textless and (reading := await read_region(image)):
                usage["selection_vision"] = True
                return [area_block(sel.location, reading), *found]
            return found

        try:
            handler = handler_for(version.detected_format or "")
            extent = handler.extent(version.page_count, version.meta or {})
            about = f"a {handler.label} document" + (f", {extent}" if extent else "")
            if rewrite is not None:
                got = await rewrite_blocks(rewrite)
            # A question about a selection is always about the document: no small-talk routing. Its supporting
            # passages are searched with the selected text too, so "what does this mean?" finds its neighbourhood.
            routing = (
                asyncio.create_task(
                    route_intent(llm, question, history, doc.title, about, usage, model or llm.model_id, thinking)
                )
                if rewrite is None and selection is None
                else None
            )
            selecting = asyncio.create_task(selection_blocks(selection)) if selection is not None else None
            asked = f"{question}\n{selection.text[:1000]}".strip() if selection is not None else question
            # Speculative: most messages are document questions.
            searching = asyncio.create_task(search(asked)) if rewrite is None else None
            # Tabular formats: exact results computed over the whole file go first (ADR-0006). The planner reads the
            # question and history itself, so it starts now instead of after routing and retrieval.
            tool = query_tool(version.detected_format)
            computing = (
                asyncio.create_task(
                    computed_blocks(llm, tool, version, question, history, usage, model or llm.model_id, thinking)
                )
                if tool and tool.wanted(version.meta or {}) and not (got and got.route == "cited")
                else None
            )
            pending += [t for t in (routing, searching, computing, selecting) if t is not None]
            intent = await routing if routing is not None else intent
            if intent.kind == "small_talk":
                for task in (searching, computing):
                    if task is not None:
                        _drop(task)
                meta_sent = True
                yield _ev(
                    "meta", message_id=str(assistant_id), user_message_id=str(user_msg.id), route="small_talk", blocks=0
                )
                yield _ev("text_delta", segment=0, text=intent.reply)
                session.s.streamed.append(len(intent.reply))
                session.s.verdicts[0] = {"text": intent.reply, "citations": []}
                status = "answered"
                usage["total_ms"] = int((time.perf_counter() - started) * 1000)
                yield _ev("done", status=status, usage=usage, closest=[])
                return
            if searching is not None:
                if intent.search_question != question:  # a follow-up: search its standalone restatement instead
                    _drop(searching)
                    searching = asyncio.create_task(search(intent.search_question))
                    pending.append(searching)
                got = await searching
            assert got is not None
            computed = await computing if computing is not None else []
            if selecting is not None:
                picked = await selecting
                got = _after_selection(got, picked, s.context_budget(model or llm.model_id))
            # Model sees b0, b1, ...: it truncated long ids like pdf:8:7:38b2d058 in live tests.
            aliased = [(f"b{i}", b) for i, b in enumerate([*picked, *computed, *got.blocks])]
            session = AnswerSession({a: _evidence_block(b) for a, b in aliased}, s.quote_fuzzy_min)
            meta_sent = True
            yield _ev(
                "meta",
                message_id=str(assistant_id),
                user_message_id=str(user_msg.id),
                route=got.route,
                model=model or llm.model_id,
                thinking=thinking,
                blocks=len(aliased),
            )
            prompt = (
                build_prompt(question, aliased, history, rewrite.style, rewrite.previous)
                if rewrite
                else build_prompt(
                    question,
                    aliased,
                    history,
                    selected={a for a, _ in aliased[: len(picked)]},
                    selection=(selection.label, selection.text) if selection else None,
                )
            )
            for attempt in range(2):
                # Thinking time = request start to first answer text (summaries often arrive in one late chunk).
                think_started = time.perf_counter() if thinking else None
                try:
                    async for kind, delta in llm.stream_json(
                        SYSTEM, prompt, AnswerOut, usage, model=model, thinking=thinking
                    ):
                        if kind == "thought":
                            delta = _ALIAS_REF.sub(lambda m: _alias_ref(aliased, m), delta)
                            reasoning.append(delta)
                            yield _ev("thinking_delta", text=delta)
                            continue
                        if think_started is not None and reasoning and "thinking_ms" not in usage:
                            usage["thinking_ms"] = int((time.perf_counter() - think_started) * 1000)
                        buf += delta
                        for e in session.feed(buf):
                            yield e
                    break
                except TransientError:
                    if attempt == 1:
                        raise
                    # Mid-stream provider failure: tell the client to drop partial text, then start over once.
                    log.warning("answer_stream_restart", extra={"document_id": str(doc.id)})
                    session = AnswerSession(session.blocks, session.fuzzy_min)
                    buf, reasoning, think_started = "", [], None
                    usage.pop("thinking_ms", None)
                    yield _ev("reset")
            try:
                status, tail = session.finish(buf)
            except (ValidationError, ValueError):
                log.warning("llm_malformed_output", extra={"document_id": str(doc.id)})
                status, tail = (
                    "insufficient_evidence",
                    [
                        _ev("segment_retracted", segment=i, reason="malformed_output")
                        for i in range(len(session.s.streamed))
                        if i not in session.s.verdicts
                    ],
                )
            for e in tail:
                yield e
            closest: list[dict[str, Any]] = []
            if status == "insufficient_evidence":
                for b in await closest_blocks(db, principal, version.id, intent.search_question):
                    closest.append(
                        {
                            "block_id": b.block_id,
                            "page": b.page,
                            "ref": describe(b.source_location),
                            "quote": b.content[:240],
                            "location": b.source_location,
                        }
                    )
            # A question the table planner turned into queries is about this file's own rows: the web can't know
            # them, so a failed or empty computation never falls back to a web search.
            about_rows = bool((usage.get("computed") or {}).get("queries"))
            wants_web = s.web_search_enabled and not about_rows and rewrite is None  # a rewrite re-reads the file
            # Only the model's own query: the reader's question is about this file, so searching it as-is finds
            # unrelated pages ("what does section 4 say?").
            wants_web = wants_web and bool(session.s.web_query)
            if wants_web and web_allowed is not None and not await web_allowed():
                usage["web_limited"] = True  # the plan's daily web searches are used up: answer from the file only
                wants_web = False
            if wants_web:
                query = session.s.web_query
                yield _ev("web_searching", query=query)
                web = await web_lookup(
                    llm,
                    get_web_search(),
                    intent.search_question,  # a follow-up's standalone form: "and why?" alone can't be answered
                    query,
                    doc.title,
                    usage,
                    model or llm.model_id,
                    thinking,
                )
                yield _ev("web", **web.model_dump())
            usage["total_ms"] = int((time.perf_counter() - started) * 1000)
            yield _ev("done", status=status, usage=usage, closest=closest)
        except (asyncio.CancelledError, GeneratorExit):
            # The reader pressed Stop (client disconnected). Keep only what was verified; never show the rest.
            status = "stopped"
            for i in range(len(session.s.streamed)):
                session.s.verdicts.setdefault(i, {"retracted": "stopped"})
            log.info("answer_stopped", extra={"document_id": str(doc.id)})
            raise
        except Exception as e:  # tell the client in plain words, keep the user's question
            if isinstance(e, UnsupportedOption):
                error = {"code": "unsupported_option", "message": f"{e} Pick another model or thinking level."}
            else:
                log.exception("answer_failed", extra={"document_id": str(doc.id)})
                error = _ERRORS["llm_busy" if isinstance(e, TransientError) else "answer_failed"]
            if not meta_sent:  # failed before retrieval finished: the client still needs this reply's id
                yield _ev("meta", message_id=str(assistant_id), user_message_id=str(user_msg.id), route=None, blocks=0)
            # Text already streamed but never validated must not stay on screen as an answer.
            for i in range(len(session.s.streamed)):
                if i not in session.s.verdicts:
                    session.s.verdicts[i] = {"retracted": "interrupted"}
                    yield _ev("segment_retracted", segment=i, reason="interrupted")
            yield _ev("error", **error)
        finally:
            for task in pending:  # a stop or an error mid-way must not leave routing or a search running
                _drop(task)
            if error is not None:
                usage["error"] = error  # our own wording, never document text: history shows it again
            verdicts = session.s.verdicts
            segments = [verdicts[i] for i in sorted(verdicts) if "text" in verdicts[i]]
            db.add(
                Message(
                    id=assistant_id,
                    owner_id=principal.owner_id,
                    workspace_id=principal.workspace_id,
                    session_id=chat.id,
                    version_id=version.id,
                    role="assistant",
                    content=" ".join(seg["text"] for seg in segments),
                    status=status if error is None else "error",
                    segments=segments,
                    usage=usage,
                    reasoning="".join(reasoning) or None,
                    followups=(session.s.followups or None) if error is None and status != "stopped" else None,
                    web=web.model_dump() if web is not None and status != "stopped" else None,
                )
            )
            # Shielded: a stopped (cancelled) request must still record its answer, or the question is left
            # without one in the conversation.
            with anyio.CancelScope(shield=True):
                await db.commit()
            trace_metadata(
                document_id=str(doc.id),
                document_version=version.version,
                route=got.route if got else intent.kind if intent.kind == "small_talk" else None,
                status=status,
                citations_valid=sum(len(x["citations"]) for x in segments),
                citations_rejected=session.s.rejected,
                web_status=web.status if web else None,
                **{k: v for k, v in usage.items() if k not in ("model", "error")},
            )
