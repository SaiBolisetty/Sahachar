"""The customer's side of an order placed on the shop page: their own order page and what they
can do there. They have no account; the signed link is their key.

The page shows where the order stands (sent, confirmed, being prepared, ready or on the way,
delivered), what is due, and once the shop has confirmed, a UPI payment with a QR code. "I have
paid" does not write money into the books: it is held as a question for the owner, who checks
their UPI app and says yes, exactly like any other payment the assistant was not sure about.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from ..gst import since_year, valid_fssai, valid_gstin
from ..policy import submit
from ..registry import SellerCtx, ToolProblem, tool
from ..sharing import sign, upi_link, whatsapp_link
from ..timeparse import human
from ..util import inr, jsonable, qty_str
from .commerce_tools import RecordMoneyArgs, describe_lines, plan_record_money
from .share_tools import business_name, upi_id

ORDER_PAGE_LIFE = 90 * 24 * 3600        # the customer's link keeps working this long
HOLD_DAYS = 7

# What the customer sees for the order's stage in the shop's books.
STAGE_OF_STATUS = {"received": "confirmed", "confirmed": "confirmed", "in_production": "preparing", "packed": "ready",
                   "shipped": "on_the_way", "delivered": "delivered", "cancelled": "cancelled"}
PROFILE_FACTS = ("address", "hours", "delivery", "about", "upi_id", "gstin", "fssai", "since", "slots", "khata_on_page")
YES = ("yes", "true", "on", "avunu", "haan", "ha", "sure", "allowed", "ok")


def slots_of(text: Any) -> list[str]:
    """The pickup or delivery times the owner said, as short choices: "morning 8 to 10, evening 4 to 6"."""
    parts = re.split(r"\s*(?:[,;/|]|\band\b|\bleda\b|\bor\b|\byaa\b)\s*", str(text or ""))
    out = []
    for p in parts:
        p = " ".join(p.split())[:40]
        if len(p) >= 2 and p.lower() not in (x.lower() for x in out):
            out.append(p)
    return out[:6]


def order_page_path(sc: SellerCtx, proposal_id: Any) -> str:
    """The customer's own page for an order placed on the shop page: a signed link, good for months."""
    return "/o/" + sign({"k": "order", "s": str(sc.seller_id), "p": str(proposal_id)}, sc.app.settings.share_secret,
                        life=ORDER_PAGE_LIFE, step=3600)


def phone_digits(phone: str | None) -> str | None:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        digits = "91" + digits
    return digits if len(digits) >= 11 else None


async def shop_profile(sc: SellerCtx) -> dict[str, Any]:
    """What a customer may know about the shop: name, number, where, when, delivery, payment."""
    rows = await sc.conn.fetch(
        "select predicate, object_value from facts where subject_entity_id = $1 and valid_to is null"
        " and predicate = any($2::text[]) order by valid_from", sc.business_entity_id, list(PROFILE_FACTS))
    facts = {r["predicate"]: (str(r["object_value"]).strip() if r["object_value"] is not None else "") for r in rows}
    return {
        "name": business_name(sc), "phone": phone_digits(sc.seller["phone"]),
        "address": facts.get("address") or None, "hours": facts.get("hours") or None,
        "delivery": facts.get("delivery") or None, "about": facts.get("about") or None,
        "upi_id": await upi_id(sc), "gstin": valid_gstin(facts.get("gstin")),
        "fssai": valid_fssai(facts.get("fssai")), "since": since_year(facts.get("since")),
        "slots": slots_of(facts.get("slots")),
        "khata_ok": (re.findall(r"\w+", str(facts.get("khata_on_page") or "").lower()) or [""])[0] in YES,
        # The pages a customer opens speak the owner's language first; the customer can switch.
        "language": (sc.seller.get("primary_language") or "en")[:2],
    }


async def _proposal(sc: SellerCtx, proposal_id: str) -> Any:
    row = await sc.conn.fetchrow(
        "select p.id, p.outcome, p.validation, p.result, p.created_at, q.expires_at"
        " from proposals p left join pending_questions q on q.proposal_id = p.id"
        " where p.id::text like $1 || '%' and p.tool_name = 'record_order'"
        " and p.validation->'plan'->'source'->>'page' is not null order by p.created_at desc limit 1", proposal_id)
    if row is None:
        raise ToolProblem("not_found", "There is no such order.")
    return row


