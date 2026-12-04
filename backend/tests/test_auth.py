"""Supabase Auth: JWT checks against a local JWKS, first sign-in and invites, the media cookie, username sign-in,
password reset, and tenant separation between two signed-in users."""

import json
import time
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from backend.core.config import get_settings
from backend.security import accounts, auth, supabase

URL = "https://proj.supabase.co"
ISS = f"{URL}/auth/v1"
_rsa = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_ec = ec.generate_private_key(ec.SECP256R1())
_other = rsa.generate_private_key(public_exponent=65537, key_size=2048)  # not in the JWKS


def _jwk(key: Any, kid: str, alg: str) -> dict[str, Any]:
    algo = jwt.algorithms.RSAAlgorithm if alg == "RS256" else jwt.algorithms.ECAlgorithm
    d: dict[str, Any] = json.loads(algo.to_jwk(key.public_key()))
    return {**d, "kid": kid, "alg": alg, "use": "sig"}


JWKS = {"keys": [_jwk(_rsa, "rsa-1", "RS256"), _jwk(_ec, "ec-1", "ES256")]}


def token(
    sub: uuid.UUID | None = None,
    email: str = "ada@example.com",
    *,
    key: Any = _rsa,
    kid: str = "rsa-1",
    alg: str = "RS256",
    exp_in: int = 3600,
    **over: Any,
) -> str:
    claims = {
        "sub": str(sub or uuid.uuid4()),
        "email": email,
        "aud": "authenticated",
        "role": "authenticated",
        "iss": ISS,
        "iat": int(time.time()),
        "exp": int(time.time()) + exp_in,
        **over,
    }
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": kid})


@pytest.fixture
def supa(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[httpx.Request]]:
    """Supabase mode with a local JWKS and a fake Supabase Auth server; yields the requests it received."""
    s = get_settings()
    for k, v in {
        "auth_provider": "supabase",
        "supabase_url": URL,
        "supabase_anon_key": "anon-key",
        "auth_signup_open": False,
        "app_url": "https://app.example.com",
    }.items():
        monkeypatch.setattr(s, k, v)
    auth.jwks_client.cache_clear()
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: JWKS)
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path.endswith("/token"):
            body = json.loads(req.content)
            if body["password"] == "right":
                return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "expires_in": 3600})
            return httpx.Response(400, json={"error": "invalid_grant"})
        if req.url.path.endswith("/invite"):
            if json.loads(req.content)["email"].startswith("member"):
                return httpx.Response(
                    422,
                    json={"code": "email_exists", "msg": "A user with this email address has already been registered"},
                )
            return httpx.Response(200, json={"id": str(uuid.uuid4())})
        return httpx.Response(200, json={})

    monkeypatch.setattr(supabase, "transport", httpx.MockTransport(handler))
    accounts.forget()
    yield seen
    accounts.forget()
    auth.jwks_client.cache_clear()


async def _invite(client: Any, email: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "admin_token", "adm")
    r = await client.post("/api/admin/invites", json={"email": email}, headers={"X-Admin-Token": "adm"})
    assert r.status_code == 200


def _email(name: str) -> str:
    """A fresh address per test: accounts persist in the shared test database."""
    return f"{name}-{uuid.uuid4().hex[:8]}@example.com"


