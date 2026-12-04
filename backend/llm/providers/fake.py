"""Deterministic offline provider for tests and no-key local runs. Quotes the best-overlapping block."""

import json
import re
from collections.abc import AsyncIterator
from html import unescape
from typing import Any

from pydantic import BaseModel

from backend.llm.base import Delta

_BLOCK = re.compile(r'<document_block id="([^"]+)"[^>]*>\n?(.*?)\n?</document_block>', re.S)
_QUESTION = re.compile(r"<question>\n?(.*?)\n?</question>", re.S)
_WORD = re.compile(r"[^\W_]{3,}")
_SOURCE = re.compile(r'<source n="(\d+)"[^>]*>\n?(.*?)\n?</source>', re.S)
_LATEST = re.compile(r"<latest_message>\n?(.*?)\n?</latest_message>", re.S)
_EARLIER = re.compile(r"^- (.*)$", re.M)
_CHATTER = {"hi", "hello", "hey", "thanks", "thank you", "ok", "okay", "bye", "what can you do"}
_TABLE = re.compile(r"<table([^>]*)>(.*?)</table>", re.S)
_COLUMN = re.compile(r'<column name="([^"]*)" type="([^"]*)"[^>]*? examples="([^"]*)"/>')
_COMPUTE = (
    ("total", "sum"),
    ("sum of", "sum"),
    ("average", "average"),
    ("how many", "count"),
    ("largest", "max"),
    ("highest", "max"),
    ("smallest", "min"),
    ("lowest", "min"),
)


def _table_plan(prompt: str) -> dict[str, Any]:
    """A table query plan from keywords: compute word + a number column named in the question + one example value.
    With several tables (a workbook's sheets, a JSON file's arrays), the first table that has the column, named by its
    sheet or path."""
    q = _QUESTION.search(prompt)
    question = (q.group(1) if q else "").lower()
    compute = next((op for word, op in _COMPUTE if word in question), None)
    for table in _TABLE.finditer(prompt):
        cols = [(unescape(n), t, [unescape(e) for e in ex.split("; ") if e]) for n, t, ex in _COLUMN.findall(table[2])]
        column = next((n for n, t, _ in cols if t == "number" and n.lower() in question), "")
        if compute is None or (compute != "count" and not column):
            continue
        where = [
            {"column": n, "op": "equals", "value": e}
            for n, t, ex in cols
            if t == "text"
            for e in ex
            if e.lower() in question
        ][:1]
        query: dict[str, Any] = {"compute": compute, "column": column, "where": where}
        if sheet := re.search(r'sheet="([^"]*)"', table[1]):
            query["sheet"] = unescape(sheet.group(1))
        if path := re.search(r'path="([^"]*)"', table[1]):  # a JSON array of objects or an XML element group
            query["table"] = unescape(path.group(1))
        return {"queries": [query]}
    return {"queries": []}


def _intent(prompt: str) -> dict[str, Any]:
    """Offline stand-in for the intent router: a few fixed phrases are small talk; "and ..." after an earlier message
    is a follow-up joined to it; everything else is a document question."""
    m = _LATEST.search(prompt)
    msg = (m.group(1) if m else "").strip()
    key = re.sub(r"[^\w\s]", "", msg.lower()).strip()
    if key in _CHATTER:
        return {"intent": "small_talk", "reply": "Hello! Ask me anything about this document."}
    earlier = _EARLIER.findall(prompt)
    if earlier and key.startswith("and "):
        return {"intent": "follow_up", "standalone_question": f"{earlier[-1]} {msg[4:]}"}
    return {"intent": "document_question"}


class FakeProvider:
    model_id = "fake"

    async def stream_json(
        self,
        system: str,
        prompt: str,
        schema: type[BaseModel],
        usage: dict[str, Any],
        *,
        model: str | None = None,
        thinking: str | None = None,
    ) -> AsyncIterator[Delta]:
        if schema.__name__ == "WebAnswerOut":  # answer from the first search hit, quoting it
            src = _SOURCE.search(prompt)
            web: dict[str, Any] = {"status": "not_found", "segments": []}
            if src:
                quote = " ".join(src.group(2).split()[:12])
                web = {
                    "status": "answered",
                    "segments": [{"text": f"A web source says: {quote}", "evidence": [{"source": 1, "quote": quote}]}],
                }
            yield ("text", json.dumps(web))
            return
        if schema.__name__ in ("TablePlan", "WorkbookPlan", "JsonPlan", "XmlPlan", "PptxPlan", "IntentOut"):
            raw = json.dumps(_intent(prompt) if schema.__name__ == "IntentOut" else _table_plan(prompt))
            usage.update(model=model or self.model_id, input_tokens=len(prompt) // 4, output_tokens=len(raw) // 4)
            yield ("text", raw)
            return
        if thinking:
            for piece in ("Looking for the passage ", "that answers the question."):
                yield ("thought", piece)
        q = _QUESTION.search(prompt)
        # A follow-up's leading "and" would match any block.
        qwords = set(_WORD.findall((q.group(1) if q else "").lower())) - {"and"}
        best, best_score = None, 0
        for bid, content in _BLOCK.findall(prompt):
            score = len(qwords & set(_WORD.findall(content.lower())))
            if score > best_score:
                best, best_score = (bid, content), score
        out: dict[str, Any]
        if best is None:
            # Asks the web for general topics, never for questions about the document itself.
            asked = q.group(1).strip() if q else ""
            about_doc = any(w in qwords for w in ("document", "section", "page"))
            out = {"status": "insufficient_evidence", "segments": [], "web_query": "" if about_doc else asked}
        else:
            quote = " ".join(best[1].split()[:12])
            out = {
                "status": "answered",
                "segments": [
                    {
                        "text": f"The document says: {quote}",
                        "evidence": [{"block_id": best[0], "quote": quote}],
                    }
                ],
                "followups": ["What else does this part of the document cover?"],
            }
        raw = json.dumps(out)
        for i in range(0, len(raw), 24):
            yield ("text", raw[i : i + 24])
        usage.update(model=model or self.model_id, input_tokens=len(prompt) // 4, output_tokens=len(raw) // 4)

    async def see(
        self, system: str, prompt: str, image: bytes, schema: type[BaseModel], usage: dict[str, Any], *, model: str
    ) -> str:
        usage.update(model=model, input_tokens=len(prompt) // 4 + 258, output_tokens=12)
        if schema.__name__ == "DescribeOut":
            return json.dumps({"kind": "picture", "text": "A picture without readable text (fake vision)."})
        return json.dumps({"kind": "handwriting", "text": "Approved by the board"})

    async def describe_models(self, model_ids: list[str]) -> list[dict[str, Any]]:
        return [
            {
                "id": m,
                "name": m,
                "input_token_limit": 1_048_576,
                "output_token_limit": 65_536,
                "thinking": True,
                "available": True,
            }
            for m in model_ids
        ]

    async def check(self) -> dict[str, Any]:
        return {"fake": True}
