"""Data lifecycle (M-Prod part 7): idle-document retention, account deletion with a grace period, daily sweeps."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text, update

from backend.core.config import get_settings
from backend.core.db import Base, system_session
from backend.core.models import (
    AccountDeletion,
    AuditLog,
    Document,
    DocumentVersion,
    SharedLink,
    Subscription,
    Usage,
    User,
    Workspace,
)
from backend.lifecycle import account, maintenance, retention
from backend.notify import email
from backend.security import supabase
from backend.security.auth import Principal
from backend.storage import get_storage
from backend.tests.test_isolation import _as, _intruder
from backend.tests.test_shares import _conversation

pytestmark = pytest.mark.usefixtures("database")
NOW = datetime.now(UTC)


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Email on, through a fake Resend that records what it was asked to send."""
    sent: list[dict[str, Any]] = []

    def resend(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer re_test" and request.headers["user-agent"]
        sent.append({**json.loads(request.content), "key": request.headers["idempotency-key"]})
        return httpx.Response(200, json={"id": str(uuid.uuid4())})

    monkeypatch.setattr(get_settings(), "resend_api_key", "re_test")
    monkeypatch.setattr(email, "transport", httpx.MockTransport(resend))
    return sent


@pytest.fixture
def retention_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "retention_enabled", True)
    monkeypatch.setattr(get_settings(), "plans_enabled", True)


async def _signed_up(p: Principal) -> str:
    address = f"{p.owner_id.hex[:12]}@example.com"
    async with system_session() as db:
        db.add(Workspace(id=p.workspace_id, owner_id=p.owner_id, name="Personal"))
        await db.flush()
        db.add(User(id=p.owner_id, auth_sub=p.owner_id, email=address, workspace_id=p.workspace_id))
        await db.commit()
    return address


async def _idle(document_id: str, days: int) -> None:
    async with system_session() as db:
        await db.execute(
            update(Document)
            .where(Document.id == uuid.UUID(document_id))
            .values(last_opened_at=NOW - timedelta(days=days))
        )
        await db.commit()


async def _exists(document_id: str) -> bool:
    async with system_session() as db:
        return await db.get(Document, uuid.UUID(document_id)) is not None


# Retention ---------------------------------------------------------------------------------------------------------


def _sub(status: str, end: datetime) -> Subscription:
    return Subscription(owner_id=uuid.uuid4(), plan="pro", status=status, current_period_end=end)


@pytest.mark.usefixtures("retention_on")
def test_the_deletion_date_rule() -> None:
    opened = NOW - timedelta(days=100)
    assert retention.scheduled(opened, None, None, NOW) == NOW + timedelta(days=14)  # never before a warning
    assert retention.scheduled(opened, NOW - timedelta(days=30), None, NOW) == opened + timedelta(days=90)
    assert retention.scheduled(NOW, None, None, NOW) == NOW + timedelta(days=90)
    assert retention.scheduled(opened, None, _sub("active", NOW + timedelta(days=1)), NOW) is None  # paid: kept
    ended = NOW - timedelta(days=10)
    assert retention.scheduled(opened, NOW - timedelta(days=30), _sub("canceled", ended), NOW) == ended + timedelta(
        days=30
    )  # grace after Pro ends outlasts the idle date
    assert retention.shown(NOW + timedelta(days=13), NOW) and retention.shown(NOW + timedelta(days=40), NOW) is None


def test_retention_is_off_unless_switched_on() -> None:
    assert retention.scheduled(NOW - timedelta(days=999), None, None, NOW) is None


@pytest.mark.usefixtures("retention_on")
async def test_idle_free_documents_are_warned_then_deleted(client: Any, outbox: list[dict[str, Any]]) -> None:
    from backend.tests.test_api import _ready_doc

    p = _intruder()
    address = await _signed_up(p)
    with _as(p):
        doc = await _ready_doc(client)
        kept = await _ready_doc(client)
        assert all(d["deletes_at"] is None for d in (await client.get("/api/documents")).json())
    await _idle(doc["id"], 100)
    await _idle(kept["id"], 100)
    async with system_session() as db:
        key = await db.scalar(select(DocumentVersion.storage_key).where(DocumentVersion.document_id == doc["id"]))

    first = await retention.sweep(NOW)
    assert first["warned"] >= 2 and first["deleted"] == 0
    mine = [m for m in outbox if m["to"] == [address]]
    assert len(mine) == 1 and mine[0]["key"].startswith(f"retention-warning/{p.owner_id}/")
    assert "2 documents will be deleted" in mine[0]["subject"] and "report" in mine[0]["text"]
    with _as(p):
        listed = {d["id"]: d["deletes_at"] for d in (await client.get("/api/documents")).json()}
        assert listed[doc["id"]] and listed[kept["id"]]  # the list shows the date too
        await client.get(f"/api/sessions/{kept['sid']}/messages")  # opening one keeps it

    assert (await retention.sweep(NOW + timedelta(days=13)))["deleted"] == 0  # the warning gets its 14 days
    later = await retention.sweep(NOW + timedelta(days=15))
    assert later["deleted"] >= 1
    assert not await _exists(doc["id"]) and await _exists(kept["id"])
    assert key is not None and await get_storage().exists(key)  # `kept` has the same bytes: the file stays