async def _order_of(sc: SellerCtx, proposal: Any) -> Any:
    number = str(((proposal["result"] or {}).get("order") or {}).get("number") or "").lstrip("#")
    if not number.isdigit():
        return None
    return await sc.conn.fetchrow(
        "select o.id, o.order_no, o.status, o.total_inr, o.due_at, o.attributes, o.customer_entity_id, c.name as customer,"
        " coalesce(b.paid_inr, 0) as paid, coalesce(b.balance_inr, o.total_inr) as balance"
        " from orders o left join entities c on c.id = o.customer_entity_id left join order_balances b on b.order_id = o.id"
        " where o.order_no = $1", int(number))


class OrderPageArgs(BaseModel):
    proposal_id: str = Field(min_length=4, max_length=64)


async def shop_page(sc: SellerCtx, view_id: Any) -> str | None:
    """The shop page an order came from, while the owner still shares it: where "Order again" goes."""
    if not view_id:
        return None
    left = await sc.conn.fetchval(
        "select extract(epoch from expires_at - now()) from shared_views where id::text = $1"
        " and revoked_at is null and expires_at > now()", str(view_id))
    if not left:
        return None
    from .view_tools import view_path
    return view_path(sc, view_id, float(left))


@tool("order_page_data", model=OrderPageArgs, scope="ops", kind="read", log=False,
      description="Channel use: what the customer's order page shows, for the page opened from its signed link.")
async def order_page_data(sc: SellerCtx, a: OrderPageArgs) -> dict[str, Any]:
    c = sc.conn
    p = await _proposal(sc, a.proposal_id)
    plan = (p["validation"] or {}).get("plan") or {}
    source = plan.get("source") or {}
    attributes = plan.get("attributes") or {}
    shop = await shop_profile(sc)
    page: dict[str, Any] = {
        "shop": shop, "proposal_id": str(p["id"]), "customer": plan.get("customer_name"),
        "phone": re.sub(r"\D", "", source.get("phone") or "")[-10:] or None,
        "placed": human(p["created_at"].astimezone(sc.now.tzinfo), sc.now),
        "placed_iso": p["created_at"].astimezone(sc.now.tzinfo).isoformat(),
        "shop_page": await shop_page(sc, source.get("page")),
        "fulfilment": attributes.get("fulfilment") or "pickup", "address": attributes.get("address"),
        "note": attributes.get("note"), "slot": attributes.get("slot"), "pay": attributes.get("pay") or "upi",
        "lines": [{"name": x["name"], "qty": f"{qty_str(x['qty'])} {x['unit']}", "total_inr": x["line_total"]}
                  for x in plan.get("lines") or []],
        "total_inr": plan.get("total"), "paid_inr": "0", "balance_inr": plan.get("total"),
        "order_no": None, "payment": None, "claim": None, "invoice": None,
    }
    if attributes.get("expected"):
        try:
            page["due"] = f"{datetime.fromisoformat(attributes['expected']):%A %d %b}"
            page["due_iso"] = datetime.fromisoformat(attributes["expected"]).isoformat()
        except ValueError:
            pass
    if p["outcome"] is None:
        page["stage"] = "waiting" if p["expires_at"] is None or p["expires_at"] > sc.now else "expired"
        return {"status": "ok", "page": page}
    if p["outcome"] == "declined":
        page["stage"] = "declined"
        return {"status": "ok", "page": page}
    order = await _order_of(sc, p)
    if order is None:
        page["stage"] = "confirmed"
        return {"status": "ok", "page": page}
    lines = await c.fetch("select description, qty, unit, line_total_inr from order_lines where order_id = $1 order by id", order["id"])
    page.update({
        "stage": STAGE_OF_STATUS.get(order["status"], "confirmed"), "order_no": order["order_no"],
        "customer": order["customer"] or page["customer"],
        "lines": [{"name": r["description"], "qty": f"{qty_str(r['qty'])} {r['unit']}", "total_inr": r["line_total_inr"]} for r in lines],
        "total_inr": order["total_inr"], "paid_inr": order["paid"], "balance_inr": order["balance"],
        "due": human(order["due_at"].astimezone(sc.now.tzinfo), sc.now, with_time=False) if order["due_at"] else None,
        "due_iso": order["due_at"].astimezone(sc.now.tzinfo).isoformat() if order["due_at"] else None,
        "fulfilment": (order["attributes"] or {}).get("fulfilment") or page["fulfilment"],
        "address": (order["attributes"] or {}).get("address") or page["address"],
    })
    balance = Decimal(str(order["balance"]))
    if balance > 0 and shop["upi_id"] and order["status"] != "cancelled" and page.get("pay") != "khata":
        link = upi_link(shop["upi_id"], shop["name"], balance, note=f"Order #{order['order_no']}")
        page["payment"] = {"amount_inr": balance, "upi_id": shop["upi_id"], "link": link}
    claim = await c.fetchrow(
        "select outcome, created_at from proposals where tool_name = 'record_money'"
        " and validation->'plan'->'source'->>'claim' = $1 order by created_at desc limit 1", str(p["id"]))
    if claim is not None:
        page["claim"] = {"state": "told" if claim["outcome"] is None else claim["outcome"],
                         "when": human(claim["created_at"].astimezone(sc.now.tzinfo), sc.now),
                         "when_iso": claim["created_at"].astimezone(sc.now.tzinfo).isoformat()}
    page["feedback"] = await feedback_of(sc, p["id"])
    if await c.fetchval("select 1 from invoices where order_id = $1", order["id"]):
        page["invoice"] = "/bill/" + sign({"k": "bill", "s": str(sc.seller_id), "o": str(order["id"])}, sc.app.settings.share_secret)
    return {"status": "ok", "page": jsonable(page)}


