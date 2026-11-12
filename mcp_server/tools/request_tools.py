"""An order a customer places on the shared price list.

The customer has no account and the owner is not in the conversation, so the order is not saved:
it is held as a proposal with a pending question, exactly like a payment the assistant was not
sure about. The owner sees "Order from your page by ..." in the app and in the next conversation,
and says yes, edit or no. Prices come from the records, never from the page; who the customer is
is decided by the phone number, not by the name typed.
"""
from __future__ import annotations

import re
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from ..policy import submit
from ..registry import SellerCtx, ToolProblem, tool
from ..util import fold, inr, qty_str
from .commerce_tools import OrderLineArg, RecordOrderArgs, describe_lines, plan_record_order
from .customer_tools import order_page_path, owner_whatsapp
from .memory_tools import norm_phone
from .page_tools import availability, fit_day
from .share_tools import business_name

MOST_WAITING_PER_PHONE = 1       # one order at a time from one number, until the shop answers
MOST_PER_PAGE_PER_HOUR = 30      # more than this from one link in an hour is not customers
HOLD_DAYS = 7                    # a page order waits for the owner this long


class RequestLine(BaseModel):
    item: str = Field(min_length=1, max_length=64, description="The product's id, as the page carries it.")
    qty: float = Field(gt=0, le=999)


class OrderRequestArgs(BaseModel):
    view_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=2, max_length=80)
    phone: str = Field(min_length=10, max_length=20)
    lines: list[RequestLine] = Field(min_length=1, max_length=20)
    note: str | None = Field(None, max_length=200)
    fulfilment: Literal["pickup", "delivery"] = "pickup"
    address: str | None = Field(None, max_length=240, description="Where to deliver, when the customer asked for delivery.")
    language: Literal["te", "hi", "en"] | None = Field(None, description="The language the customer read the page in.")
    slot: str | None = Field(None, max_length=40, description="One of the times the shop offers, when it offers any.")
    pay: Literal["upi", "cash", "khata"] = Field("upi", description="How the customer means to pay.")


