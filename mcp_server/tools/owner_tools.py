"""The owner's own sign-in: an invite link from whoever runs the service, a six-digit PIN the
owner chooses, and a session per device. Plus the browser subscriptions reminders are pushed to.

All of this happens before it is known which business is asking, so these are operations
tools on the admin connection, reachable only with the service token. The owner's app is a
channel like any other: it calls these and holds no credentials of its own.

A six-digit PIN is short, so the defence is in the handling: five wrong tries lock sign-in for
fifteen minutes, the hash is slow and mixes in a secret that is not in the database, and a new
PIN signs every device out.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
import secrets
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from ..memory import getting_started
from ..registry import Identity, SellerCtx, tool
from ..sharing import sign, unsign
from ..util import jsonable

LOCK_AFTER, LOCK_FOR = 5, timedelta(minutes=15)
PUSH_SERVICES = ("fcm.googleapis.com", "push.services.mozilla.com", "notify.windows.com", "push.apple.com")
INVITE_LIFE = 7 * 24 * 3600
ROUNDS = 310_000
WRONG = "The phone number or PIN is not right."
_PIN = re.compile(r"^\d{6}$")


def weak(pin: str) -> bool:
    """One digit six times, or a straight run up or down: the PINs tried first."""
    steps = {(int(b) - int(a)) % 10 for a, b in zip(pin, pin[1:])}
    return len(set(pin)) == 1 or steps in ({1}, {9})


def hash_pin(pin: str, secret: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    return salt.hex() + "$" + hashlib.pbkdf2_hmac("sha256", pin.encode(), salt + secret.encode(), ROUNDS).hex()


def pin_matches(pin: str, stored: str | None, secret: str) -> bool:
    # A missing record is checked against a dummy, so "no such owner" takes as long as "wrong PIN".
    salt_hex, _, _ = (stored or "00" * 16 + "$").partition("$")
    return hmac.compare_digest(hash_pin(pin, secret, bytes.fromhex(salt_hex)), stored or "")


def phone_digits(phone: str) -> str:
    digits = "".join(ch for ch in phone or "" if ch.isdigit())
    return "91" + digits if len(digits) == 10 else digits


async def open_session(conn: Any, seller_id: Any, days: int, user_agent: str | None, helper_id: Any = None) -> str:
    token = secrets.token_urlsafe(32)
    await conn.execute(
        "insert into owner_sessions (seller_id, token_hash, expires_at, user_agent, helper_id) values ($1, $2, now() + $3, $4, $5)",
        seller_id, hashlib.sha256(token.encode()).hexdigest(), timedelta(days=days), (user_agent or "")[:200], helper_id)
    return token


async def helper_card(conn: Any, helper_id: Any) -> dict[str, Any] | None:
    if helper_id is None:
        return None
    row = await conn.fetchrow("select id, name, powers from helpers where id = $1 and removed_at is null", helper_id)
    return {"id": str(row["id"]), "name": row["name"], "powers": list(row["powers"])} if row else None


# The wording of what the owner agrees to before anything is kept. The text itself is in the app
# (channels/web/static/i18n.js, keys consent.*). Change the wording and this changes with it.
CONSENT_WORDING = "2026-11-pilot-3"     # pilot-3: a product's photo is kept when the owner asks for it on their list


def consent_version(settings: Any) -> str:
    """What a yes is a yes to: the wording, and which service their words are sent to. If either
    changes, a yes given before no longer counts and the owner is asked again."""
    return f"{CONSENT_WORDING}:{settings.ai_provider}"


async def seller_card(conn: Any, seller_id: Any, version: str) -> dict[str, Any]:
    row = await conn.fetchrow(
        "select id, display_name, business_name, primary_language,"
        " exists(select 1 from consents c where c.seller_id = sellers.id and c.purpose = 'owner_terms'"
        "   and c.revoked_at is null and c.version = $2) as consented from sellers where id = $1", seller_id, version)
    return jsonable(dict(row))


class ConsentArgs(BaseModel):
    language: str = Field("te", max_length=5)


@tool("owner_consent", model=ConsentArgs, scope="ops", kind="control", log=False,
      description="Owner app use: record the owner's own yes to what is kept, with the wording and the language.")
async def owner_consent(sc: SellerCtx, a: ConsentArgs) -> dict[str, Any]:
    await sc.conn.execute(
        "insert into consents (seller_id, subject_kind, purpose, version, language, given_by)"
        " values ($1, 'seller', 'owner_terms', $2, $3, 'owner_app')",
        sc.seller_id, consent_version(sc.app.settings), a.language.lower())
    if a.language.lower() in ("te", "hi", "en"):        # the language they chose to read it in is the one they are answered in
        await sc.conn.execute("update sellers set primary_language = $2 where id = $1", sc.seller_id, a.language.lower())
    return {"status": "done", "version": consent_version(sc.app.settings)}


class Nothing(BaseModel):
    pass


@tool("onboarding_state", model=Nothing, scope="ops", kind="control", log=False,
      description="Channel use: how far the first conversation with a new owner has got.")
async def onboarding_state(sc: SellerCtx, a: Nothing) -> dict[str, Any]:
    agreed = await sc.conn.fetchrow(
        "select granted_at, version, language from consents where purpose = 'owner_terms' and revoked_at is null"
        " and version = $1 order by granted_at desc limit 1", consent_version(sc.app.settings))
    finished = await sc.conn.fetchval("select onboarded_at from sellers where id = $1", sc.seller_id)
    steps = await getting_started(sc)
    just_now = False
    if finished is None and all(s["done"] for s in steps):
        # The basics are in. From here the assistant no longer leads.
        await sc.conn.execute("update sellers set onboarded_at = now() where id = $1", sc.seller_id)
        finished, just_now = True, True
    return {"status": "ok", "consent": jsonable(dict(agreed)) if agreed else None, "consent_version": consent_version(sc.app.settings),
            "finished": finished is not None, "finished_now": just_now,
            "steps": [{"key": s["key"], "done": s["done"]} for s in steps],
            "next": next((s["key"] for s in steps if not s["done"]), None)}


class LaterArgs(BaseModel):
    step: str = Field(description="The getting-to-know question the owner put off: business, sells, people or today.")


@tool("setup_later", model=LaterArgs, kind="control", log=False,
      description="While getting to know a new business: the owner said 'later' or 'not now' (తర్వాత, बाद में) to "
                  "one of your setup questions. That question is not asked again today.")
async def setup_later(sc: SellerCtx, a: LaterArgs) -> dict[str, Any]:
    step = a.step.strip().lower()
    if step not in {"business", "sells", "people", "today"}:
        return {"status": "invalid", "problems": ["step is one of business, sells, people, today."]}
    await sc.conn.execute(
        "update sellers set settings = jsonb_set(settings, '{setup_later}',"
        " coalesce(settings->'setup_later', '{}'::jsonb) || jsonb_build_object($2::text, $3::text)) where id = $1",
        sc.seller_id, step, sc.now.date().isoformat())
    return {"status": "done", "summary": f"Not asking about {step} again today"}


@tool("onboarding_skip", model=Nothing, scope="ops", kind="control", log=False,
      description="Channel use: the owner would rather just start. The assistant stops leading.")
async def onboarding_skip(sc: SellerCtx, a: Nothing) -> dict[str, Any]:
    await sc.conn.execute("update sellers set onboarded_at = now() where id = $1 and onboarded_at is null", sc.seller_id)
    return {"status": "done"}


class SellerArg(BaseModel):
    seller_id: str


@tool("owner_invite", model=SellerArg, scope="ops", kind="write", needs_seller=False, log=False,
      description="Operator use: make a one-time link with which this business's owner sets their PIN and signs in.")
async def owner_invite(app: Any, identity: Identity, a: SellerArg) -> dict[str, Any]:
    nonce = secrets.token_urlsafe(12)
    async with app.db.admin_tx() as conn:
        if not await conn.fetchval("select 1 from sellers where id = $1", a.seller_id):
            return {"status": "not_found", "problems": ["No such business."]}
        await conn.execute(
            "insert into owner_logins (seller_id, invite_nonce) values ($1, $2)"
            " on conflict (seller_id) do update set invite_nonce = excluded.invite_nonce, updated_at = now()",
            a.seller_id, nonce)
    token = sign({"k": "join", "s": a.seller_id, "n": nonce}, app.settings.share_secret, life=INVITE_LIFE)
    base = app.settings.owner_url or f"http://{app.settings.owner_host}:{app.settings.owner_port}"
    return {"status": "done", "invite": token, "link": f"{base}/join/{token}", "valid_days": 7}


class JoinArgs(BaseModel):
    invite: str
    pin: str
    user_agent: str | None = None


@tool("owner_join", model=JoinArgs, scope="ops", kind="write", needs_seller=False, log=False,
      description="Owner app use: use an invite to set the PIN and sign in. The invite then stops working.")
async def owner_join(app: Any, identity: Identity, a: JoinArgs) -> dict[str, Any]:
    claim = unsign(a.invite, app.settings.share_secret)
    if not claim or claim.get("k") not in ("join", "hjoin"):
        return {"status": "invalid", "problems": ["This link is not valid, or it has expired. Ask for a new one."]}
    if not _PIN.match(a.pin) or weak(a.pin):
        return {"status": "invalid", "problems": ["Choose a PIN of six digits that is not one digit repeated or a "
                                                  "run such as 123456."]}
    hashed = await asyncio.to_thread(hash_pin, a.pin, app.settings.share_secret)
    if claim["k"] == "hjoin":
        # A helper's own PIN, for their own phone; the owner's PIN and sessions are untouched.
        async with app.db.admin_tx() as conn:
            nonce = await conn.fetchval("select invite_nonce from helpers where id = $1 and seller_id = $2"
                                        " and removed_at is null for update", str(claim.get("h")), str(claim.get("s")))
            if not nonce or not hmac.compare_digest(nonce, str(claim.get("n"))):
                return {"status": "invalid", "problems": ["This link has already been used. Ask for a new one."]}
            await conn.execute("update helpers set pin_hash = $2, invite_nonce = null, failed_attempts = 0, locked_until = null,"
                               " joined_at = coalesce(joined_at, now()) where id = $1", claim["h"], hashed)
            await conn.execute("delete from owner_sessions where helper_id = $1", claim["h"])
            session = await open_session(conn, claim["s"], app.settings.session_days, a.user_agent, claim["h"])
            return {"status": "done", "session": session, "seller": await seller_card(conn, claim["s"], consent_version(app.settings)),
                    "helper": await helper_card(conn, claim["h"])}
    async with app.db.admin_tx() as conn:
        nonce = await conn.fetchval(
            "select invite_nonce from owner_logins where seller_id = $1 for update", str(claim.get("s")))
        if not nonce or not hmac.compare_digest(nonce, str(claim.get("n"))):
            return {"status": "invalid", "problems": ["This link has already been used. Ask for a new one."]}
        await conn.execute(
            "update owner_logins set pin_hash = $2, invite_nonce = null, failed_attempts = 0, locked_until = null,"
            " updated_at = now() where seller_id = $1", claim["s"], hashed)
        await conn.execute("delete from owner_sessions where seller_id = $1 and helper_id is null", claim["s"])
        session = await open_session(conn, claim["s"], app.settings.session_days, a.user_agent)
        return {"status": "done", "session": session, "seller": await seller_card(conn, claim["s"], consent_version(app.settings))}


class LoginArgs(BaseModel):
    phone: str
    pin: str
    user_agent: str | None = None


@tool("owner_login", model=LoginArgs, scope="ops", kind="write", needs_seller=False, log=False,
      description="Owner app use: sign in with the business's phone number and the owner's PIN.")
async def owner_login(app: Any, identity: Identity, a: LoginArgs) -> dict[str, Any]:
    digits = phone_digits(a.phone)
    async with app.db.admin_tx() as conn:
        rows = await conn.fetch(
            "select s.id, l.pin_hash, l.locked_until, l.failed_attempts from sellers s"
            " left join owner_logins l on l.seller_id = s.id"
            " where regexp_replace(s.phone, '[^0-9]', '', 'g') = $1 for update of s", digits)
        row = rows[0] if len(rows) == 1 else None
        if row is None:
            helped = await conn.fetch(
                "select id, seller_id, pin_hash, locked_until, failed_attempts from helpers"
                " where phone = $1 and removed_at is null and pin_hash is not null for update", digits)
            if len(helped) == 1:
                return await _helper_login(app, conn, dict(helped[0]), a)
        if row and row["locked_until"] and row["locked_until"] > await conn.fetchval("select now()"):
            return {"status": "locked", "problems": ["Too many wrong tries. Wait fifteen minutes and try again."]}
        right = await asyncio.to_thread(pin_matches, a.pin, row["pin_hash"] if row else None, app.settings.share_secret)
        if not row or not row["pin_hash"] or not right:
            if row and row["pin_hash"]:
                locking = row["failed_attempts"] + 1 >= LOCK_AFTER
                await conn.execute(
                    "update owner_logins set failed_attempts = $2, locked_until = $3, updated_at = now() where seller_id = $1",
                    row["id"], 0 if locking else row["failed_attempts"] + 1,
                    (await conn.fetchval("select now()")) + LOCK_FOR if locking else None)
            return {"status": "invalid", "problems": [WRONG]}
        await conn.execute(
            "update owner_logins set failed_attempts = 0, locked_until = null, updated_at = now() where seller_id = $1",
            row["id"])
        session = await open_session(conn, row["id"], app.settings.session_days, a.user_agent)
        return {"status": "done", "session": session, "seller": await seller_card(conn, row["id"], consent_version(app.settings))}


async def _helper_login(app: Any, conn: Any, h: dict[str, Any], a: Any) -> dict[str, Any]:
    now = await conn.fetchval("select now()")
    if h["locked_until"] and h["locked_until"] > now:
        return {"status": "locked", "problems": ["Too many wrong tries. Wait fifteen minutes and try again."]}
    right = await asyncio.to_thread(pin_matches, a.pin, h["pin_hash"], app.settings.share_secret)
    if not right:
        locking = h["failed_attempts"] + 1 >= LOCK_AFTER
        await conn.execute("update helpers set failed_attempts = $2, locked_until = $3 where id = $1",
                           h["id"], 0 if locking else h["failed_attempts"] + 1, now + LOCK_FOR if locking else None)
        return {"status": "invalid", "problems": [WRONG]}
    await conn.execute("update helpers set failed_attempts = 0, locked_until = null where id = $1", h["id"])
    session = await open_session(conn, h["seller_id"], app.settings.session_days, a.user_agent, h["id"])
    return {"status": "done", "session": session, "seller": await seller_card(conn, h["seller_id"], consent_version(app.settings)),
            "helper": await helper_card(conn, h["id"])}


class SessionArg(BaseModel):
    session: str


@tool("owner_session", model=SessionArg, scope="ops", kind="read", needs_seller=False, log=False,
      description="Owner app use: which business a session cookie belongs to, if it is still good.")
async def owner_session(app: Any, identity: Identity, a: SessionArg) -> dict[str, Any]:
    hashed = hashlib.sha256(a.session.encode()).hexdigest()
    async with app.db.admin_tx() as conn:
        row = await conn.fetchrow(
            "update owner_sessions set last_seen_at = now(), expires_at = now() + $2 where token_hash = $1"
            " and expires_at > now() returning seller_id, helper_id", hashed, timedelta(days=app.settings.session_days))
        if row is None:
            return {"status": "not_found"}
        helper = await helper_card(conn, row["helper_id"])
        if row["helper_id"] is not None and helper is None:          # removed since: the session ends
            await conn.execute("delete from owner_sessions where token_hash = $1", hashed)
            return {"status": "not_found"}
        return {"status": "ok", "seller": await seller_card(conn, row["seller_id"], consent_version(app.settings)), "helper": helper}


@tool("owner_logout", model=SessionArg, scope="ops", kind="write", needs_seller=False, log=False,
      description="Owner app use: end one session.")
async def owner_logout(app: Any, identity: Identity, a: SessionArg) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        await conn.execute("delete from owner_sessions where token_hash = $1",
                           hashlib.sha256(a.session.encode()).hexdigest())
    return {"status": "done"}


class PushArgs(BaseModel):
    seller_id: str
    endpoint: str = Field(max_length=1000)
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


@tool("push_subscribe", model=PushArgs, scope="ops", kind="write", needs_seller=False, log=False,
      description="Owner app use: remember a browser that agreed to receive this business's notifications.")
async def push_subscribe(app: Any, identity: Identity, a: PushArgs) -> dict[str, Any]:
    host = (urlsplit(a.endpoint).hostname or "").lower()
    if not a.endpoint.startswith("https://") or not any(host == h or host.endswith("." + h) for h in PUSH_SERVICES):
        return {"status": "invalid", "problems": ["That is not the address of a known push service."]}
    async with app.db.admin_tx() as conn:
        await conn.execute(
            "insert into push_subscriptions (seller_id, endpoint, p256dh, auth) values ($1, $2, $3, $4)"
            " on conflict (endpoint) do update set seller_id = excluded.seller_id, p256dh = excluded.p256dh,"
            " auth = excluded.auth, failures = 0", a.seller_id, a.endpoint, a.p256dh, a.auth)
        # A handful of devices is plenty. The oldest give way.
        await conn.execute(
            "delete from push_subscriptions where seller_id = $1 and id not in (select id from push_subscriptions"
            " where seller_id = $1 order by created_at desc limit 8)", a.seller_id)
    return {"status": "done"}


@tool("push_targets", model=SellerArg, scope="ops", kind="read", needs_seller=False, log=False,
      description="Scheduler use: the browsers to notify for this business.")
async def push_targets(app: Any, identity: Identity, a: SellerArg) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        rows = await conn.fetch(
            "select endpoint, p256dh, auth from push_subscriptions where seller_id = $1 and failures < 5", a.seller_id)
    return {"status": "ok", "targets": [dict(r) for r in rows]}


class PushResultArgs(BaseModel):
    endpoint: str
    ok: bool
    gone: bool = Field(False, description="The push service says this subscription no longer exists.")


@tool("push_result", model=PushResultArgs, scope="ops", kind="write", needs_seller=False, log=False,
      description="Scheduler use: what happened when a notification was sent, so dead subscriptions are dropped.")
async def push_result(app: Any, identity: Identity, a: PushResultArgs) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        if a.gone:
            await conn.execute("delete from push_subscriptions where endpoint = $1", a.endpoint)
        elif a.ok:
            await conn.execute("update push_subscriptions set last_ok_at = now(), failures = 0 where endpoint = $1", a.endpoint)
        else:
            await conn.execute("update push_subscriptions set failures = failures + 1 where endpoint = $1", a.endpoint)
    return {"status": "done"}