class PaymentClaimArgs(BaseModel):
    proposal_id: str = Field(min_length=4, max_length=64)
    utr: str | None = Field(None, max_length=40, description="The UPI reference the customer typed, if any.")


# Every rule and detail of the shop is something the owner said once; these are the ones the app knows
# by name. (predicate, shown to customers on the page or the bill, worth asking for when missing)
SHOP_FACTS = (
    ("business_type", False, True), ("address", True, True), ("hours", True, True), ("delivery", True, False),
    ("about", True, False), ("upi_id", True, True), ("fssai", True, False), ("since", True, False), ("gstin", True, False),
    ("slots", True, False), ("khata_on_page", True, False), ("order_cutoff", False, False), ("order_notice_days", False, False),
    ("closed_days", False, False), ("capacity_orders_per_day", False, False), ("gst_rate", False, False), ("state", False, False),
    ("invoice_prefix", False, False), ("legal_name", False, False), ("confirmation_policy", False, False),
)


class NoArgs(BaseModel):
    pass


@tool("shop_knows", model=NoArgs, kind="read",
      description="""Everything saved about the shop itself: address, hours, delivery, UPI, FSSAI, ordering rules,
      slots and the rest, with what customers see on the page. Use it when the owner asks what you know about
      their shop or what their page shows.""")
async def shop_knows(sc: SellerCtx, a: NoArgs) -> dict[str, Any]:
    rows = await sc.conn.fetch(
        "select predicate, object_value, valid_from from facts where subject_entity_id = $1 and valid_to is null"
        " and predicate = any($2::text[]) order by valid_from", sc.business_entity_id, [k for k, _, _ in SHOP_FACTS])
    have = {r["predicate"]: r for r in rows}
    facts, missing = [], []
    for key, on_page, ask in SHOP_FACTS:
        r = have.get(key)
        if r is None:
            if ask:
                missing.append(key)
            continue
        value = r["object_value"]
        facts.append({"key": key, "value": value if isinstance(value, str) else jsonable(value), "on_page": on_page,
                      "since": human(r["valid_from"].astimezone(sc.now.tzinfo), sc.now, with_time=False)})
    return {"status": "ok", "name": business_name(sc), "language": (sc.seller.get("primary_language") or "en")[:2],
            "facts": facts, "missing": missing}


class FeedbackArgs(BaseModel):
    proposal_id: str = Field(min_length=4, max_length=64)
    good: bool
    text: str | None = Field(None, max_length=200)


@tool("order_feedback", model=FeedbackArgs, scope="ops", kind="write",
      description="Channel use: the customer's word on an order, from their order page. Kept for the owner only.")
async def order_feedback(sc: SellerCtx, a: FeedbackArgs) -> dict[str, Any]:
    p = await _proposal(sc, a.proposal_id)
    order = await _order_of(sc, p)
    if order is None or order["status"] not in ("packed", "shipped", "delivered"):
        raise ToolProblem("invalid", "This can be said once the order is ready.", code="too_soon")
    plan = (p["validation"] or {}).get("plan") or {}
    text = " ".join((a.text or "").split())[:200] or None
    await sc.conn.execute(
        "insert into events (seller_id, channel, kind, actor, thread_key, payload)"
        " values ($1, 'web', 'feedback', 'system', 'page', $2)",
        sc.seller_id, {"order": f"#{order['order_no']}", "customer": order["customer"] or plan.get("customer_name"),
                       "good": a.good, "text": text, "proposal_id": str(p["id"])})
    who = order["customer"] or plan.get("customer_name") or "A customer"
    owner_text = (f"{who} says order #{order['order_no']} was " + ("good" if a.good else "not so good")
                  + (f": \"{text}\"" if text else "."))
    return {"status": "ok", "owner_text": owner_text}


