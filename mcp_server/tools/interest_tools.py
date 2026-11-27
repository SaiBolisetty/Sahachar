"""People who ask to join from the front page.

interest_add takes the form. It needs no business and no sign-in, so it is careful: every field is
bounded, the same number asking twice in a day updates the first request instead of adding another,
and one address (kept only as a keyed hash) can send a handful an hour. interest_list and
interest_decide are the operator's: approving creates the business, makes the owner's invite, and
hands back the message to send them, in their language, with a WhatsApp link that opens it ready.
"""
from __future__ import annotations

import re
from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, Field, field_validator

from ..registry import Identity, ToolProblem, tool
from ..util import jsonable

TRADES = ("pickles", "sweets", "tailor", "tiffin", "hostel", "kirana", "bakery", "other")
LANGS = ("te", "hi", "en")
PER_ADDRESS_PER_HOUR = 5
PER_DAY = 300

INVITE_TEXT = {
    "te": ("నమస్కారం {name} గారూ! సహచరలో {business} కోసం మీ ఖాతా సిద్ధంగా ఉంది. "
           "ఈ లింక్ తెరిచి 6 అంకెల PIN పెట్టుకోండి:\n{link}\n"
           "ఈ లింక్ ఒక్కసారే, 7 రోజుల వరకు పనిచేస్తుంది. — సహచర"),
    "hi": ("नमस्ते {name} जी! सहचर पर {business} के लिए आपका खाता तैयार है। "
           "यह लिंक खोलिए और 6 अंकों का PIN चुनिए:\n{link}\n"
           "यह लिंक एक ही बार, 7 दिन तक चलेगा। — सहचर"),
    "en": ("Hello {name}! Your Sahachar account for {business} is ready. "
           "Open this link and choose a 6-digit PIN:\n{link}\n"
           "The link works once, for 7 days. — Sahachar"),
}


def ten_digits(phone: str) -> str | None:
    """An Indian mobile number as its ten digits, or None. +91, 0 and spaces are allowed around it."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits if len(digits) == 10 and digits[0] in "6789" else None


def clean(text: str | None, limit: int) -> str:
    """One line of plain text: control characters out, spaces folded, cut to the limit."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()[:limit]


class InterestArgs(BaseModel):
    name: str = Field(max_length=200)
    business_name: str = Field(max_length=200)
    trade: str = Field("other", max_length=40)
    phone: str = Field(max_length=40)
    city: str | None = Field(None, max_length=200)
    language: str = Field("te", max_length=5)
    note: str | None = Field(None, max_length=2000)
    page_lang: str | None = Field(None, max_length=5)
    consent: bool = False
    ip_hash: str | None = Field(None, max_length=128)

    @field_validator("trade")
    @classmethod
    def known_trade(cls, v: str) -> str:
        return v if v in TRADES else "other"

    @field_validator("language", "page_lang")
    @classmethod
    def known_lang(cls, v: str | None) -> str | None:
        return v if v in LANGS else ("te" if v is not None else None)


@tool("interest_add", model=InterestArgs, scope="ops", kind="write", needs_seller=False, log=False,
      description="Front page use: someone asks to join. Kept for the operator to read and approve.")
async def interest_add(app: Any, identity: Identity, a: InterestArgs) -> dict[str, Any]:
    name, business = clean(a.name, 80), clean(a.business_name, 100)
    phone = ten_digits(a.phone)
    problems = []
    if len(name) < 2:
        problems.append("name")
    if len(business) < 2:
        problems.append("business_name")
    if not phone:
        problems.append("phone")
    if not a.consent:
        problems.append("consent")
    if problems:
        return {"status": "invalid", "fields": problems}
    city, note = clean(a.city, 80) or None, clean(a.note, 500) or None
    async with app.db.admin_tx() as conn:
        if a.ip_hash and await conn.fetchval(
                "select count(*) from interest_requests where ip_hash = $1 and created_at > now() - interval '1 hour'",
                a.ip_hash) >= PER_ADDRESS_PER_HOUR:
            return {"status": "busy"}
        if await conn.fetchval("select count(*) from interest_requests where created_at > now() - interval '1 day'") >= PER_DAY:
            return {"status": "busy"}
        earlier = await conn.fetchval(
            "select id from interest_requests where phone = $1 and status = 'new' and created_at > now() - interval '1 day'"
            " order by created_at desc limit 1", phone)
        if earlier:
            await conn.execute(
                "update interest_requests set name = $2, business_name = $3, trade = $4, city = $5, language = $6,"
                " note = coalesce($7, note), page_lang = $8 where id = $1",
                earlier, name, business, a.trade, city, a.language, note, a.page_lang)
            return {"status": "done", "again": True}
        await conn.execute(
            "insert into interest_requests (name, business_name, trade, phone, city, language, note, page_lang, consent, ip_hash)"
            " values ($1, $2, $3, $4, $5, $6, $7, $8, true, $9)",
            name, business, a.trade, phone, city, a.language, note, a.page_lang, a.ip_hash)
    return {"status": "done", "again": False}


