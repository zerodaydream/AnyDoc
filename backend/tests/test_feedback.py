"""Profile feedback form: stored owner-scoped, validated, and capped per day."""

from typing import Any

from sqlalchemy import select

from backend.api import feedback
from backend.core.db import get_sessionmaker
from backend.core.models import Feedback


async def test_feedback_is_stored_for_its_owner(client: Any) -> None:
    r = await client.post("/api/feedback", json={"kind": "support", "text": "  Upload stuck at 90%  "})
    assert r.status_code == 200 and r.json() == {"ok": True}
    async with get_sessionmaker()() as db:
        rows = list(await db.scalars(select(Feedback).where(Feedback.text == "Upload stuck at 90%")))
    assert len(rows) == 1 and rows[0].kind == "support" and rows[0].owner_id and rows[0].workspace_id


async def test_feedback_rejects_empty_and_unknown_kinds(client: Any) -> None:
    assert (await client.post("/api/feedback", json={"kind": "feedback", "text": "   "})).status_code == 409
    assert (await client.post("/api/feedback", json={"kind": "spam", "text": "hi"})).status_code == 422
    assert (await client.post("/api/feedback", json={"kind": "feedback", "text": "x" * 4001})).status_code == 422


async def test_feedback_is_capped_per_day(client: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(feedback, "DAILY_LIMIT", 2)
    codes = [
        (await client.post("/api/feedback", json={"kind": "feedback", "text": f"n{i}"})).status_code for i in range(4)
    ]
    assert codes[-2:] == [429, 429]  # at most 2 in a day, whatever earlier tests already sent
