"""Family and helpers: a second phone with fewer powers than the owner.

The owner invites someone by name and number and chooses what they may change: orders (see them, mark
them made or ready, tell customers, deliver), money (record what came in or went out) and the shop (prices,
the page, the calendar, the shop's facts). Anyone may read. The helper sets their own PIN from a one-time
link, like the owner; what they do is recorded under their name.
"""
from __future__ import annotations

import secrets
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..registry import Identity, SellerCtx, ToolProblem, tool
from ..sharing import sign
from ..util import jsonable
from .owner_tools import INVITE_LIFE, phone_digits

Power = Literal["orders", "money", "shop"]
POWERS = ("orders", "money", "shop")


class HelperInviteArgs(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    phone: str = Field(min_length=10, max_length=20)
    powers: list[Power] = Field(default_factory=lambda: ["orders"])


@tool("helper_invite", model=HelperInviteArgs, scope="ops", kind="write",
      description="Owner app use: invite a family member or a worker with a one-time link and chosen powers.")
async def helper_invite(sc: SellerCtx, a: HelperInviteArgs) -> dict[str, Any]:
    digits = phone_digits(a.phone)
    if len(digits) != 12:
        raise ToolProblem("invalid", "Give a 10-digit mobile number.")
    if digits == phone_digits(sc.seller["phone"]):
        raise ToolProblem("invalid", "That is the owner's own number.")
    nonce = secrets.token_urlsafe(12)
    powers = [p for p in POWERS if p in a.powers] or ["orders"]
    row = await sc.conn.fetchrow(
        "insert into helpers (seller_id, name, phone, powers, invite_nonce) values ($1, $2, $3, $4, $5)"
        " on conflict (seller_id, phone) where removed_at is null do update set name = excluded.name,"
        " powers = excluded.powers, invite_nonce = excluded.invite_nonce returning id",
        sc.seller_id, " ".join(a.name.split()), digits, powers, nonce)
    token = sign({"k": "hjoin", "s": str(sc.seller_id), "h": str(row["id"]), "n": nonce}, sc.app.settings.share_secret,
                 life=INVITE_LIFE)
    settings = sc.app.settings
    base = settings.owner_url or f"http://{settings.owner_host}:{settings.owner_port}"
    return {"status": "done", "helper": str(row["id"]), "link": f"{base}/join/{token}", "valid_days": 7, "powers": powers}


class Nothing(BaseModel):
    pass


@tool("helpers_list", model=Nothing, scope="ops", kind="read", description="Owner app use: who helps, with what powers.")
async def helpers_list(sc: SellerCtx, a: Nothing) -> dict[str, Any]:
    rows = await sc.conn.fetch(
        "select id, name, phone, powers, joined_at, invite_nonce is not null as invited, created_at from helpers"
        " where removed_at is null order by created_at")
    return {"status": "ok", "helpers": jsonable([
        {"id": str(r["id"]), "name": r["name"], "phone": r["phone"][-10:], "powers": list(r["powers"]),
         "state": "joined" if r["joined_at"] else "invited"} for r in rows])}


class HelperChangeArgs(BaseModel):
    helper: str = Field(min_length=4, max_length=64)
    powers: list[Power] | None = None
    remove: bool = False


@tool("helper_change", model=HelperChangeArgs, scope="ops", kind="write",
      description="Owner app use: change what a helper may do, or remove them. A removed helper is signed out at once.")
async def helper_change(sc: SellerCtx, a: HelperChangeArgs) -> dict[str, Any]:
    if a.remove:
        row = await sc.conn.fetchrow(
            "update helpers set removed_at = now(), pin_hash = null, invite_nonce = null where id::text = $1"
            " and removed_at is null returning id, name", a.helper)
        if row is None:
            raise ToolProblem("not_found", "No such helper.")
        async with sc.app.db.admin_tx() as conn:          # sessions are kept outside the seller's own rows
            await conn.execute("delete from owner_sessions where helper_id = $1", row["id"])
        return {"status": "done", "removed": row["name"], "helper_id": str(row["id"])}
    powers = [p for p in POWERS if p in (a.powers or [])] or ["orders"]
    row = await sc.conn.fetchrow(
        "update helpers set powers = $2 where id::text = $1 and removed_at is null returning name", a.helper, powers)
    if row is None:
        raise ToolProblem("not_found", "No such helper.")
    return {"status": "done", "name": row["name"], "powers": powers}


class ProposalArg(BaseModel):
    proposal_id: str = Field(min_length=4, max_length=64)


@tool("proposal_tool", model=ProposalArg, scope="ops", kind="read",
      description="Channel use: which tool a waiting question would run, so a helper's yes can be checked against their powers.")
async def proposal_tool(sc: SellerCtx, a: ProposalArg) -> dict[str, Any]:
    name = await sc.conn.fetchval("select tool_name from proposals where id::text like $1 || '%' order by created_at desc limit 1",
                                  a.proposal_id)
    return {"status": "ok", "tool": name}