def _bearer(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


# --- token checks --------------------------------------------------------------------------------------------------


def test_verify_accepts_rs256_and_es256(supa: object) -> None:
    assert auth.verify(token())["email"] == "ada@example.com"
    assert auth.verify(token(key=_ec, kid="ec-1", alg="ES256"))["role"] == "authenticated"


@pytest.mark.parametrize(
    ("bad", "code"),
    [
        ({"exp_in": -120}, "token_expired"),
        ({"aud": "anon"}, "bad_token"),
        ({"iss": "https://evil.supabase.co/auth/v1"}, "bad_token"),
        ({"role": "anon"}, "bad_token"),
        ({"email": ""}, "bad_token"),
        ({"key": _other}, "bad_token"),  # signed by a key not in the JWKS, same kid
        ({"kid": "unknown"}, "bad_token"),
    ],
)
def test_verify_rejects(supa: object, bad: dict[str, Any], code: str) -> None:
    from backend.core.errors import Unauthorized

    with pytest.raises(Unauthorized) as e:
        auth.verify(token(**bad))
    assert e.value.code == code


def test_verify_refuses_shared_secret_and_unsigned_tokens(supa: object) -> None:
    from backend.core.errors import Unauthorized

    claims = {"sub": str(uuid.uuid4()), "email": "a@b.c", "aud": "authenticated", "role": "authenticated", "iss": ISS}
    hs = jwt.encode(
        {**claims, "exp": int(time.time()) + 60}, "a-shared-secret-of-at-least-32-bytes!", algorithm="HS256"
    )
    none = jwt.encode({**claims, "exp": int(time.time()) + 60}, None, algorithm="none")  # type: ignore[arg-type]
    for t in (hs, none, "not-a-jwt"):
        with pytest.raises(Unauthorized):
            auth.verify(t)


# --- requests ------------------------------------------------------------------------------------------------------


async def test_no_token_is_401_and_config_says_supabase(client: Any, supa: object) -> None:
    r = await client.get("/api/documents")
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"
    cfg = (await client.get("/api/auth/config")).json()
    assert cfg == {
        "provider": "supabase",
        "supabase_url": URL,
        "supabase_anon_key": "anon-key",
        "signup_open": False,
        "support_email": "",  # tests run without config.json
        "deletion_grace_days": 7,  # the danger zone says how long a deleted account can be restored
    }


async def test_uninvited_email_is_refused_and_no_account_is_made(client: Any, supa: object) -> None:
    from backend.core.db import system_session
    from backend.core.models import User

    sub = uuid.uuid4()
    r = await client.get("/api/documents", headers=_bearer(token(sub, "stranger@example.com")))
    assert r.status_code == 403 and r.json()["error"]["code"] == "not_invited"
    async with system_session() as db:
        assert await db.get(User, sub) is None


async def test_first_sign_in_makes_account_workspace_and_keeps_signup_username(
    client: Any, supa: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    email, name = _email("grace"), f"Grace_{uuid.uuid4().hex[:6]}"
    await _invite(client, email.upper(), monkeypatch)
    t = token(email=email, user_metadata={"username": name})
    me = (await client.get("/api/me", headers=_bearer(t))).json()
    assert me["email"] == email and me["username"] == name.lower() and me["provider"] == "supabase"
    again = (await client.get("/api/me", headers=_bearer(t))).json()
    assert again["workspace_id"] == me["workspace_id"]  # same workspace on every request
    accounts.forget()
    assert (await client.get("/api/me", headers=_bearer(t))).json()["workspace_id"] == me["workspace_id"]


async def test_open_signup_lets_anyone_in(client: Any, supa: object, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "auth_signup_open", True)
    r = await client.get("/api/documents", headers=_bearer(token(email=_email("anyone"))))
    assert r.status_code == 200


async def test_cookie_works_for_reads_only(client: Any, supa: object, monkeypatch: pytest.MonkeyPatch) -> None:
    email = _email("ada")
    await _invite(client, email, monkeypatch)
    t = token(email=email)
    r = await client.post("/api/auth/session", headers=_bearer(t))
    assert r.status_code == 200
    cookie = r.headers["set-cookie"]
    assert f"{auth.COOKIE}=" in cookie and "HttpOnly" in cookie and "Path=/api" in cookie
    assert "Secure" in cookie and "samesite=lax" in cookie.lower() and "Max-Age=" in cookie
    client.cookies.set(auth.COOKIE, t)
    assert (await client.get("/api/documents")).status_code == 200  # GET: the cookie is enough (media loads)
    r = await client.post("/api/sessions", json={"document_id": str(uuid.uuid4())})
    assert r.status_code == 401  # a write never accepts the cookie: no cross-site request can act as the user
    r = await client.post("/api/auth/logout")
    assert r.status_code == 204 and f'{auth.COOKIE}=""' in r.headers["set-cookie"]
    client.cookies.clear()


async def test_username_sign_in_and_reset_never_reveal_the_email(
    client: Any, supa: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    email, name = _email("ada"), f"ada_{uuid.uuid4().hex[:6]}"
    await _invite(client, email, monkeypatch)
    t = token(email=email)
    r = await client.post("/api/me/username", json={"username": name.upper()}, headers=_bearer(t))
    assert r.json()["username"] == name

    supa.clear()
    r = await client.post("/api/auth/login", json={"identifier": name.upper(), "password": "right"})
    assert r.status_code == 200 and r.json() == {"access_token": "at", "refresh_token": "rt", "expires_in": 3600}
    assert email not in r.text and json.loads(supa[0].content)["email"] == email
    wrong = await client.post("/api/auth/login", json={"identifier": name, "password": "nope"})
    nobody = await client.post("/api/auth/login", json={"identifier": "ghost", "password": "nope"})
    assert wrong.status_code == nobody.status_code == 401 and wrong.json() == nobody.json()

    supa.clear()
    for ident in (name, "ghost", "Someone@Example.com"):
        assert (await client.post("/api/auth/recover", json={"identifier": ident})).status_code == 204
    sent = [json.loads(r.content)["email"] for r in supa if r.url.path.endswith("/recover")]
    assert sent == [email, "someone@example.com"]  # ghost: nothing sent, same answer
    assert all(r.url.params["redirect_to"] == "https://app.example.com" for r in supa)
    assert all(r.headers["apikey"] == "anon-key" for r in supa)


async def test_usernames_are_unique_and_validated(client: Any, supa: object, monkeypatch: pytest.MonkeyPatch) -> None:
    e1, e2, taken = _email("u1"), _email("u2"), f"taken_{uuid.uuid4().hex[:6]}"
    for e in (e1, e2):
        await _invite(client, e, monkeypatch)
    a, b = token(email=e1), token(email=e2)
    assert (await client.post("/api/me/username", json={"username": taken}, headers=_bearer(a))).status_code == 200
    r = await client.post("/api/me/username", json={"username": taken.upper()}, headers=_bearer(b))
    assert r.status_code == 409 and r.json()["error"]["code"] == "username_taken"
    for bad in ("ab", "admin", "-dash", "has space"):
        r = await client.post("/api/me/username", json={"username": bad}, headers=_bearer(b))
        assert r.status_code == 422
    avail = (await client.get("/api/auth/username-available", params={"name": taken})).json()
    assert avail["available"] is False
    fresh = f"fresh_{uuid.uuid4().hex[:6]}"
    assert (await client.get("/api/auth/username-available", params={"name": fresh})).json()["available"]


async def test_two_users_never_see_each_others_documents(
    client: Any, supa: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    e1, e2 = _email("one"), _email("two")
    for e in (e1, e2):
        await _invite(client, e, monkeypatch)
    one, two = _bearer(token(email=e1)), _bearer(token(email=e2))
    r = await client.post(
        "/api/documents?filename=notes.txt",
        content=b"Private notes of user one.",
        headers={**one, "Content-Type": "text/plain"},
    )
    assert r.status_code in (200, 201, 202), r.text
    doc_id = r.json()["id"]
    assert [d["id"] for d in (await client.get("/api/documents", headers=one)).json()] == [doc_id]
    assert (await client.get("/api/documents", headers=two)).json() == []
    assert (await client.get(f"/api/documents/{doc_id}", headers=two)).status_code == 404
    assert (await client.get(f"/api/documents/{doc_id}/file", headers=two)).status_code == 404


async def test_local_mode_hides_supabase_endpoints(client: Any) -> None:
    assert (await client.get("/api/auth/config")).json()["provider"] == "local"
    assert (await client.post("/api/auth/login", json={"identifier": "a", "password": "b"})).status_code == 404
    assert (await client.get("/api/me")).json()["provider"] == "local"


async def test_invite_emails_the_link_with_the_secret_key(
    client: Any, supa: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "admin_token", "adm")
    admin = {"X-Admin-Token": "adm"}
    email = _email("invitee")
    r = await client.post("/api/admin/invites", json={"email": email}, headers=admin)
    assert r.json()["email_sent"] is False  # no secret key: list only, no email
    assert not [q for q in supa if q.url.path.endswith("/invite")]

    monkeypatch.setattr(get_settings(), "supabase_secret_key", "sb_secret_test")
    r = await client.post("/api/admin/invites", json={"email": email.upper()}, headers=admin)
    assert r.json() == {"email": email, "email_sent": True, "note": "Invite email sent."}
    sent = [q for q in supa if q.url.path.endswith("/invite")][-1]
    assert sent.headers["apikey"] == "sb_secret_test" and sent.headers["authorization"] == "Bearer sb_secret_test"
    assert sent.url.params["redirect_to"] == "https://app.example.com" and json.loads(sent.content) == {"email": email}

    r = await client.post("/api/admin/invites", json={"email": _email("member")}, headers=admin)
    assert r.json()["email_sent"] is False and "sign in" in r.json()["note"]
    assert email in (await client.get("/api/admin/invites", headers=admin)).json()


async def test_recreated_identity_keeps_the_same_account_and_documents(
    client: Any, supa: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The Supabase user was deleted and signed up again (or came back through Google): new `sub`, same email.
    email = _email("again")
    await _invite(client, email, monkeypatch)
    first = _bearer(token(uuid.uuid4(), email))
    r = await client.post(
        "/api/documents?filename=a.txt",
        content=b"Kept across identities.",
        headers={**first, "Content-Type": "text/plain"},
    )
    doc_id = r.json()["id"]
    ws = (await client.get("/api/me", headers=first)).json()["workspace_id"]
    second = _bearer(token(uuid.uuid4(), email))
    r = await client.get("/api/me", headers=second)
    assert r.status_code == 200 and r.json()["workspace_id"] == ws
    assert [d["id"] for d in (await client.get("/api/documents", headers=second)).json()] == [doc_id]
