"""Tenant isolation (M-Prod part 4b): one owner can never read, change or break another owner's data.

Guards fail when a new table or route skips scoping. The matrix tries every id route as an intruder, the database's
own Row Level Security is tried with raw SQL, and shared content-addressed storage is checked across owners."""

import hashlib
import io
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import Select, select, text
from sqlalchemy.exc import DBAPIError

from backend.api.app import app
from backend.core.config import get_settings
from backend.core.db import APP_ROLE, Base, get_sessionmaker, system_session, tenant_session
from backend.core.models import DocumentVersion
from backend.indexing.embeddings import get_embedder
from backend.ingestion import reuse
from backend.ingestion.pipeline import ingest
from backend.retrieval import retriever
from backend.security.auth import Principal, get_principal
from backend.storage import get_storage
from backend.tests.test_api import _ready_doc, _sse, _upload

pytestmark = pytest.mark.usefixtures("database")

# Tables without both owner_id and workspace_id, and why. A new table must be scoped or added here with a reason.
UNSCOPED = {
    "invites": "admin-only allow list of emails, no owner",
    "users": "the account itself: its id is the owner_id",
    "workspaces": "keyed by owner_id; is the workspace",
    "profiles": "keyed by owner_id (one per account)",
    "subscriptions": "keyed by owner_id (one per account)",
    "usage": "keyed by owner_id (account-wide counters)",
}

# The only modules allowed to open a cross-owner (system) session, and why. Adding one needs review.
SYSTEM_SCOPE = {
    "core/db.py": "defines it",
    "security/auth.py": "account lookup before the owner is known",
    "api/auth.py": "username sign-in, recovery, availability: no owner yet",
    "api/admin.py": "invites and plans for any account (admin token)",
    "api/shares.py": "public share links, resolved by token",
    "core/purge.py": "shared-storage reference count across owners",
    "ingestion/pipeline.py": "worker job carries only a version id; progress updates",
    "observability/tracing.py": "shared trace-run sequence",
    "lifecycle/retention.py": "daily idle-document scan across owners",
    "lifecycle/account.py": "due account deletions; the identity lookup before purging",
    "lifecycle/maintenance.py": "expired share links and old usage counters of every owner",
}

# Routes that take no other-owner id: they act on the caller's own account, are public or are global by design.
NO_FOREIGN_ID = {
    "GET /api/health", "GET /api/formats", "GET /api/models", "GET /api/help", "GET /api/plans",
    "GET /api/documents", "POST /api/documents", "GET /api/sessions", "POST /api/feedback",
    "GET /api/shares", "DELETE /api/shares", "POST /api/account/delete", "POST /api/account/restore",
    "GET /api/profile/avatar", "PUT /api/profile/avatar", "DELETE /api/profile/avatar",
    "GET /api/auth/config", "POST /api/auth/session", "POST /api/auth/logout", "POST /api/auth/login",
    "POST /api/auth/recover", "GET /api/auth/username-available", "GET /api/me", "POST /api/me/username",
    # Admin token holders manage sign-up and plans for any account by design (security/admin.py).
    "GET /api/admin/invites", "POST /api/admin/invites", "DELETE /api/admin/invites/{email}", "POST /api/admin/plans",
    # Public share links: the unguessable token is the capability (test_shares.py).
    "GET /api/public/shares/{token}", "GET /api/public/shares/{token}/file",
    "GET /api/public/shares/{token}/renditions/{name}", "GET /api/public/shares/{token}/outline",
    "GET /api/public/shares/{token}/corrections",
}  # fmt: skip