async def feedback_of(sc: SellerCtx, proposal_id: Any) -> dict[str, Any] | None:
    row = await sc.conn.fetchrow(
        "select payload from events where kind = 'feedback' and payload->>'proposal_id' = $1"
        " order by occurred_at desc limit 1", str(proposal_id))
    return dict(row["payload"]) if row else None


@tool("payment_claim", model=PaymentClaimArgs, scope="ops", kind="write",
      description="Channel use: the customer says they paid the balance of their page order by UPI. Held as a "
                  "question for the owner; nothing enters the books until they say yes.")
async def payment_claim(sc: SellerCtx, a: PaymentClaimArgs) -> dict[str, Any]:
    c = sc.conn
    p = await _proposal(sc, a.proposal_id)
    if p["outcome"] not in ("approved", "edited"):
        raise ToolProblem("invalid", "The shop has not confirmed this order yet.", code="not_confirmed")
    order = await _order_of(sc, p)
    if order is None or order["status"] == "cancelled":
        raise ToolProblem("invalid", "This order is not open any more.", code="closed")
    balance = Decimal(str(order["balance"]))
    if balance <= 0:
        raise ToolProblem("invalid", "This order is already paid. Thank you!", code="paid")
    waiting = await c.fetchval(
        "select count(*) from proposals where tool_name = 'record_money' and outcome is null"
        " and validation->'plan'->'source'->>'claim' = $1", str(p["id"]))
    if waiting:
        raise ToolProblem("invalid", "You already told the shop. They will confirm once they see the payment.", code="told")
    utr = re.sub(r"[^\w-]", "", a.utr or "")[:40] or None
    args = RecordMoneyArgs(
        direction="in", amount_inr=float(balance), counterparty=str(order["customer_entity_id"]) if order["customer_entity_id"] else None,
        order=f"#{order['order_no']}", method="upi", category="payment", confidence=1.0,
        note="Paid on the order page" + (f", UPI ref {utr}" if utr else ""))
    plan = await plan_record_money(sc, args)
    who = order["customer"] or "the customer"
    plan.ask_reasons = ["the customer says they paid on their order page; check your UPI app before saying yes"]
    plan.summary = (f"Payment from your page: {who} says they paid {inr(balance)} by UPI for order #{order['order_no']}"
                    + (f" (ref {utr})" if utr else ""))
    source = ((p["validation"] or {}).get("plan") or {}).get("source") or {}
    plan.data["source"] = {"claim": str(p["id"]), "page": source.get("page"), "phone": source.get("phone")}
    held = await submit(sc, plan, 1.0, args)
    if held.get("status") != "needs_confirmation":
        raise ToolProblem("error", "The payment could not be noted for the shop.")
    await c.execute(
        "update pending_questions set expires_at = now() + make_interval(days => $2)"
        " where proposal_id::text like $1 || '%'", held["proposal_id"], HOLD_DAYS)
    text = (f"{who} says they paid {inr(balance)} by UPI for order #{order['order_no']}"
            + (f" (ref {utr})" if utr else "") + ". Check your UPI app, then confirm in Sahachar.")
    await c.execute(
        "insert into events (seller_id, channel, kind, actor, thread_key, parent_event_id, payload)"
        " values ($1, $2, 'payment_claim', 'system', $3, $4, $5)",
        sc.seller_id, sc.channel, sc.thread_key, sc.call_event_id, {"text": text, "proposal_id": held["proposal_id"]})
    return {"status": "ok", "owner_text": text, "claimed_inr": str(balance)}


def owner_whatsapp(sc: SellerCtx, phone: str | None, customer: str | None, lines: list[dict[str, Any]], total: Any,
                   page: str) -> str | None:
    """A WhatsApp link for the owner: the order page link, typed into a chat with the customer."""
    digits = phone_digits(phone)
    if not digits:
        return None
    url = (sc.app.settings.public_url or "") + page
    text = (f"Namaste{' ' + customer if customer else ''}, {business_name(sc)} here. Your order: {describe_lines(lines)}"
            f" = {inr(total)}. See it, pay and track it here: {url}")
    return whatsapp_link(digits, text)


__all__ = ["order_page_data", "payment_claim", "order_page_path", "owner_whatsapp", "shop_profile", "STAGE_OF_STATUS", "timedelta"]