class InterestListArgs(BaseModel):
    status: Literal["new", "approved", "declined", "all"] = "all"
    limit: int = Field(200, ge=1, le=1000)


@tool("interest_list", model=InterestListArgs, scope="ops", kind="read", needs_seller=False, log=False,
      description="Console use: the people who asked to join, newest first.")
async def interest_list(app: Any, identity: Identity, a: InterestListArgs) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        rows = await conn.fetch(
            "select r.id, r.created_at, r.name, r.business_name, r.trade, r.phone, r.city, r.language, r.note, r.page_lang,"
            " r.status, r.seller_id, r.decided_at, r.invited_at, s.business_name as business_now,"
            " exists (select 1 from sellers x where x.phone = '+91' || r.phone) as phone_taken"
            " from interest_requests r left join sellers s on s.id = r.seller_id"
            " where ($1 = 'all' or r.status = $1) order by (r.status = 'new') desc, r.created_at desc limit $2",
            a.status, a.limit)
        counts = {r["status"]: r["n"] for r in await conn.fetch(
            "select status, count(*) as n from interest_requests group by status")}
    return {"status": "ok", "requests": [jsonable(dict(r)) for r in rows],
            "counts": {k: counts.get(k, 0) for k in ("new", "approved", "declined")}}


class InterestDecideArgs(BaseModel):
    id: str
    decision: Literal["approve", "decline", "invite_again"]
    interview: bool = Field(True, description="Approve: the assistant leads the new owner's first conversation.")


def invite_message(language: str, name: str, business: str, link: str, phone: str) -> dict[str, str]:
    text = INVITE_TEXT.get(language, INVITE_TEXT["en"]).format(name=name, business=business, link=link)
    return {"message": text, "whatsapp": f"https://wa.me/91{phone}?text={quote(text)}"}


@tool("interest_decide", model=InterestDecideArgs, scope="ops", kind="write", needs_seller=False, log=False,
      description="Console use: approve a request (creates the business and its invite), decline it, or make a new invite.")
async def interest_decide(app: Any, identity: Identity, a: InterestDecideArgs) -> dict[str, Any]:
    from .ops_tools import SellerCreateArgs, seller_create
    from .owner_tools import SellerArg, owner_invite

    async with app.db.admin_tx() as conn:
        row = await conn.fetchrow("select * from interest_requests where id::text = $1", a.id)
    if row is None:
        raise ToolProblem("not_found", "No such request.")
    if a.decision == "decline":
        if row["status"] == "approved":
            raise ToolProblem("invalid", "This one is already a business. Remove the business from the console instead.")
        async with app.db.admin_tx() as conn:
            await conn.execute("update interest_requests set status = 'declined', decided_at = now() where id = $1", row["id"])
        return {"status": "done", "state": "declined"}

    seller_id = row["seller_id"]
    if seller_id is None:
        async with app.db.admin_tx() as conn:
            seller_id = await conn.fetchval("select id from sellers where phone = $1", "+91" + row["phone"])
        if seller_id is None:
            if a.decision == "invite_again":
                raise ToolProblem("invalid", "Approve the request first.")
            made = await seller_create(app, identity, SellerCreateArgs(
                phone=row["phone"], display_name=row["name"], business_name=row["business_name"],
                language=row["language"], interview=a.interview))
            seller_id = made["seller_id"]
    invite = await owner_invite(app, identity, SellerArg(seller_id=str(seller_id)))
    if invite.get("status") != "done":
        raise ToolProblem("invalid", "The invite could not be made.")
    async with app.db.admin_tx() as conn:
        await conn.execute(
            "update interest_requests set status = 'approved', seller_id = $2, decided_at = coalesce(decided_at, now()),"
            " invited_at = now() where id = $1", row["id"], seller_id)
    return {"status": "done", "state": "approved", "seller_id": str(seller_id), "link": invite["link"],
            "valid_days": invite["valid_days"], "phone": row["phone"], "language": row["language"],
            **invite_message(row["language"], row["name"], row["business_name"], invite["link"], row["phone"])}