# Every route that takes an id of something an owner holds, as the intruder calls it. {d} document, {s} session,
# {q} question, {a} answer, {l} share link; {S} is the intruder's own session, used to smuggle in a foreign id.
FOREIGN_ID: dict[str, tuple[str, str, dict[str, Any] | None]] = {
    "GET /api/documents/{document_id}": ("GET", "/api/documents/{d}", None),
    "GET /api/documents/{document_id}/file": ("GET", "/api/documents/{d}/file", None),
    "GET /api/documents/{document_id}/renditions/{name}": ("GET", "/api/documents/{d}/renditions/page-1.json", None),
    "POST /api/documents/{document_id}/cancel": ("POST", "/api/documents/{d}/cancel", None),
    "POST /api/documents/{document_id}/retry": ("POST", "/api/documents/{d}/retry", None),
    "GET /api/documents/{document_id}/corrections": ("GET", "/api/documents/{d}/corrections", None),
    "POST /api/documents/{document_id}/corrections": (
        "POST", "/api/documents/{d}/corrections", {"revision": 0, "revert_all": True},
    ),
    "GET /api/documents/{document_id}/outline": ("GET", "/api/documents/{d}/outline", None),
    "POST /api/sessions": ("POST", "/api/sessions", {"document_id": "{d}"}),
    "PATCH /api/sessions/{session_id}": ("PATCH", "/api/sessions/{s}", {"title": "mine now"}),
    "DELETE /api/sessions/{session_id}": ("DELETE", "/api/sessions/{s}", None),
    "GET /api/sessions/{session_id}/messages": ("GET", "/api/sessions/{s}/messages", None),
    "POST /api/sessions/{session_id}/messages": ("POST", "/api/sessions/{s}/messages", {"question": "revenue?"}),
    "PUT /api/sessions/{session_id}/messages/{message_id}/feedback": (
        "PUT", "/api/sessions/{s}/messages/{a}/feedback", {"rating": "down"},
    ),
    "POST /api/shares": ("POST", "/api/shares", {"session_id": "{s}"}),
    "DELETE /api/shares/{link_id}": ("DELETE", "/api/shares/{l}", None),
    "DELETE /api/admin/documents/{document_id}": ("DELETE", "/api/admin/documents/{d}", None),
}  # fmt: skip

# Foreign ids carried inside the intruder's own session or request body.
SMUGGLED: list[tuple[str, str, dict[str, Any]]] = [
    ("POST", "/api/sessions/{S}/messages", {"question": "edited", "replace_from": "{q}"}),
    ("POST", "/api/sessions/{S}/messages", {"rewrite_of": "{a}", "style": "shorter"}),
    ("PUT", "/api/sessions/{S}/messages/{a}/feedback", {"rating": "up"}),
    ("POST", "/api/shares", {"session_id": "{S}", "message_id": "{a}"}),
    ("POST", "/api/shares", {"session_id": "{s}", "message_id": "{a}", "access": "document"}),
]


def _fill(value: Any, ids: dict[str, str]) -> Any:
    if isinstance(value, str):
        return re.sub(r"\{(\w)\}", lambda m: ids[m.group(1)], value)
    if isinstance(value, dict):
        return {k: _fill(v, ids) for k, v in value.items()}
    return value


@contextmanager
def _as(p: Principal) -> Iterator[None]:
    app.dependency_overrides[get_principal] = lambda: p
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_principal, None)


def _intruder() -> Principal:
    return Principal(uuid.uuid4(), uuid.uuid4(), "intruder")


async def _call(client: Any, method: str, path: str, body: dict[str, Any] | None) -> tuple[int, Any]:
    r = await client.request(method, path, json=body, headers={"X-Admin-Token": "adm"})
    if r.headers.get("content-type", "").startswith("text/event-stream"):
        return r.status_code, _sse(r.text)[0]
    return r.status_code, r.json() if r.content else None


async def _snapshot(client: Any, ids: dict[str, str]) -> list[Any]:
    """Everything the owner can see about the resources the intruder targets."""
    paths = (
        "/api/documents/{d}", "/api/documents/{d}/corrections", "/api/sessions/{s}/messages", "/api/shares",
    )  # fmt: skip
    out = [(await client.get(_fill(p, ids))).json() for p in paths]
    out.append([x for x in (await client.get("/api/sessions")).json() if x["id"] == ids["s"]])
    return out


def select_version(document_id: str) -> Select[DocumentVersion]:
    return select(DocumentVersion).where(DocumentVersion.document_id == uuid.UUID(document_id))


def test_every_table_is_owner_scoped() -> None:
    for name, table in Base.metadata.tables.items():
        if name in UNSCOPED:
            continue
        assert {"owner_id", "workspace_id"} <= set(table.c.keys()), f"{name} lacks owner_id/workspace_id"
    assert set(UNSCOPED) <= set(Base.metadata.tables), "stale UNSCOPED entry"


