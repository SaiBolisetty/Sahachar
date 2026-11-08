"""The operator's own sign-in, for the console.

One account, named in the environment, with a long password and an authenticator code. The
checks run here in the core so the channel never holds the secrets' logic: a wrong user name takes
as long as a wrong password, five wrong tries lock the account for fifteen minutes, and a code is
accepted once. Sessions and the audit trail live in their own tables (migration 0011).
"""
from __future__ import annotations

import asyncio
import hashlib
import secrets
from datetime import timedelta
from typing import Any

from pydantic import BaseModel, Field

from ..passwords import password_matches
from ..registry import Identity, tool
from ..totp import verify

LOCK_AFTER = 5
LOCK_FOR = timedelta(minutes=15)
WRONG = "That user name, password or code is not right."


class AdminLoginArgs(BaseModel):
    user: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=6, max_length=8)
    user_agent: str | None = None
    ip: str | None = None


@tool("admin_login", model=AdminLoginArgs, scope="ops", kind="write", needs_seller=False, log=False,
      description="Console use: the operator signs in with user name, password and authenticator code.")
async def admin_login(app: Any, identity: Identity, a: AdminLoginArgs) -> dict[str, Any]:
    s = app.settings
    if not s.admin_ready:
        return {"status": "invalid", "problems": ["The console has no sign-in configured."]}
    async with app.db.admin_tx() as conn:
        now = await conn.fetchval("select now()")
        row = await conn.fetchrow(
            "insert into admin_logins (user_name) values ($1) on conflict (user_name) do update set user_name = excluded.user_name"
            " returning failed_attempts, locked_until, last_counter", s.admin_user)
        if row["locked_until"] and row["locked_until"] > now:
            return {"status": "locked", "problems": ["Too many wrong tries. Wait fifteen minutes and try again."]}
        # all three checks run every time, whatever failed, so the answer takes the same time
        right_user = secrets.compare_digest(a.user.strip().encode(), s.admin_user.encode())
        right_password = await asyncio.to_thread(password_matches, a.password, s.admin_password_hash)
        counter = verify(s.admin_totp_secret, a.code)
        fresh = counter is not None and (row["last_counter"] is None or counter > row["last_counter"])
        if not (right_user and right_password and fresh):
            tries = row["failed_attempts"] + 1
            locking = tries >= LOCK_AFTER
            await conn.execute(
                "update admin_logins set failed_attempts = $2, locked_until = $3, updated_at = now() where user_name = $1",
                s.admin_user, 0 if locking else tries, now + LOCK_FOR if locking else None)
            return {"status": "locked" if locking else "invalid",
                    "problems": ["Too many wrong tries. Wait fifteen minutes and try again." if locking else WRONG]}
        await conn.execute(
            "update admin_logins set failed_attempts = 0, locked_until = null, last_counter = $2, updated_at = now()"
            " where user_name = $1", s.admin_user, counter)
        token = secrets.token_urlsafe(32)
        await conn.execute(
            "insert into admin_sessions (user_name, token_hash, expires_at, user_agent, ip) values ($1, $2, now() + $3, $4, $5)",
            s.admin_user, hashlib.sha256(token.encode()).hexdigest(), timedelta(days=s.admin_session_days),
            (a.user_agent or "")[:200], (a.ip or "")[:64])
        await conn.execute(
            "insert into admin_audit (user_name, method, path, status, ip, detail) values ($1, 'POST', '/api/admin/login', 200, $2, $3)",
            s.admin_user, a.ip, {"event": "signed in"})
    return {"status": "done", "session": token, "user": s.admin_user}


class SessionArg(BaseModel):
    session: str


@tool("admin_session", model=SessionArg, scope="ops", kind="read", needs_seller=False, log=False,
      description="Console use: whose admin session a cookie is, if it is still good.")
async def admin_session(app: Any, identity: Identity, a: SessionArg) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        row = await conn.fetchrow(
            "update admin_sessions set last_seen_at = now() where token_hash = $1 and expires_at > now() returning user_name",
            hashlib.sha256(a.session.encode()).hexdigest())
    if row is None or row["user_name"] != app.settings.admin_user:
        return {"status": "not_found"}
    return {"status": "ok", "user": row["user_name"]}


@tool("admin_logout", model=SessionArg, scope="ops", kind="write", needs_seller=False, log=False,
      description="Console use: end one admin session.")
async def admin_logout(app: Any, identity: Identity, a: SessionArg) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        row = await conn.fetchrow("delete from admin_sessions where token_hash = $1 returning user_name",
                                  hashlib.sha256(a.session.encode()).hexdigest())
        if row:
            await conn.execute(
                "insert into admin_audit (user_name, method, path, status, detail) values ($1, 'POST', '/api/admin/logout', 200, $2)",
                row["user_name"], {"event": "signed out"})
    return {"status": "done"}


class AuditArgs(BaseModel):
    user: str = Field(max_length=60)
    method: str = Field(max_length=10)
    path: str = Field(max_length=300)
    status: int
    ip: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


@tool("admin_audit", model=AuditArgs, scope="ops", kind="write", needs_seller=False, log=False,
      description="Console use: one line in the operator's audit trail.")
async def admin_audit(app: Any, identity: Identity, a: AuditArgs) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        await conn.execute(
            "insert into admin_audit (user_name, method, path, status, ip, detail) values ($1, $2, $3, $4, $5, $6)",
            a.user, a.method, a.path, a.status, a.ip, a.detail)
    return {"status": "done"}


class RecentArgs(BaseModel):
    limit: int = Field(50, ge=1, le=500)


@tool("admin_audit_recent", model=RecentArgs, scope="ops", kind="read", needs_seller=False, log=False,
      description="Console use: the latest lines of the operator's audit trail.")
async def admin_audit_recent(app: Any, identity: Identity, a: RecentArgs) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        rows = await conn.fetch(
            "select occurred_at, user_name, method, path, status, ip, detail from admin_audit"
            " order by occurred_at desc, id desc limit $1", a.limit)
    return {"status": "ok", "lines": [{"at": r["occurred_at"].isoformat(), "user": r["user_name"], "method": r["method"],
                                       "path": r["path"], "status": r["status"], "ip": r["ip"], "detail": r["detail"]}
                                      for r in rows]}
