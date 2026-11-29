"""Measure the intent router (ADR-0009) on a labelled message set, calling it directly with the configured provider.

Reports accuracy, the costly error (a question routed as small talk: the reader gets no answer), the cheap error
(small talk routed as a question: one wasted answer), follow-up restatements missing required words, failures and
latency. Only the dataset's messages and document titles are sent to the model; no document content.

Usage: uv run python -m eval.runners.run_intent eval/datasets/intent_routing.jsonl [--model <answer model id>]
"""

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path
from typing import Any

from backend.answering.intent import route_intent
from backend.core.config import get_settings
from backend.llm.factory import get_llm
from backend.observability.tracing import flush_tracing, traced

ROOT = Path(__file__).resolve().parents[1]


@traced(
    "eval_intent",
    inputs=lambda cases, model, concurrency, **_: {
        "cases": len(cases),
        "answer_model": model,
        "concurrency": concurrency,
    },
    outputs=lambda r: {
        k: r[k] for k in ("accuracy", "questions_routed_as_small_talk", "small_talk_routed_as_question")
    },
)
async def run(meta: dict[str, Any], cases: list[dict[str, Any]], model: str, concurrency: int) -> dict[str, Any]:
    """One trace for the whole run: each message's routing is a step inside it."""
    llm, gate = get_llm(), asyncio.Semaphore(concurrency)

    async def one(c: dict[str, Any]) -> dict[str, Any]:
        doc = meta["docs"][c["doc"]]
        history = [("user", h) for h in c["history"]]
        usage: dict[str, Any] = {}
        async with gate:
            t = time.perf_counter()
            got = await route_intent(llm, c["message"], history, doc["title"], doc["about"], usage, model, "low")
            ms = int((time.perf_counter() - t) * 1000)
        ok = got.kind in (c.get("accept") or [c["intent"]])
        must = c.get("standalone_must_contain") or []
        restated = got.search_question.lower()
        missing = [w for w in must if w not in restated] if got.kind == "follow_up" else []
        return {
            "id": c["id"],
            "tag": c["tag"],
            "message": c["message"],
            "gold": c["intent"],
            "got": got.kind,
            "ok": ok and not missing,
            "missing": missing,
            "standalone": got.search_question if got.kind == "follow_up" else "",
            "reply": got.reply,
            "error": usage.get("intent", {}).get("error"),
            "ms": ms,
        }

    rows = await asyncio.gather(*(one(c) for c in cases))
    questions = [r for r in rows if r["gold"] != "small_talk"]
    chatter = [r for r in rows if r["gold"] == "small_talk"]
    ms = sorted(r["ms"] for r in rows)
    by_tag: dict[str, list[bool]] = {}
    for r in rows:
        by_tag.setdefault(r["tag"], []).append(r["ok"])
    return {
        "model": get_settings().fast_model_for(model),
        "cases": len(rows),
        "accuracy": round(sum(r["ok"] for r in rows) / len(rows), 3),
        "questions_routed_as_small_talk": sum(r["got"] == "small_talk" for r in questions),
        "small_talk_routed_as_question": sum(r["got"] != "small_talk" for r in chatter),
        "follow_up_restatements_missing_words": sum(bool(r["missing"]) for r in rows),
        "router_errors": sum(bool(r["error"]) for r in rows),
        "by_tag": {k: f"{sum(v)}/{len(v)}" for k, v in sorted(by_tag.items())},
        "latency_ms": {"p50": statistics.median(ms), "p95": ms[int(0.95 * (len(ms) - 1))]},
        "wrong": [r for r in rows if not r["ok"]],
        "rows": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset", type=Path)
    ap.add_argument("--model", default=None, help="answer model id; the router uses its provider's fast model")
    ap.add_argument("--concurrency", type=int, default=4)
    args = ap.parse_args()
    model = args.model or get_settings().default_model
    meta = json.loads(args.dataset.with_suffix(".meta.json").read_text())
    cases = [json.loads(line) for line in args.dataset.read_text().splitlines() if line.strip()]
    report = asyncio.run(run(meta, cases, model, args.concurrency))
    flush_tracing()
    out = ROOT / "results" / f"{args.dataset.stem}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json"
    out.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    summary = {k: v for k, v in report.items() if k not in ("rows", "wrong")}
    print(json.dumps(summary, indent=1))
    for r in report["wrong"]:
        print(f"  {r['id']} [{r['tag']}] {r['message']!r}: gold {r['gold']}, got {r['got']} {r['missing'] or ''}")
    print(f"saved {out}")


if __name__ == "__main__":
    main()