async def test_row_level_security_is_forced_on_every_owner_table(database: str) -> None:
    async with system_session() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'"
                )
            )
        ).all()
    flags = {name: (on, forced) for name, on, forced in rows}
    for name in set(Base.metadata.tables) - {"invites"}:
        assert flags[name] == (True, True), f"{name}: RLS not enabled and forced"


async def test_the_database_refuses_another_owners_rows_without_any_app_filter(client: Any) -> None:
    doc = await _ready_doc(client)
    count = text(
        "SELECT count(*) FROM blocks b JOIN document_versions v ON v.id = b.version_id WHERE v.document_id = :d"
    )  # no owner filter: only RLS stands in the way
    async with system_session() as db:
        v = await db.scalar(select_version(doc["id"]))
        assert v is not None and await db.scalar(count, {"d": doc["id"]})
    other = _intruder()
    async with tenant_session(other.owner_id, other.workspace_id) as db:
        assert await db.scalar(text("SELECT current_user")) == APP_ROLE  # even when the login role is a superuser
        assert await db.scalar(count, {"d": doc["id"]}) == 0
        changed = text("UPDATE documents SET title = 'x' WHERE id = :d RETURNING id")
        assert (await db.execute(changed, {"d": doc["id"]})).first() is None
        removed = text("DELETE FROM chunks WHERE version_id = :v RETURNING id")
        assert (await db.execute(removed, {"v": v.id})).first() is None
        with pytest.raises(DBAPIError, match="row-level security"):  # can't write rows in someone else's name
            await db.execute(
                text(
                    "INSERT INTO feedback (id, owner_id, workspace_id, kind, text, created_at) "
                    "VALUES (:i, :o, :w, 'feedback', 'x', now())"
                ),
                {"i": uuid.uuid4(), "o": v.owner_id, "w": v.workspace_id},
            )
    async with get_sessionmaker()() as db:  # no scope at all: fail closed
        assert await db.scalar(count, {"d": doc["id"]}) == 0
    async with tenant_session(v.owner_id, v.workspace_id) as db:
        assert await db.scalar(count, {"d": doc["id"]})


def test_system_scope_is_used_only_where_reviewed() -> None:
    root = Path(__file__).parents[1]
    users = {
        str(f.relative_to(root))
        for f in root.rglob("*.py")
        if "tests" not in f.parts and "system_session" in f.read_text()
    }
    assert users == set(SYSTEM_SCOPE), "a new system_session use needs review and an entry in SYSTEM_SCOPE"


def test_every_route_is_classified() -> None:
    routes = {f"{m.upper()} {p}" for p, ops in app.openapi()["paths"].items() for m in ops}
    assert not set(FOREIGN_ID) & NO_FOREIGN_ID
    assert routes == set(FOREIGN_ID) | NO_FOREIGN_ID, "a new route needs an isolation entry above"


async def test_an_intruder_reaches_nothing_and_changes_nothing(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "admin_token", "adm")
    doc = await _ready_doc(client)
    await client.post(f"/api/sessions/{doc['sid']}/messages", json={"question": "What was third quarter revenue?"})
    hist = (await client.get(f"/api/sessions/{doc['sid']}/messages")).json()
    link = (await client.post("/api/shares", json={"session_id": doc["sid"]})).json()
    ids = {"d": doc["id"], "s": doc["sid"], "q": hist[0]["id"], "a": hist[1]["id"], "l": link["id"]}
    before = await _snapshot(client, ids)

    intruder = _intruder()
    with _as(intruder):
        own = await _ready_doc(client)  # the intruder's own document, to smuggle foreign ids through
        ids["S"] = own["sid"]
        nowhere = {**{k: str(uuid.uuid4()) for k in "dsqal"}, "S": own["sid"]}
        for route, (method, path, body) in FOREIGN_ID.items():
            got = await _call(client, method, _fill(path, ids), _fill(body, ids))
            missing = await _call(client, method, _fill(path, nowhere), _fill(body, nowhere))
            assert got == missing, f"{route}: {got} differs from a missing id's {missing}"  # no existence oracle
            assert got[0] == 404 or (got[0] == 200 and got[1][0] == "error"), f"{route}: {got}"
        for method, path, body in SMUGGLED:
            got = await _call(client, method, _fill(path, ids), _fill(body, ids))
            assert got[0] in (404, 422) or got[1][0] == "error", f"{method} {path} {body}: {got}"
        assert all(d["id"] != doc["id"] for d in (await client.get("/api/documents")).json())
        assert all(s["id"] != doc["sid"] for s in (await client.get("/api/sessions")).json())
        assert all(x["id"] != link["id"] for x in (await client.get("/api/shares")).json())
        assert (await client.delete("/api/shares")).json() == {"deleted": 0}
        assert (await client.get("/api/profile/avatar")).status_code == 404

    assert await _snapshot(client, ids) == before


