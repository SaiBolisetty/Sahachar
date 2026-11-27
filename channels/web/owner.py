"""The owner's app: the same chat page as the console, behind sign-in and tied to one business.

The console is a tool for whoever runs the service: it can open any business and has no
login, so it never leaves the machine. This is what an owner opens on their phone. Three
things keep one owner out of another's business:

  1. Every request is matched to a session cookie before anything else runs.
  2. The business a request acts on is always the session's own. What the page sends is ignored.
  3. The connection to the core is wrapped: inside an owner's request, a call for any other
     business, or one that is not about a business at all, is refused before it is made.
"""
from __future__ import annotations

import contextvars
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from mcp_server.config import Settings

from .landing import landing_page, robots_txt, sitemap_xml

COOKIE = "bb_session"
# What a page of the owner's app may load: its own files and nothing from anywhere else. Photos
# and recordings made on the phone are blob: addresses. Styles are inline in places. The one
# frame is the search suggestion shown beside a web answer, which is markup, not a site.
POLICY = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
          "font-src 'self' https://fonts.gstatic.com; img-src 'self' blob: data: https:; "
          "media-src 'self' blob:; connect-src 'self'; worker-src 'self'; frame-src 'self' about: data:; "
          "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
STATIC = Path(__file__).parent / "static"
# None: not an owner's request at all (the console, the background worker).
# "":   an owner-app request with nobody signed in.
# id:   the business of the owner who is signed in.
SIGNED_IN: contextvars.ContextVar[str | None] = contextvars.ContextVar("signed_in", default=None)
# A helper signed in on their own phone: {id, name, powers}. None for the owner and the console.
HELPER: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("helper", default=None)
# What each power lets a helper change. Reading is open to every helper.
POWER_TOOLS = {
    "orders": {"record_order", "update_order", "mark_made", "share_message", "make_bill", "schedule_commitment",
               "update_commitment", "record_stock_move", "remember_entity", "undo_last", "notice_facts"},
    "money": {"record_money", "correct_money", "export_books"},
    "shop": {"set_item", "set_recipe", "share_list", "stop_sharing", "set_calendar", "remember_fact", "remember_vocabulary",
             "forget", "link", "menu_card"},
}
OWNER_ONLY = {"helper_invite", "helper_change", "helpers_list", "owner_consent", "onboarding_skip"}


def helper_may(helper: dict[str, Any], tool: str) -> bool:
    """Whether a helper may run this tool: reading always; a change only within their powers."""
    if tool in OWNER_ONLY:
        return False
    allowed = set().union(*(POWER_TOOLS.get(p, set()) for p in helper.get("powers") or []))
    if tool in allowed:
        return True
    from mcp_server.registry import REGISTRY
    spec = REGISTRY.get(tool)
    if spec is None:
        return False
    return spec.kind != "write" or tool in ("turn_begin", "turn_end", "owner_logout", "push_subscribe", "warm_up")
# Calls that are not about one business, and that an owner's request may still make.
OPEN_TOOLS = {"warm_up", "owner_join", "owner_login", "owner_session", "owner_logout", "interest_add"}
PUBLIC_PATHS = ("/login", "/join/", "/api/login", "/api/join", "/api/config", "/static/", "/manifest.webmanifest",
                "/sw.js", "/bill/", "/pay/", "/v/", "/o/", "/f/", "/health", "/favicon.ico", "/webhook", "/telegram/",
                "/robots.txt", "/sitemap.xml", "/api/interest", "/demo")
# What an owner who has not yet agreed to what is kept may still do: read the wording and agree, or leave.
BEFORE_CONSENT = ("/api/consent", "/api/logout", "/api/warm", "/api/push/subscribe")


def sid(claimed: str | None = None) -> str:
    """The business this request acts on. In the owner's app that is the signed-in owner's own,
    whatever the page sent."""
    who = SIGNED_IN.get()
    if who is None:
        if not claimed:
            raise HTTPException(422, "Say which business.")
        return claimed
    if not who:
        raise HTTPException(401, "Sign in first.")
    return who


def console_only() -> None:
    if SIGNED_IN.get() is not None:
        raise HTTPException(403, "That is not available here.")


