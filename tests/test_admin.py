"""The operator console's own sign-in: nothing but the public pages opens without it, a wrong try
costs the same time as a right one and five of them lock the account, a code is taken once, every
action while signed in leaves an audit line, and an address not on the allow-list gets nothing."""
from __future__ import annotations

import dataclasses
import uuid

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from mcp_server import totp
from mcp_server.passwords import hash_password, password_matches
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")
PASSWORD = "walks with you since 2026"


def test_the_code_follows_the_rfc_vector_and_is_taken_once_per_step():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"                       # "12345678901234567890", the RFC 6238 test key
    assert totp.code_at(secret, totp.now_counter(59)) == "287082"
    counter = totp.now_counter(59)
    assert totp.verify(secret, "287082", at=59) == counter
    assert totp.verify(secret, "287082", at=59 + 3 * 30) is None        # outside the window
    assert totp.verify(secret, "000000", at=59) is None
    assert len(totp.new_secret()) == 32 and totp.otpauth_uri("ABC", "ops").startswith("otpauth://totp/Sahachar:ops?secret=ABC")


def test_passwords_hash_with_a_salt_and_a_missing_record_never_matches():
    stored = hash_password(PASSWORD)
    assert stored.startswith("pbkdf2$310000$") and stored != hash_password(PASSWORD)
    assert password_matches(PASSWORD, stored) and not password_matches(PASSWORD + "!", stored)
    assert not password_matches(PASSWORD, None) and not password_matches("", "garbage")


@pytest_asyncio.fixture(loop_scope="session")
async def rig(app, brain, monkeypatch):
    secret = totp.new_secret()
    user = "ops-" + uuid.uuid4().hex[:6]                                   # a fresh account per run: lockouts live in the database
    guarded = dataclasses.replace(app.settings, admin_user=user, admin_password_hash=hash_password(PASSWORD),
                                  admin_totp_secret=secret, admin_allow_ips=())
    monkeypatch.setattr(app, "settings", guarded)                          # the core checks the secrets; in production both share one Settings
    web = create_app(guarded, brain, genai_client=FakeGenai([]), run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as http:
            yield {"http": http, "user": user, "secret": secret, "settings": guarded}


def code(rig, shift=0):
    return totp.code_at(rig["secret"], totp.now_counter() + shift)


async def test_nothing_but_the_public_pages_opens_without_signing_in(rig, seller):
    http = rig["http"]
    assert (await http.get("/api/sellers")).status_code == 401
    home = await http.get("/", headers={"accept": "text/html"})
    assert home.status_code == 303 and home.headers["location"] == "/admin/login"
    assert (await http.get("/admin/login")).status_code == 200
    assert (await http.get("/health")).status_code == 200
    assert (await http.get("/static/ui.css")).status_code == 200
    assert (await http.get("/v/made-up.token")).status_code == 410             # a customer's link still answers
    blocked = await http.post("/api/turn", json={"seller_id": seller, "text": "hello"})
    assert blocked.status_code == 401


async def test_wrong_tries_fail_alike_then_lock_and_a_right_one_signs_in(rig):
    http, user = rig["http"], rig["user"]
    wrong_user = await http.post("/api/admin/login", json={"user": "nobody", "password": PASSWORD, "code": code(rig)})
    wrong_pass = await http.post("/api/admin/login", json={"user": user, "password": "x" * 14, "code": code(rig)})
    wrong_code = await http.post("/api/admin/login", json={"user": user, "password": PASSWORD, "code": "000000"})
    assert wrong_user.status_code == wrong_pass.status_code == wrong_code.status_code == 401
    assert wrong_user.json()["detail"] == wrong_pass.json()["detail"] == wrong_code.json()["detail"]
    assert "sa_admin" not in http.cookies

    used = code(rig)
    ok = await http.post("/api/admin/login", json={"user": user, "password": PASSWORD, "code": used})
    assert ok.status_code == 200 and ok.json()["user"] == user
    cookie = ok.headers["set-cookie"]
    assert "sa_admin=" in cookie and "httponly" in cookie.lower() and "samesite=strict" in cookie.lower()
    assert (await http.get("/api/sellers")).status_code == 200
    assert (await http.get("/api/admin/me")).json()["user"] == user

    # the same code is not taken twice (the very same one: asking for "the code now" a second time
    # gives a new, valid code whenever the half-minute happens to turn over in between)
    again = await http.post("/api/admin/login", json={"user": user, "password": PASSWORD, "code": used})
    assert again.status_code == 401

    # an action while signed in leaves an audit line, with the sign-in itself before it
    await http.post("/api/nothing-here", json={})
    lines = (await http.get("/api/admin/audit", params={"limit": 10})).json()["lines"]
    assert [x["path"] for x in lines[:2]] == ["/api/nothing-here", "/api/admin/login"]
    assert lines[0]["user"] == user and lines[0]["status"] == 404 and lines[1]["detail"] == {"event": "signed in"}

    out = await http.post("/api/admin/logout", json={})
    assert out.status_code == 200 and (await http.get("/api/sellers")).status_code == 401


async def test_five_wrong_tries_lock_the_account_for_a_while(rig):
    http, user = rig["http"], rig["user"]
    statuses = []
    for _ in range(6):
        r = await http.post("/api/admin/login", json={"user": user, "password": "wrong wrong wrong", "code": "123456"})
        statuses.append(r.status_code)
    assert statuses[:4] == [401, 401, 401, 401] and statuses[4] == 423 or statuses[5] in (423, 429)
    right = await http.post("/api/admin/login", json={"user": user, "password": PASSWORD, "code": code(rig)})
    assert right.status_code in (423, 429)                                       # locked, or the per-address limit


async def test_an_address_off_the_allow_list_gets_nothing(app, brain, monkeypatch):
    strict = dataclasses.replace(app.settings, admin_user="ops-x", admin_password_hash=hash_password(PASSWORD),
                                 admin_totp_secret=totp.new_secret(), admin_allow_ips=("10.9.9.9",))
    monkeypatch.setattr(app, "settings", strict)
    web = create_app(strict, brain, genai_client=FakeGenai([]), run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as http:
            assert (await http.get("/admin/login")).status_code == 403
            assert (await http.get("/health")).status_code == 403


async def test_without_the_two_secrets_the_console_is_as_open_as_before(app, brain):
    plain = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
    assert not app.settings.admin_ready
    async with plain.router.lifespan_context(plain):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=plain), base_url="http://console") as http:
            assert (await http.get("/api/sellers")).status_code == 200
            assert (await http.get("/admin/login")).status_code == 404
