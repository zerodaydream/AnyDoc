"""Public share links: snapshot contents, no document access, owner scoping, expiry and deletion."""

import uuid
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy import update

from backend.api.app import app
from backend.core.db import system_session
from backend.core.models import SharedLink
from backend.security.auth import Principal, get_principal
from backend.tests.test_api import _ready_doc


async def _conversation(client: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    doc = await _ready_doc(client)
    ask = f"/api/sessions/{doc['sid']}/messages"
    for q in ("What was third quarter revenue?", "zebra migration patterns"):
        await client.post(ask, json={"question": q})
    return doc, (await client.get(ask)).json()


async def test_sharing_one_answer_gives_a_public_snapshot_with_marked_sources_only(client: Any) -> None:
    doc, hist = await _conversation(client)
    r = await client.post("/api/shares", json={"session_id": doc["sid"], "message_id": hist[1]["id"]})
    assert r.status_code == 201
    link = r.json()
    assert link["kind"] == "message" and link["title"] == "What was third quarter revenue?"

    app.dependency_overrides[get_principal] = lambda: (_ for _ in ()).throw(AssertionError("no auth needed"))
    try:
        pub = await client.get(f"/api/public/shares/{link['token']}")
    finally:
        app.dependency_overrides.clear()
    assert pub.status_code == 200 and pub.headers["cache-control"] == "no-store"
    body = pub.json()
    assert [m["role"] for m in body["messages"]] == ["user", "assistant"]  # that Q&A only
    cite = body["messages"][1]["segments"][0]["citations"][0]
    assert cite["passage"]["quote"] == cite["quote"] and cite["ref"]
    assert cite["location"] == {"kind": "shared", "regions": []} and cite["block_id"].startswith("s")
    assert body["document_title"] == doc["filename"] and "." in body["document_title"]  # with its extension
    flat = str(body)
    assert "reasoning" not in flat and "suggestion" not in flat and doc["id"] not in flat  # no route to the file


async def test_sharing_the_thread_is_a_snapshot_and_sharing_again_keeps_the_link(client: Any) -> None:
    doc, hist = await _conversation(client)
    first = (await client.post("/api/shares", json={"session_id": doc["sid"]})).json()
    assert first["kind"] == "thread"
    pub = (await client.get(f"/api/public/shares/{first['token']}")).json()
    assert len(pub["messages"]) == 4 and pub["messages"][3]["status"] == "insufficient_evidence"

    await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "And costs?"})
    assert len((await client.get(f"/api/public/shares/{first['token']}")).json()["messages"]) == 4  # unchanged
    again = (await client.post("/api/shares", json={"session_id": doc["sid"]})).json()
    assert again["token"] == first["token"]  # refreshed in place
    assert len((await client.get(f"/api/public/shares/{first['token']}")).json()["messages"]) == 6
    mine = [x["id"] for x in (await client.get("/api/shares")).json() if x["token"] == first["token"]]
    assert mine == [first["id"]]  # one link, not two


async def test_links_stop_on_delete_expiry_or_when_the_conversation_goes(client: Any) -> None:
    doc, hist = await _conversation(client)
    a = (await client.post("/api/shares", json={"session_id": doc["sid"]})).json()
    b = (await client.post("/api/shares", json={"session_id": doc["sid"], "message_id": hist[1]["id"]})).json()
    assert {a["id"], b["id"]} <= {x["id"] for x in (await client.get("/api/shares")).json()}

    assert (await client.delete(f"/api/shares/{a['id']}")).json() == {"deleted": 1}
    assert (await client.get(f"/api/public/shares/{a['token']}")).status_code == 404
    assert (await client.delete(f"/api/shares/{a['id']}")).status_code == 404

    async with system_session() as db:
        await db.execute(update(SharedLink).where(SharedLink.id == uuid.UUID(b["id"])).values(expires_at="2000-01-01"))
        await db.commit()
    assert (await client.get(f"/api/public/shares/{b['token']}")).status_code == 404
    assert b["id"] not in {x["id"] for x in (await client.get("/api/shares")).json()}  # expired: cleared

    c = (await client.post("/api/shares", json={"session_id": doc["sid"]})).json()
    await client.delete(f"/api/sessions/{doc['sid']}")
    assert (await client.get(f"/api/public/shares/{c['token']}")).status_code == 404  # gone with the conversation


async def test_delete_all_and_owner_scoping(client: Any) -> None:
    doc, hist = await _conversation(client)
    link = (await client.post("/api/shares", json={"session_id": doc["sid"]})).json()
    app.dependency_overrides[get_principal] = lambda: Principal(uuid.uuid4(), uuid.uuid4(), "intruder")
    try:
        assert (await client.post("/api/shares", json={"session_id": doc["sid"]})).status_code == 404
        assert (await client.get("/api/shares")).json() == []
        assert (await client.delete(f"/api/shares/{link['id']}")).status_code == 404
        assert (await client.delete("/api/shares")).json() == {"deleted": 0}
    finally:
        app.dependency_overrides.clear()
    bad = await client.post("/api/shares", json={"session_id": doc["sid"], "message_id": hist[0]["id"]})
    assert bad.status_code == 404  # a question isn't an answer
    assert (await client.delete("/api/shares")).json()["deleted"] >= 1
    assert (await client.get("/api/shares")).json() == []
    assert (await client.get(f"/api/public/shares/{link['token']}")).status_code == 404
    assert (await client.get("/api/public/shares/short")).status_code == 422


