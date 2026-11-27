"""Asking to join, from the front page, and the operator's answer, from the console.

POST /api/interest is open to anyone (the owner's app lists it among its public paths): a small form,
checked here and again in the core, with a per-address limit kept in memory before anything reaches
the database. The address itself is never stored, only a keyed hash of it.

/interested, /api/leads and /api/leads/decide are the console's: read the requests, approve one (the
core creates the business and its invite and returns the message to send), decline one.
"""
from __future__ import annotations

import hashlib
import hmac
import time
from collections import deque
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .owner import console_only

STATIC = Path(__file__).resolve().parent / "static"
WINDOW, PER_WINDOW = 600.0, 4          # four forms per address in ten minutes, before the core's own hourly limit


class InterestIn(BaseModel):
    name: str = Field("", max_length=200)
    business_name: str = Field("", max_length=200)
    trade: str = Field("other", max_length=40)
    phone: str = Field("", max_length=40)
    city: str | None = Field(None, max_length=200)
    language: str = Field("te", max_length=5)
    note: str | None = Field(None, max_length=2000)
    page_lang: str | None = Field(None, max_length=5)
    consent: bool = False
    website: str | None = Field(None, max_length=200)      # left empty by people; filled by form-filling robots


class DecideIn(BaseModel):
    id: str = Field(max_length=64)
    decision: Literal["approve", "decline", "invite_again"]
    interview: bool = True


def client_address(request: Request) -> str:
    # Behind Caddy, the visitor is the first address it forwards; nothing else can reach the app's port.
    forwarded = request.headers.get("x-forwarded-for", "")
    return (forwarded.split(",")[0].strip() if forwarded else "") or (request.client.host if request.client else "")


def install(app: FastAPI, brain_call: Any, secret: str, mode: str) -> None:
    recent: dict[str, deque[float]] = {}

    def too_many(key: str) -> bool:
        now = time.monotonic()
        seen = recent.setdefault(key, deque())
        while seen and now - seen[0] > WINDOW:
            seen.popleft()
        if len(seen) >= PER_WINDOW:
            return True
        seen.append(now)
        if len(recent) > 5000:          # forget the quiet ones so memory stays small
            for k in [k for k, v in recent.items() if not v or now - v[-1] > WINDOW]:
                recent.pop(k, None)
        return False

    @app.post("/api/interest")
    async def interest(body: InterestIn, request: Request) -> dict[str, Any]:
        if body.website:                     # a robot: say thank you and keep nothing
            return {"status": "done"}
        key = hmac.new(secret.encode(), client_address(request).encode(), hashlib.sha256).hexdigest()[:32]
        if too_many(key):
            return {"status": "busy"}
        args = body.model_dump(exclude={"website"})
        args["ip_hash"] = key
        result = await brain_call("interest_add", args)
        return {k: v for k, v in result.items() if k in ("status", "fields", "again")}

    if mode != "console":
        return

    @app.get("/interested", include_in_schema=False)
    async def interested_page() -> FileResponse:
        console_only()
        return FileResponse(STATIC / "interested.html")

    @app.get("/api/leads")
    async def leads(status: str = "all") -> dict[str, Any]:
        console_only()
        return await brain_call("interest_list", {"status": status if status in ("new", "approved", "declined") else "all"})

    @app.post("/api/leads/decide")
    async def decide(body: DecideIn) -> dict[str, Any]:
        console_only()
        result = await brain_call("interest_decide", body.model_dump())
        if result.get("status") != "done":
            raise HTTPException(400, "; ".join(result.get("problems", ["That could not be done."])))
        return result