class Guarded:
    """The core, as an owner's request may use it. A second lock behind the routes' own."""

    def __init__(self, brain: Any) -> None:
        self._brain = brain

    def __getattr__(self, name: str) -> Any:
        return getattr(self._brain, name)

    async def call(self, tool: str, args: dict[str, Any] | None = None, **meta: Any) -> dict[str, Any]:
        who = SIGNED_IN.get()
        if who is not None:
            claimed = meta.get("seller_id") or (args or {}).get("seller_id")
            if claimed is None and tool not in OPEN_TOOLS:
                raise HTTPException(403, "That is not available here.")
            if claimed is not None and (not who or str(claimed) != who):
                raise HTTPException(403, "That is not your business.")
        helper = HELPER.get()
        if helper is not None:
            name = helper.get("name") or "A helper"
            if tool == "turn_begin":
                # What a helper says or taps is recorded under their name; the assistant knows who is speaking.
                args = {**(args or {}), "text": f"[{name}, helper] " + str((args or {}).get("text") or "")}
            elif tool == "confirm":
                asked = await self._brain.call("proposal_tool", {"proposal_id": (args or {}).get("proposal_id", "")}, **meta)
                if asked.get("tool") and not helper_may(helper, asked["tool"]):
                    return {"status": "not_allowed", "problems": [f"{name} cannot answer this one. The owner can."]}
            elif not helper_may(helper, tool):
                return {"status": "not_allowed", "problems": [f"{name} cannot do this. Ask the owner."]}
        return await self._brain.call(tool, args, **meta)


class LoginIn(BaseModel):
    phone: str = Field(min_length=6, max_length=20)
    pin: str = Field(min_length=4, max_length=12)


class JoinIn(BaseModel):
    invite: str = Field(min_length=20, max_length=600)
    pin: str = Field(min_length=4, max_length=12)


class PushIn(BaseModel):
    endpoint: str = Field(max_length=1000)
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class ConsentIn(BaseModel):
    language: str = Field("te", max_length=5)