async def test_retrieval_returns_nothing_for_another_owners_version(client: Any) -> None:
    doc = await _ready_doc(client)
    async with system_session() as db:
        version = await db.scalar(select_version(doc["id"]))
        assert version is not None
        q, embedder, other = "third quarter revenue", get_embedder(), _intruder()
        owner = Principal(version.owner_id, version.workspace_id, "owner")
        assert await retriever.lexical_chunk_ids(db, owner, version.id, q, 5)  # the owner does find it
        assert await retriever.lexical_chunk_ids(db, other, version.id, q, 5) == []
        vec = await embedder.embed_query(q)
        assert await retriever.vector_chunk_ids(db, owner, version.id, vec, 5)
        assert await retriever.vector_chunk_ids(db, other, version.id, vec, 5) == []
        assert await retriever.closest_blocks(db, other, version.id, q) == []
        got = await retriever.retrieve(db, other, version.id, q, embedder, 100_000)
        assert got.blocks == []


@pytest.mark.reuse
async def test_same_bytes_from_two_owners_stay_two_documents(client: Any) -> None:
    from backend.tests.pdfgen import sample_report

    data = sample_report()
    mine = await _ready_doc(client)
    async with system_session() as db:
        mine_v = await db.scalar(select_version(mine["id"]))
    assert mine_v is not None and mine_v.sha256 == hashlib.sha256(data).hexdigest()

    with _as(_intruder()):
        theirs = await _upload(client, data)
        async with system_session() as db:
            theirs_v = await db.scalar(select_version(theirs["id"]))
            assert theirs_v is not None and theirs_v.storage_key == mine_v.storage_key  # one stored file
            assert await reuse.find_twin(db, theirs_v, (mine_v.meta or {}).get("build", "")) is None  # no index
        await ingest(theirs_v.id)
        sid = (await client.post("/api/sessions", json={"document_id": theirs["id"]})).json()["id"]
        assert (await client.delete(f"/api/sessions/{sid}")).json() == {"document_deleted": True}

    assert await get_storage().exists(mine_v.storage_key)  # the other owner's delete left the bytes
    assert (await client.get(f"/api/documents/{mine['id']}/file")).status_code == 200


def _png(seed: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (seed % 256, seed // 256 % 256, 7)).save(buf, "PNG")
    return buf.getvalue()


async def test_a_picture_shared_as_document_and_avatar_survives_either_delete(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "admin_token", "adm")
    data = _png(uuid.uuid4().int % 65536)  # bytes no other test stores
    store = get_storage()

    doc = await _upload(client, data, "photo.png")  # one owner's document...
    with _as(other := _intruder()):
        assert (await client.put("/api/profile/avatar", content=data)).status_code == 200  # ...another's avatar
        assert (await client.delete("/api/profile/avatar")).status_code == 204
    assert (await client.get(f"/api/documents/{doc['id']}/file")).content == data  # avatar delete kept the file

    with _as(other):
        await client.put("/api/profile/avatar", content=data)
    assert (await client.post(f"/api/documents/{doc['id']}/cancel")).status_code == 202
    assert (
        await client.delete(f"/api/admin/documents/{doc['id']}", headers={"X-Admin-Token": "adm"})
    ).status_code == 204
    with _as(other):
        assert (await client.get("/api/profile/avatar")).content == data  # document purge kept the avatar
        await client.delete("/api/profile/avatar")
    assert not await store.exists(hashlib.sha256(data).hexdigest())  # the last user gone, the bytes go