async def test_a_document_link_serves_the_shared_file_viewer_and_download(client: Any) -> None:
    doc, hist = await _conversation(client)
    r = await client.post(
        "/api/shares", json={"session_id": doc["sid"], "message_id": hist[1]["id"], "access": "document"}
    )
    link = r.json()
    assert r.status_code == 201 and link["access"] == "document"
    days = (datetime.fromisoformat(link["expires_at"]) - datetime.fromisoformat(link["created_at"])).days
    assert days in (6, 7)  # document links last 7 days

    base = f"/api/public/shares/{link['token']}"
    body = (await client.get(base)).json()
    assert body["access"] == "document" and body["document"]["file_url"] == f"{base}/file"
    assert body["messages"][1]["segments"][0]["citations"][0]["location"]["kind"] != "shared"  # highlights work
    f = await client.get(f"{base}/file")
    assert f.status_code == 200 and f.content[:4] == b"%PDF" and f.headers["cache-control"] == "no-store"
    dl = await client.get(f"{base}/file?download=1")
    assert dl.headers["content-disposition"].startswith("attachment")
    assert (await client.get(f"{base}/outline")).status_code == 200
    assert (await client.get(f"{base}/renditions/nope.json")).status_code == 404

    sources = (await client.post("/api/shares", json={"session_id": doc["sid"], "message_id": hist[1]["id"]})).json()
    assert sources["token"] != link["token"] and sources["access"] == "sources"  # one link of each kind
    assert (await client.get(f"/api/public/shares/{sources['token']}/file")).status_code == 404  # never the file


async def test_document_links_are_pro_and_fall_back_to_sources_after_a_downgrade(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.api import shares
    from backend.billing.plans import PlanState, limits_of

    doc, hist = await _conversation(client)
    link = (await client.post("/api/shares", json={"session_id": doc["sid"], "access": "document"})).json()

    async def free(db: Any, owner: Any) -> PlanState:
        return PlanState("free", "free", None, limits_of("free"))

    monkeypatch.setattr(shares, "plan_for", free)
    r = await client.post("/api/shares", json={"session_id": doc["sid"], "access": "document"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "pro_required"
    assert (await client.post("/api/shares", json={"session_id": doc["sid"]})).status_code == 201  # sources still ok

    body = (await client.get(f"/api/public/shares/{link['token']}")).json()
    assert body["access"] == "sources" and body["document"] is None
    cites = [c for m in body["messages"] if m["role"] == "assistant" for s in m["segments"] for c in s["citations"]]
    assert cites and all(c["location"] == {"kind": "shared", "regions": []} for c in cites)
    assert (await client.get(f"/api/public/shares/{link['token']}/file")).status_code == 404


async def test_public_routes_are_rate_limited(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.config import get_settings

    doc, _ = await _conversation(client)
    link = (await client.post("/api/shares", json={"session_id": doc["sid"], "access": "document"})).json()
    limits = get_settings().rate_limits
    monkeypatch.setitem(limits, "share_download", "2/h")
    url = f"/api/public/shares/{link['token']}/file?download=1"
    assert [(await client.get(url)).status_code for _ in range(3)] == [200, 200, 429]
    monkeypatch.setitem(limits, "share_page", "1/m")
    statuses = [(await client.get(f"/api/public/shares/{link['token']}")).status_code for _ in range(2)]
    assert statuses == [200, 429]


async def test_the_owner_can_download_their_own_file(client: Any) -> None:
    doc = await _ready_doc(client)
    r = await client.get(f"/api/documents/{doc['id']}/file?download=1")
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment")
    assert (await client.get(f"/api/documents/{doc['id']}/file")).headers["content-disposition"].startswith("inline")


async def test_a_link_keeps_the_theme_it_was_shared_in(client: Any) -> None:
    doc, hist = await _conversation(client)
    link = (await client.post("/api/shares", json={"session_id": doc["sid"], "theme": "light"})).json()
    assert link["theme"] == "light"
    assert (await client.get(f"/api/public/shares/{link['token']}")).json()["theme"] == "light"
    again = (await client.post("/api/shares", json={"session_id": doc["sid"]})).json()
    assert again["token"] == link["token"] and again["theme"] == "dark"  # re-sharing takes the current theme
    assert (await client.post("/api/shares", json={"session_id": doc["sid"], "theme": "blue"})).status_code == 422


async def test_a_document_link_never_serves_a_version_that_is_not_ready(client: Any) -> None:
    from backend.core.models import DocumentVersion

    doc, hist = await _conversation(client)
    link = (await client.post("/api/shares", json={"session_id": doc["sid"], "access": "document"})).json()
    base = f"/api/public/shares/{link['token']}"
    assert (await client.get(f"{base}/file")).status_code == 200
    async with system_session() as db:  # e.g. refused by a later scan, or a re-read in progress
        await db.execute(
            update(DocumentVersion).where(DocumentVersion.document_id == doc["id"]).values(status="failed")
        )
        await db.commit()
    assert (await client.get(f"{base}/file")).status_code == 404
    assert (await client.get(base)).json()["document"] is None