def install(app: FastAPI, svc: Any, settings: Settings, push: Any) -> None:
    """Turn a console app into the owner's app: sign-in, sessions, notifications, install files."""
    sessions: dict[str, tuple[float, dict[str, Any]]] = {}      # cookie -> (good until, the business)
    tries: dict[str, deque[float]] = {}
    secure = (settings.owner_url or "").startswith("https://")

    async def who_is(token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        known = sessions.get(token)
        if known and known[0] > time.monotonic():
            return known[1]
        found = await svc.brain.call("owner_session", {"session": token})
        if found.get("status") != "ok":
            sessions.pop(token, None)
            return None
        found["seller"]["helper"] = found.get("helper")
        if found.get("helper") is None:      # a helper's session is checked every time: removing them ends it at once
            sessions[token] = (time.monotonic() + 60, found["seller"])
        svc.languages[found["seller"]["id"]] = found["seller"]["primary_language"]
        return found["seller"]

    app.state.who_is = who_is       # the live voice socket asks the same question; no middleware runs for it

    def same_site(request: Request) -> bool:
        """A request that changes something must come from this app's own pages."""
        origin = request.headers.get("origin")
        # A page sent with "Referrer-Policy: no-referrer" (the customer's shop page) makes the browser say
        # "Origin: null" on its own form posts. Then the browser's Sec-Fetch-Site decides, as with no origin.
        if origin and origin != "null":
            return urlsplit(origin).netloc == request.headers.get("host")
        return request.headers.get("sec-fetch-site", "same-origin") in ("same-origin", "none")

    def too_many(request: Request) -> bool:
        now, key = time.monotonic(), request.client.host if request.client else "?"
        recent = tries.setdefault(key, deque())
        while recent and now - recent[0] > 60:
            recent.popleft()
        recent.append(now)
        return len(recent) > 10

    def signed_in(response: JSONResponse, session: str) -> JSONResponse:
        response.set_cookie(COOKIE, session, max_age=settings.session_days * 86400, httponly=True, secure=secure,
                            samesite="lax", path="/")
        return response

    @app.middleware("http")
    async def session_first(request: Request, call_next: Any) -> Any:
        mark = SIGNED_IN.set("")
        try:
            seller = await who_is(request.cookies.get(COOKIE))
            SIGNED_IN.set(seller["id"] if seller else "")
            HELPER.set((seller or {}).get("helper"))
            request.state.seller = seller
            path = request.url.path
            if request.method not in ("GET", "HEAD", "OPTIONS") and not same_site(request):
                return JSONResponse({"detail": "That request did not come from this app."}, 403)
            if seller is None and path != "/" and not path.startswith(PUBLIC_PATHS):
                return JSONResponse({"detail": "Sign in first."}, 401)
            if seller is None and path == "/" and getattr(app.state, "demo", False):
                return RedirectResponse("/demo", status_code=303)     # DEMO_MODE: straight into the made-up business
            if seller is None and path == "/":
                # The front page, for whoever is not signed in: told its real address and the language asked for.
                return landing_page(settings.public_url or settings.owner_url or str(request.base_url),
                                    request.query_params.get("lang"))
            if (seller is not None and not seller.get("consented") and path.startswith("/api/")
                    and request.method not in ("GET", "HEAD", "OPTIONS") and not path.startswith(BEFORE_CONSENT)):
                # Nothing of theirs is taken in until they have said yes to it.
                return JSONResponse({"detail": "Please read what is kept and agree first."}, 428)
            response = await call_next(request)
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("Referrer-Policy", "same-origin")
            response.headers.setdefault("X-Frame-Options", "DENY")
            if response.headers.get("content-type", "").startswith("text/html"):
                response.headers.setdefault("Content-Security-Policy", POLICY)
            return response
        finally:
            SIGNED_IN.reset(mark)

    @app.get("/login", include_in_schema=False)
    @app.get("/join/{invite}", include_in_schema=False)
    async def login_page(invite: str | None = None) -> FileResponse:
        return FileResponse(STATIC / "login.html")

    @app.post("/api/login")
    async def login(body: LoginIn, request: Request) -> JSONResponse:
        if too_many(request):
            raise HTTPException(429, "Too many tries. Wait a minute.")
        found = await svc.brain.call("owner_login", {"phone": body.phone, "pin": body.pin,
                                                     "user_agent": request.headers.get("user-agent")})
        if found.get("status") != "done":
            raise HTTPException(423 if found.get("status") == "locked" else 401, "; ".join(found.get("problems") or ["No."]))
        return signed_in(JSONResponse({"status": "ok", "business": found["seller"]["business_name"]}), found["session"])

    @app.post("/api/join")
    async def join(body: JoinIn, request: Request) -> JSONResponse:
        if too_many(request):
            raise HTTPException(429, "Too many tries. Wait a minute.")
        found = await svc.brain.call("owner_join", {"invite": body.invite, "pin": body.pin,
                                                    "user_agent": request.headers.get("user-agent")})
        if found.get("status") != "done":
            raise HTTPException(400, "; ".join(found.get("problems") or ["That did not work."]))
        return signed_in(JSONResponse({"status": "ok", "business": found["seller"]["business_name"]}), found["session"])

    @app.post("/api/logout")
    async def logout(request: Request) -> JSONResponse:
        token = request.cookies.get(COOKIE)
        if token:
            sessions.pop(token, None)
            await svc.brain.call("owner_logout", {"session": token})
        response = JSONResponse({"status": "ok"})
        response.delete_cookie(COOKIE, path="/")
        return response

    @app.get("/api/me")
    async def me(request: Request) -> dict[str, Any]:
        return {"status": "ok", "seller": request.state.seller, "push": push.public_key if push else None,
                "consented": bool(request.state.seller.get("consented")), "helper": request.state.seller.get("helper")}

    @app.post("/api/consent")
    async def consent(body: ConsentIn, request: Request) -> dict[str, Any]:
        """The owner's own yes. It is recorded with the wording agreed to and the language it was read in."""
        saved = await svc.brain.call("owner_consent", {"language": body.language}, seller_id=sid())
        if saved.get("status") != "done":
            raise HTTPException(400, "That did not work. Try again.")
        sessions.pop(request.cookies.get(COOKIE) or "", None)     # the next request sees that they agreed
        return {"status": "ok", "version": saved["version"]}

    @app.post("/api/push/subscribe")
    async def subscribe(body: PushIn) -> dict[str, Any]:
        saved = await svc.brain.call("push_subscribe", {"seller_id": sid(), **body.model_dump()})
        if saved.get("status") != "done":
            raise HTTPException(400, "; ".join(saved.get("problems") or ["That did not work."]))
        return {"status": "ok"}

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest() -> FileResponse:
        return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/sw.js", include_in_schema=False)
    async def service_worker() -> FileResponse:
        # Served from the top so that it may look after the whole app, not only /static.
        return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    def own_address(request: Request) -> str:
        return settings.public_url or settings.owner_url or str(request.base_url)

    @app.get("/robots.txt", include_in_schema=False)
    async def robots(request: Request) -> Any:
        return robots_txt(own_address(request))

    @app.get("/sitemap.xml", include_in_schema=False)
    async def sitemap(request: Request) -> Any:
        return sitemap_xml(own_address(request))

    @app.get("/health", include_in_schema=False)
    async def health() -> dict[str, str]:
        return {"status": "ok"}
