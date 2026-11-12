"""The operator console's own sign-in.

On a laptop the console listens on localhost and needs no door. The moment it is served anywhere
else (ops.<domain> through Caddy), this puts one in front of every route: user name, a long
password, an authenticator code; a hardened session cookie; a rate limit on tries; an optional list
of addresses that may reach it at all; and an audit line for every action taken while signed in.
The public pages a customer opens from a forwarded link (/v, /f, /bill, /pay) stay public.
"""
from __future__ import annotations

import logging
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from mcp_server.config import Settings

logger = logging.getLogger("admin")
COOKIE = "sa_admin"
STATIC = Path(__file__).parent / "static"
# Reachable without an admin session: the sign-in itself, the app's files, and the pages customers open from links.
PUBLIC_PATHS = ("/admin/login", "/api/admin/login", "/static/", "/v/", "/o/", "/f/", "/bill/", "/pay/", "/health", "/favicon.ico")
LOOPBACK = ("127.0.0.1", "localhost", "::1")


class AdminLoginIn(BaseModel):
    user: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=6, max_length=8)


def install(app: FastAPI, svc: Any, settings: Settings) -> None:
    @app.get("/health", include_in_schema=False)
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    if not settings.admin_ready:
        if settings.web_host not in LOOPBACK:
            logger.warning("the console listens on %s with no admin sign-in configured (ADMIN_PASSWORD_HASH, "
                           "ADMIN_TOTP_SECRET); keep it unreachable from outside this machine", settings.web_host)
        return

    sessions: dict[str, tuple[float, str]] = {}       # cookie -> (good until, user)
    tries: dict[str, deque[float]] = {}
    secure = (settings.console_url or "").startswith("https://")
    allow = set(settings.admin_allow_ips)

    def client_ip(request: Request) -> str:
        if settings.console_behind_proxy:
            forwarded = request.headers.get("x-forwarded-for")
            if forwarded:
                return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "?"

    async def who_is(token: str | None) -> str | None:
        if not token:
            return None
        known = sessions.get(token)
        if known and known[0] > time.monotonic():
            return known[1]
        found = await svc.brain.call("admin_session", {"session": token})
        if found.get("status") != "ok":
            sessions.pop(token, None)
            return None
        sessions[token] = (time.monotonic() + 60, found["user"])
        return found["user"]

    def same_site(request: Request) -> bool:
        origin = request.headers.get("origin")
        if origin and origin != "null":          # "null": a no-referrer page of this app's own; Sec-Fetch-Site decides
            return urlsplit(origin).netloc == request.headers.get("host")
        return request.headers.get("sec-fetch-site", "same-origin") in ("same-origin", "none")

    def too_many(key: str) -> bool:
        now = time.monotonic()
        recent = tries.setdefault(key, deque())
        while recent and now - recent[0] > 300:
            recent.popleft()
        recent.append(now)
        return len(recent) > 5

    def wants_page(request: Request) -> bool:
        return request.method in ("GET", "HEAD") and not request.url.path.startswith("/api/") \
            and "text/html" in request.headers.get("accept", "")

    @app.middleware("http")
    async def admin_gate(request: Request, call_next: Any) -> Any:
        ip = client_ip(request)
        if allow and ip not in allow:
            return JSONResponse({"detail": "Not from here."}, 403)
        path = request.url.path
        user = await who_is(request.cookies.get(COOKIE))
        request.state.admin = user
        if not path.startswith(PUBLIC_PATHS):
            if user is None:
                if wants_page(request):
                    return RedirectResponse("/admin/login", 303)
                return JSONResponse({"detail": "Sign in first."}, 401)
            if request.method not in ("GET", "HEAD", "OPTIONS") and not same_site(request):
                return JSONResponse({"detail": "That request did not come from this console."}, 403)
        response = await call_next(request)
        if user and request.method not in ("GET", "HEAD", "OPTIONS") and not path.startswith("/api/admin/"):
            try:
                await svc.brain.call("admin_audit", {"user": user, "method": request.method, "path": path[:300],
                                                     "status": response.status_code, "ip": ip,
                                                     "detail": {"query": str(request.url.query)[:200]}})
            except Exception:  # noqa: BLE001
                logger.exception("could not write the audit line")
        return response

    @app.get("/admin/login", include_in_schema=False)
    async def login_page(request: Request) -> Any:
        if await who_is(request.cookies.get(COOKIE)):
            return RedirectResponse("/", 303)
        return FileResponse(STATIC / "admin.html")

    @app.post("/api/admin/login")
    async def login(body: AdminLoginIn, request: Request) -> JSONResponse:
        if too_many(client_ip(request)):
            raise HTTPException(429, "Too many tries. Wait five minutes.")
        found = await svc.brain.call("admin_login", {"user": body.user, "password": body.password, "code": body.code,
                                                     "user_agent": request.headers.get("user-agent"),
                                                     "ip": client_ip(request)})
        if found.get("status") != "done":
            raise HTTPException(423 if found.get("status") == "locked" else 401, "; ".join(found.get("problems") or ["No."]))
        response = JSONResponse({"status": "ok", "user": found["user"]})
        response.set_cookie(COOKIE, found["session"], max_age=settings.admin_session_days * 86400, httponly=True,
                            secure=secure, samesite="strict", path="/")
        return response

    @app.post("/api/admin/logout")
    async def logout(request: Request) -> JSONResponse:
        token = request.cookies.get(COOKIE)
        if token:
            sessions.pop(token, None)
            await svc.brain.call("admin_logout", {"session": token})
        response = JSONResponse({"status": "ok"})
        response.delete_cookie(COOKIE, path="/")
        return response

    @app.get("/api/admin/me")
    async def me(request: Request) -> dict[str, Any]:
        return {"status": "ok", "user": request.state.admin}

    @app.get("/api/admin/audit")
    async def audit(limit: int = 50) -> dict[str, Any]:
        return await svc.brain.call("admin_audit_recent", {"limit": max(1, min(limit, 500))})