def mobile_digits(phone: str | None) -> str | None:
    """The ten digits of an Indian mobile number, or None."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits if len(digits) == 10 and digits[0] in "6789" else None


@tool("order_request", model=OrderRequestArgs, scope="ops", kind="write",
      description="Channel use: an order a customer placed on a shared price list. It is held as a question for "
                  "the owner; nothing is saved until they say yes.")
async def order_request(sc: SellerCtx, a: OrderRequestArgs) -> dict[str, Any]:
    c = sc.conn
    view = await c.fetchrow(
        "select kind, spec from shared_views where id::text = $1 and revoked_at is null and expires_at > now()", a.view_id)
    if view is None or view["kind"] != "price_list":
        raise ToolProblem("not_found", "This list is no longer shared. Ask the shop for a new link.", code="gone")
    if (view["spec"] or {}).get("accept_orders") is False:
        raise ToolProblem("invalid", "This shop does not take orders from the page. Please message them instead.", code="no_orders")
    digits = mobile_digits(a.phone)
    if digits is None:
        raise ToolProblem("invalid", "Give a 10-digit mobile number, so the shop can reach you.", code="phone")
    phone = norm_phone(digits)
    name = " ".join(a.name.split())[:80]
    if not re.search(r"[^\W\d_]", name):
        raise ToolProblem("invalid", "Give your name.", code="name")

    waiting = await c.fetch(
        "select p.id from pending_questions q join proposals p on p.id = q.proposal_id"
        " where q.answered_at is null and q.expires_at > now() and p.outcome is null"
        " and p.validation->'plan'->'source'->>'phone' = $1 order by p.created_at desc", phone)
    if len(waiting) >= MOST_WAITING_PER_PHONE:
        raise ToolProblem("invalid", "An order from this number is already waiting for the shop to confirm. "
                                     "Once they answer, you can send another.", code="waiting",
                          page=order_page_path(sc, waiting[0]["id"]))
    recent = await c.fetchval(
        "select count(*) from proposals where created_at > now() - interval '1 hour'"
        " and validation->'plan'->'source'->>'page' = $1", a.view_id)
    if recent >= MOST_PER_PAGE_PER_HOUR:
        raise ToolProblem("invalid", "The shop is receiving a lot of orders right now. Please try again in a while.", code="busy")

    avail = await availability(sc)
    if avail["no_day"]:
        raise ToolProblem("invalid", "The shop is not taking orders for the next two weeks. Please message them.", code="no_day")
    lines: list[OrderLineArg] = []
    for line in a.lines:
        row = await c.fetchrow(
            "select e.id, e.name from items i join entities e on e.id = i.entity_id"
            " where e.id::text = $1 and i.active and e.status = 'active' and app.price_at(i.id) is not null", line.item)
        if row is None:
            raise ToolProblem("invalid", "One of the items is no longer on the list. Reload the page and try again.", code="stale")
        if str(row["id"]) in avail["sold_out"]:
            raise ToolProblem("invalid", f"{row['name']} is sold out today. Take it off the order, or message the shop.", code="sold_out", name=row["name"])
        lines.append(OrderLineArg(item=str(row["id"]), qty=line.qty))
    from decimal import Decimal
    try:
        day, why = fit_day(avail, [(x.item, Decimal(str(x.qty))) for x in lines], sc.now.date())
    except ValueError as e:
        raise ToolProblem("invalid", str(e), code="too_much", **getattr(e, "detail", {})) from e
    if day is None:
        raise ToolProblem("invalid", "That is more than the shop can make in the next two weeks. Reduce the quantity, or message the shop.", code="too_far")
    taken_for = day.isoformat() if day != sc.now.date() else None

    note = " ".join((a.note or "").split())[:200]
    address = " ".join((a.address or "").split())[:240]
    if a.fulfilment == "delivery" and len(address) < 6:
        raise ToolProblem("invalid", "Give the address to deliver to, or choose pickup.", code="address")
    how = f"delivery to {address}" if a.fulfilment == "delivery" else "pickup"
    from .customer_tools import shop_profile
    shop = await shop_profile(sc)
    slot = next((s for s in shop["slots"] if s.lower() == (a.slot or "").strip().lower()), None)
    if shop["slots"] and a.slot and slot is None:
        raise ToolProblem("invalid", "That time is not one the shop offers. Choose one of the times shown.", code="slot")
    pay = a.pay if a.pay != "khata" or shop["khata_ok"] else "upi"
    if slot:
        how += f", {slot}"
    args = RecordOrderArgs(customer=name, customer_phone=phone, lines=lines, confidence=1.0, due=taken_for,
                           notes=f"Ordered on the shop page, {how}" + (f". Note: {note}" if note else ""))
    plan = await plan_record_order(sc, args)
    if taken_for:
        plan.notes.append(f"Taken for {day:%A %d %b}: " + "; ".join(why) + ".")

    # The number says who it is. A name alone can be a namesake, and the page is open to anyone.
    notes = list(plan.notes)
    known = await c.fetchrow(
        "select id, name, phone from entities where status = 'active' and kind = 'person'"
        " and right(regexp_replace(coalesce(phone, ''), '\\D', '', 'g'), 10) = $1 order by created_at limit 1", digits)
    if known is not None:
        if plan.data["customer_id"] != str(known["id"]):
            notes.append(f"The number is {known['name']}'s, so the order goes under {known['name']}"
                         + (f" (the page said '{name}')." if fold(name) != fold(known["name"]) else "."))
        plan.data.update(customer_id=str(known["id"]), customer_name=known["name"])
    elif plan.data["customer_id"]:
        other = await c.fetchval("select phone from entities where id = $1", UUID(plan.data["customer_id"]))
        if other and mobile_digits(other) not in (None, digits):
            plan.data.update(customer_id=None, customer_name=name)
            notes = [n for n in notes if "new customer" not in n]
            notes.append(f"A customer called {name} is saved with a different number, so this is a new customer.")
        else:
            notes.append(f"Matched to your customer {plan.data['customer_name']} by name; "
                         f"the number {digits} will be saved for them.")
    plan.notes = notes
    plan.ask_reasons = ["a customer placed this on your shared price list; it is saved only when you say yes"]
    what = describe_lines(plan.data["lines"])
    plan.summary = (f"Order from your page by {plan.data['customer_name']} ({digits}): {what} = {inr(plan.data['total'])}, "
                    + ("delivery" if a.fulfilment == "delivery" else "pickup") + (f" {slot}" if slot else "")
                    + {"upi": "", "cash": ", pays cash when collecting", "khata": ", asks to put it on their khata"}[pay]
                    + (f". Note: {note}" if note else ""))
    plan.data["source"] = {"page": a.view_id, "phone": phone, "name": name}
    plan.data["attributes"] = {"fulfilment": a.fulfilment, "address": address or None, "note": note or None,
                               "page": a.view_id, "phone": phone, "expected": taken_for, "lang": a.language,
                               "slot": slot, "pay": pay}

    held = await submit(sc, plan, 1.0, args)
    if held.get("status") != "needs_confirmation":
        raise ToolProblem("error", "The order could not be held for the shop.")
    # submit hands back the short id the owner sees; the row is found by it
    proposal_id = await c.fetchval(
        "select proposal_id from pending_questions where proposal_id::text like $1 || '%' order by asked_at desc limit 1",
        held["proposal_id"])
    await c.execute("update pending_questions set expires_at = now() + make_interval(days => $2) where proposal_id = $1",
                    proposal_id, HOLD_DAYS)
    page = order_page_path(sc, proposal_id)
    text = (f"New order on your page: {plan.data['customer_name']} ({digits}) wants {what} for "
            f"{inr(plan.data['total'])}, {how}." + (f" Note: {note}." if note else "") + " Open Sahachar to accept.")
    await c.execute(
        "insert into events (seller_id, channel, kind, actor, thread_key, parent_event_id, payload)"
        " values ($1, $2, 'order_request', 'system', $3, $4, $5)",
        sc.seller_id, sc.channel, sc.thread_key, sc.call_event_id, {"text": text, "proposal_id": str(proposal_id), "page": page})
    shop = "".join(ch for ch in sc.seller["phone"] or "" if ch.isdigit())
    return {"status": "ok", "owner_text": text, "request": {
        "proposal_id": str(proposal_id), "page": page, "business": business_name(sc), "customer": plan.data["customer_name"],
        "phone": digits, "note": note or None, "total_inr": plan.data["total"], "fulfilment": a.fulfilment, "address": address or None,
        "lines": [{"name": x["name"], "qty": f"{qty_str(x['qty'])} {x['unit']}", "total_inr": x["line_total"]}
                  for x in plan.data["lines"]],
        "shop_phone": shop if len(shop) >= 10 else None, "holds_days": HOLD_DAYS,
        "whatsapp": owner_whatsapp(sc, phone, plan.data["customer_name"], plan.data["lines"], plan.data["total"], page)}}
