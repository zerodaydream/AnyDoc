"""Plans and quotas: Free limits refuse before work starts, failures give back what they took, Pro and the trial
open what Free can't, and the local (plans off) mode stays unlimited."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete

from backend.billing import usage
from backend.billing.gates import pick
from backend.billing.plans import PlanState, ProRequired, limits_of
from backend.core.config import get_settings
from backend.core.db import system_session
from backend.core.errors import InvalidFile
from backend.core.models import ChatSession, Document, Subscription, Usage
from backend.ingestion import pipeline
from backend.ingestion.pipeline import ingest
from backend.tests.audiogen import tones
from backend.tests.pdfgen import sample_report
from backend.tests.test_auth import _bearer, _email, _invite, supa, token  # noqa: F401  (supa is a fixture)

pytestmark = pytest.mark.usefixtures("database")
OWNER = get_settings().local_owner_id


@pytest.fixture
async def free(monkeypatch: pytest.MonkeyPatch) -> None:
    """Plans on, and the local owner starts as a fresh Free account."""
    monkeypatch.setattr(get_settings(), "plans_enabled", True)
    monkeypatch.setattr(get_settings(), "free_models", ["gemini-3.5-flash-lite"])
    monkeypatch.setattr(get_settings(), "large_models", ["big-model"])
    async with system_session() as db:
        for table in (Usage, Subscription, ChatSession, Document):
            await db.execute(delete(table).where(table.owner_id == OWNER))
        await db.commit()


async def _pro(days: int = 30, status: str = "active") -> None:
    async with system_session() as db:
        db.add(
            Subscription(
                owner_id=OWNER, plan="pro", status=status, current_period_end=datetime.now(UTC) + timedelta(days=days)
            )
        )
        await db.commit()


async def _upload(client: Any, data: bytes, name: str) -> Any:
    return await client.post("/api/documents", params={"filename": name}, content=data)


async def _doc(client: Any) -> str:
    r = await _upload(client, sample_report(), "report.pdf")
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def test_period_keys_and_resets() -> None:
    at = datetime(2026, 12, 31, 22, tzinfo=UTC)
    assert usage.period("day", at) == "2026-12-31" and usage.period("month", at) == "2026-12"
    assert usage.resets_at("day", at) == datetime(2027, 1, 1, tzinfo=UTC)
    assert usage.resets_at("month", at) == datetime(2027, 1, 1, tzinfo=UTC)
    assert usage.resets_at("life", at) is None


def test_config_overrides_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "plan_limits", {"free": {"questions_per_day": 3, "thinking": ["off"]}})
    lim = limits_of("free")
    assert lim.questions_per_day == 3 and lim.thinking == ("off",)
    assert lim.uploads_per_month == 5  # untouched defaults stay


async def test_take_never_passes_the_limit(database: str) -> None:
    owner = uuid.uuid4()
    async with system_session() as db:
        assert [await usage.take(db, owner, "x", "day", 2) for _ in range(3)] == [True, True, False]
        assert await usage.used(db, owner, "x", "day") == 2
        await usage.give_back(db, owner, "x", usage.period("day"))
        assert await usage.used(db, owner, "x", "day") == 1
        assert await usage.take(db, owner, "y", "day", None, 5)  # unlimited is still counted
        assert await usage.used(db, owner, "y", "day") == 5


async def test_plans_off_is_unlimited(client: Any) -> None:
    me = (await client.get("/api/me")).json()
    assert me["plan"]["plan"] == "local" and me["plan"]["limits"]["questions_per_day"] is None


async def test_free_monthly_uploads_are_capped_with_a_clear_429(client: Any, free: None) -> None:
    for _ in range(5):
        await _doc(client)
    r = await _upload(client, sample_report(), "sixth.pdf")
    assert r.status_code == 429
    err = r.json()["error"]
    assert err["code"] == "quota_exceeded" and err["metric"] == "uploads" and err["limit"] == 5
    assert err["upgrade"] is True and err["resets_at"].startswith(usage.resets_at("month").date().isoformat())  # type: ignore[union-attr]


async def test_free_file_size_and_storage(client: Any, free: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "plan_limits", {"free": {"max_file_mb": 0}})
    r = await _upload(client, sample_report(), "big.pdf")
    assert r.status_code == 403 and r.json()["error"]["code"] == "pro_required"
    monkeypatch.setattr(get_settings(), "plan_limits", {"free": {"storage_mb": 0}})
    r = await _upload(client, sample_report(), "full.pdf")
    assert r.status_code == 429 and r.json()["error"]["metric"] == "storage_mb"


async def test_free_gets_one_audio_try_and_a_failed_file_gives_it_back(
    client: Any, free: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    wav = tones([(0.2, 0.6)], 1.0)
    first = await _upload(client, wav, "a.wav")
    assert first.status_code == 201, first.text
    r = await _upload(client, wav, "b.wav")
    assert r.status_code == 429 and r.json()["error"]["metric"] == "media_taste"

    def no_speech(*_: Any, **__: Any) -> Any:
        raise InvalidFile("no_speech", "No speech was found in this recording.")

    monkeypatch.setattr(pipeline, "run_sandboxed", no_speech)
    await ingest(uuid.UUID(client.enqueued[-1]))  # the file fails, so the free try and the upload come back
    assert (await client.get(f"/api/documents/{first.json()['id']}")).json()["status"] == "failed"
    me = (await client.get("/api/me")).json()["plan"]
    assert me["usage"]["media_taste"] == 0 and me["usage"]["uploads"] == 0
    assert (await _upload(client, wav, "c.wav")).status_code == 201


async def test_free_sessions_are_capped(client: Any, free: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "plan_limits", {"free": {"active_sessions": 1}})
    doc = await _doc(client)
    assert (await client.post("/api/sessions", json={"document_id": doc})).status_code == 201
    r = await client.post("/api/sessions", json={"document_id": doc})
    assert r.status_code == 429 and r.json()["error"]["metric"] == "active_sessions"


async def test_free_questions_models_and_thinking(client: Any, free: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "plan_limits", {"free": {"questions_per_day": 1}})
    doc = await _doc(client)
    await ingest(uuid.UUID(client.enqueued[-1]))
    sid = (await client.post("/api/sessions", json={"document_id": doc})).json()["id"]
    ask = f"/api/sessions/{sid}/messages"
    big = await client.post(ask, json={"question": "Revenue?", "model": get_settings().default_model})
    if get_settings().default_model not in get_settings().free_models:
        assert big.status_code == 403 and big.json()["error"]["code"] == "pro_required"
    deep = await client.post(ask, json={"question": "Revenue?", "thinking": "high"})
    assert deep.status_code == 403
    ok = await client.post(ask, json={"question": "Revenue?"})
    assert ok.status_code == 200 and "event: done" in ok.text
    again = await client.post(ask, json={"question": "Revenue?"})
    assert again.status_code == 429 and again.json()["error"]["metric"] == "questions_day"


def test_pick_lowers_defaults_and_refuses_explicit_choices(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "free_models", [s.llm_fast_model])
    state = PlanState("free", "free", None, limits_of("free"))
    model, level = pick(state, None, None)
    assert model in s.free_models and level in ("off", "minimal", "low")
    with pytest.raises(ProRequired):
        pick(state, None, "xhigh")
    pro = PlanState("pro", "active", None, limits_of("pro"))
    assert pick(pro, None, "high")[1] == "high"


async def test_pro_and_trial_lift_free_limits_and_lapse_back(client: Any, free: None) -> None:
    await _pro()
    me = (await client.get("/api/me")).json()["plan"]
    assert me["plan"] == "pro" and me["limits"]["media"] is True and me["limits"]["uploads_per_month"] == 300
    wav = tones([(0.2, 0.6)], 1.0)
    assert (await _upload(client, wav, "a.wav")).status_code == 201
    assert (await _upload(client, wav, "b.wav")).status_code == 201  # no one-file try on Pro
    async with system_session() as db:
        sub = await db.get(Subscription, OWNER)
        assert sub is not None
        sub.current_period_end = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()
    assert (await client.get("/api/me")).json()["plan"]["plan"] == "free"  # lapsed: Free again, files kept
    assert len((await client.get("/api/documents")).json()) >= 2


async def test_admin_grants_and_ends_pro(client: Any, free: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.models import User, Workspace

    monkeypatch.setattr(get_settings(), "admin_token", "t")
    uid, email = uuid.uuid4(), f"plan-{uuid.uuid4().hex[:8]}@example.com"
    async with system_session() as db:
        ws = Workspace(id=uuid.uuid4(), owner_id=uid, name="Personal")
        db.add(ws)
        await db.flush()
        db.add(User(id=uid, auth_sub=uid, email=email, workspace_id=ws.id))
        await db.commit()
    h = {"X-Admin-Token": "t"}
    r = await client.post("/api/admin/plans", json={"email": email, "plan": "pro", "days": 30}, headers=h)
    assert r.status_code == 200
    async with system_session() as db:
        from backend.billing.plans import plan_for

        assert (await plan_for(db, uid)).plan == "pro"
    await client.post("/api/admin/plans", json={"email": email, "plan": "free"}, headers=h)
    async with system_session() as db:
        assert (await plan_for(db, uid)).plan == "free"


@pytest.mark.usefixtures("supa")
async def test_new_account_starts_a_pro_trial(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "plans_enabled", True)
    email = _email("trial")
    await _invite(client, email, monkeypatch)
    plan = (await client.get("/api/me", headers=_bearer(token(email=email)))).json()["plan"]
    assert plan["plan"] == "pro" and plan["status"] == "trialing"
    days = (datetime.fromisoformat(plan["period_end"]) - datetime.now(UTC)).days
    assert get_settings().trial_days - 1 <= days <= get_settings().trial_days


async def test_plans_page_lists_both_plans_and_the_price(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "plans_enabled", True)
    body = (await client.get("/api/plans")).json()
    assert body["enabled"] is True and body["pro_price_usd"] == get_settings().pro_price_usd
    assert body["free"]["questions_per_day"] == 15 and body["pro"]["questions_per_day"] == 100
    assert body["free"]["media"] is False and body["pro"]["media"] is True


async def test_trial_has_a_total_question_cap_and_no_excluded_models(
    client: Any, free: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = get_settings()
    blocked = next(m for m in s.allowed_models if m != s.default_model)
    monkeypatch.setattr(s, "plan_limits", {"trial": {"trial_questions": 2, "excluded_models": [blocked]}})
    await _pro(days=14, status="trialing")
    me = (await client.get("/api/me")).json()["plan"]
    assert me["limits"]["trial_questions"] == 2 and blocked not in me["models"] and s.default_model in me["models"]
    doc = await _doc(client)
    await ingest(uuid.UUID(client.enqueued[-1]))
    sid = (await client.post("/api/sessions", json={"document_id": doc})).json()["id"]
    ask = f"/api/sessions/{sid}/messages"
    refused = await client.post(ask, json={"question": "Revenue?", "model": blocked})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "pro_required"
    for _ in range(2):
        ok = await client.post(ask, json={"question": "Revenue?"})
        assert ok.status_code == 200 and "event: done" in ok.text
    over = await client.post(ask, json={"question": "Revenue?"})
    err = over.json()["error"]
    assert over.status_code == 429 and err["metric"] == "trial_questions" and err["upgrade"] is True
    assert err["resets_at"] is None  # the trial's questions don't come back
    assert (await client.get("/api/me")).json()["plan"]["usage"]["trial_questions"] == 2


async def test_paid_pro_has_no_trial_cap(client: Any, free: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "plan_limits", {"trial": {"trial_questions": 1, "excluded_models": ["x"]}})
    await _pro()
    me = (await client.get("/api/me")).json()["plan"]
    assert me["limits"]["trial_questions"] is None and me["models"] is None


def test_pick_swaps_an_excluded_default_for_an_allowed_model(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "plan_limits", {"trial": {"excluded_models": [s.default_model]}})
    state = PlanState("pro", "trialing", None, limits_of("trial"))
    model, _ = pick(state, None, None)
    assert model != s.default_model and model in s.allowed_models


@pytest.mark.usefixtures("supa")
async def test_open_sign_up_without_an_invite_starts_on_free(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "plans_enabled", True)
    monkeypatch.setattr(get_settings(), "auth_signup_open", True)
    plan = (await client.get("/api/me", headers=_bearer(token(email=_email("walkin"))))).json()["plan"]
    assert plan["plan"] == "free" and plan["status"] == "free"
