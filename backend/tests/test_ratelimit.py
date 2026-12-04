"""App rate limits (M-Prod part 6): Postgres windows, per user and per visitor, 429 with Retry-After."""

import json
import os
import uuid
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from backend.core.config import Settings, get_settings
from backend.core.db import system_session
from backend.security import ratelimit
from backend.tests.test_isolation import _as, _intruder
from backend.tests.test_shares import _conversation

pytestmark = pytest.mark.usefixtures("database")


def test_specs_parse_and_bad_tables_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert ratelimit.parse("20/m") == (20, 60) and ratelimit.parse("5/h") == (5, 3600)
    with pytest.raises(ValidationError):
        Settings(rate_limits={**get_settings().rate_limits, "ask": "20 per minute"})
    # A missing name: dicts from several sources merge, so it is left out of the config file itself.
    cfg = json.loads(Path(os.environ["EVERYDOC_CONFIG_FILE"]).read_text())
    cfg["RATE_LIMITS"] = {k: v for k, v in cfg["RATE_LIMITS"].items() if k != "upload"}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    monkeypatch.setenv("EVERYDOC_CONFIG_FILE", str(tmp_path / "config.json"))
    with pytest.raises(ValidationError, match="upload"):
        Settings()


async def test_a_user_past_the_limit_gets_429_with_retry_after(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(get_settings().rate_limits, "write", "2/m")
    with _as(_intruder()):
        codes = [(await client.patch(f"/api/sessions/{uuid.uuid4()}", json={"title": "x"})) for _ in range(3)]
    assert [r.status_code for r in codes] == [404, 404, 429]  # counted before the route runs
    body = codes[2].json()["error"]
    assert body["code"] == "rate_limited" and 1 <= body["retry_after"] <= 60
    assert codes[2].headers["retry-after"] == str(body["retry_after"])


async def test_each_user_has_their_own_count(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(get_settings().rate_limits, "write", "1/m")
    for _ in range(2):
        with _as(_intruder()):
            assert (await client.patch(f"/api/sessions/{uuid.uuid4()}", json={"title": "x"})).status_code == 404


async def test_the_visitor_ip_comes_only_from_the_configured_proxy_header(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc, _ = await _conversation(client)
    page = f"/api/public/shares/{(await client.post('/api/shares', json={'session_id': doc['sid']})).json()['token']}"
    monkeypatch.setitem(get_settings().rate_limits, "share_page", "1/m")
    spoofed = [(await client.get(page, headers={"x-real-ip": f"10.0.0.{i}"})).status_code for i in range(2)]
    assert spoofed == [200, 429]  # no header configured: a client-sent one changes nothing

    await ratelimit.reset()
    monkeypatch.setattr(get_settings(), "client_ip_header", "x-real-ip")
    proxied = [(await client.get(page, headers={"x-real-ip": f"10.0.1.{i % 2}"})).status_code for i in range(3)]
    assert proxied == [200, 200, 429]  # two visitors, each with their own window


async def test_counts_are_shared_in_postgres_and_hold_no_identifiers() -> None:
    owner = str(uuid.uuid4())
    for _ in range(3):
        await ratelimit.check("ask", owner)  # what every API process does against the same table
    async with system_session() as db:
        rows = (await db.execute(text("SELECT key, hits FROM rate_limits"))).all()
    assert any(hits == 3 for _, hits in rows)
    assert all(owner.encode() not in bytes(key) and len(bytes(key)) == 16 for key, _ in rows)


async def test_sweep_drops_finished_windows() -> None:
    await ratelimit.hit("old", 10, 60)
    assert await ratelimit.sweep(older_than_s=-120) >= 1
    async with system_session() as db:
        assert await db.scalar(text("SELECT count(*) FROM rate_limits")) == 0