@pytest.mark.usefixtures("retention_on")
async def test_nothing_is_deleted_until_a_warning_goes_out(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.tests.test_api import _ready_doc

    p = _intruder()
    await _signed_up(p)
    with _as(p):
        doc = await _ready_doc(client)
    await _idle(doc["id"], 200)
    monkeypatch.setattr(get_settings(), "resend_api_key", "re_test")
    monkeypatch.setattr(email, "transport", httpx.MockTransport(lambda r: httpx.Response(500)))
    await retention.sweep(NOW)
    await retention.sweep(NOW + timedelta(days=30))
    assert await _exists(doc["id"])  # Resend kept failing: still unwarned, so still here


@pytest.mark.usefixtures("retention_on")
async def test_a_paid_plan_keeps_idle_documents(client: Any) -> None:
    from backend.tests.test_api import _ready_doc

    p = _intruder()
    with _as(p):
        doc = await _ready_doc(client)
    async with system_session() as db:
        db.add(
            Subscription(owner_id=p.owner_id, plan="pro", status="active", current_period_end=NOW + timedelta(days=9))
        )
        await db.commit()
    await _idle(doc["id"], 400)
    await retention.sweep(NOW)
    await retention.sweep(NOW + timedelta(days=8))
    assert await _exists(doc["id"])


# Account deletion --------------------------------------------------------------------------------------------------


async def test_deleting_an_account_locks_it_until_restored(client: Any, outbox: list[dict[str, Any]]) -> None:
    p = _intruder()
    address = await _signed_up(p)
    with _as(p):
        doc, _ = await _conversation(client)
        link = (await client.post("/api/shares", json={"session_id": doc["sid"]})).json()
        assert (await client.post("/api/account/delete", json={"confirm": "Delete"})).status_code == 422
        r = await client.post("/api/account/delete", json={"confirm": "delete"})
        assert r.status_code == 200
        when = datetime.fromisoformat(r.json()["deletion_scheduled_for"])
        assert timedelta(days=6, hours=23) < when - NOW < timedelta(days=7, hours=1)
        again = await client.post("/api/account/delete", json={"confirm": "delete"})
        assert again.json()["deletion_scheduled_for"] == r.json()["deletion_scheduled_for"]  # first date kept

        locked = await client.get("/api/documents")
        assert locked.status_code == 423 and locked.json()["error"]["code"] == "account_pending_deletion"
        assert (await client.get("/api/me")).json()["deletion_scheduled_for"] is not None
        assert (await client.get(f"/api/public/shares/{link['token']}")).status_code == 404  # hidden meanwhile

        assert (await client.post("/api/account/restore")).json() == {"deletion_scheduled_for": None}
        assert (await client.get("/api/documents")).status_code == 200
        assert (await client.get("/api/me")).json()["deletion_scheduled_for"] is None
    assert (await client.get(f"/api/public/shares/{link['token']}")).status_code == 200
    sent = [m for m in outbox if m["to"] == [address]]
    assert len(sent) == 1 and sent[0]["key"].startswith(f"account-delete-requested/{p.owner_id}/")


async def test_a_purged_account_leaves_nothing_behind_and_spares_others(
    client: Any, outbox: list[dict[str, Any]]
) -> None:
    from backend.tests.test_api import _ready_doc

    other = _intruder()
    with _as(other):
        theirs = await _ready_doc(client)  # the same bytes as below: one stored file, two owners
    p = _intruder()
    address = await _signed_up(p)
    with _as(p):
        doc, _ = await _conversation(client)
        await client.post("/api/shares", json={"session_id": doc["sid"]})
        await client.post("/api/feedback", json={"kind": "feedback", "text": "bye"})
        await client.post("/api/account/delete", json={"confirm": "delete"})
    async with system_session() as db:
        key = await db.scalar(select(DocumentVersion.storage_key).where(DocumentVersion.document_id == doc["id"]))

    assert await account.purge_due(NOW + timedelta(days=6)) == 0  # still in its grace period
    assert await account.purge_due(NOW + timedelta(days=8)) >= 1
    async with system_session() as db:
        for table in Base.metadata.sorted_tables:
            if "owner_id" in table.c and table.name != "audit_log":
                left = await db.scalar(
                    text(f"SELECT count(*) FROM {table.name} WHERE owner_id = :o"), {"o": p.owner_id}
                )  # noqa: S608
                assert left == 0, f"{table.name} kept {left} rows"
        assert await db.get(User, p.owner_id) is None
        actions = list(await db.scalars(select(AuditLog.action).where(AuditLog.owner_id == p.owner_id)))
        assert actions == ["account.purged"]  # only the record that it happened
    assert key is not None and await get_storage().exists(key)  # the other owner still uses those bytes
    with _as(other):
        assert (await client.get(f"/api/documents/{theirs['id']}/file")).status_code == 200
    assert any(m["key"] == f"account-deleted/{p.owner_id}" and m["to"] == [address] for m in outbox)


async def test_a_restore_after_the_scan_stops_the_purge(client: Any) -> None:
    p = _intruder()
    with _as(p):
        await client.post("/api/account/delete", json={"confirm": "delete"})
        await client.post("/api/account/restore")
    assert await account.purge(p.owner_id, p.workspace_id, NOW + timedelta(days=30)) == 0


async def test_the_sign_in_identity_goes_before_any_data(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []
    status = {"code": 500}

    def auth(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return httpx.Response(status["code"])

    monkeypatch.setattr(supabase, "transport", httpx.MockTransport(auth))
    monkeypatch.setattr(get_settings(), "supabase_url", "https://example.supabase.co")
    monkeypatch.setattr(get_settings(), "supabase_secret_key", "sb_secret")
    sub = uuid.uuid4()
    assert await supabase.delete_user(sub) is False  # retried by the next run
    status["code"] = 404
    assert await supabase.delete_user(sub) is True  # already gone counts as gone
    assert calls[-1] == ("DELETE", f"/auth/v1/admin/users/{sub}")

    monkeypatch.setattr(get_settings(), "auth_provider", "supabase")
    status["code"] = 500
    p = _intruder()
    await _signed_up(p)
    async with system_session() as db:
        db.add(AccountDeletion(owner_id=p.owner_id, workspace_id=p.workspace_id, purge_after=NOW))
        await db.commit()
    assert await account.purge(p.owner_id, p.workspace_id, NOW) == 0
    async with system_session() as db:
        assert await db.get(User, p.owner_id) is not None  # identity failed: no data touched


# Daily sweeps ------------------------------------------------------------------------------------------------------


async def test_the_daily_job_sweeps_expired_links_and_old_counters(client: Any) -> None:
    doc, _ = await _conversation(client)
    link = (await client.post("/api/shares", json={"session_id": doc["sid"]})).json()
    owner = uuid.uuid4()
    async with system_session() as db:
        await db.execute(update(SharedLink).where(SharedLink.id == uuid.UUID(link["id"])).values(expires_at=NOW))
        db.add_all(
            [Usage(owner_id=owner, metric="questions", period=p, used=1) for p in ("2020-01-01", "2020-01", "life")]
            + [Usage(owner_id=owner, metric="questions", period=NOW.strftime("%Y-%m-%d"), used=1)]
        )
        await db.commit()
    out = await maintenance.run_daily(NOW + timedelta(seconds=1))
    assert out["expired.share_links"] >= 1 and out["expired.usage_rows"] >= 2
    async with system_session() as db:
        periods = set(await db.scalars(select(Usage.period).where(Usage.owner_id == owner)))
        assert await db.get(SharedLink, uuid.UUID(link["id"])) is None
    assert periods == {"life", NOW.strftime("%Y-%m-%d")}


async def test_one_failing_step_does_not_stop_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(now: datetime) -> int:
        raise RuntimeError("down")

    monkeypatch.setattr(account, "purge_due", boom)
    out = await maintenance.run_daily()
    assert "accounts_purged" not in out and "expired.share_links" in out and "rate_windows" in out
