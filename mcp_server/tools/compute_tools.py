"""compute: the arithmetic and the lists. Pure reads; the model never adds, multiplies or counts."""
from __future__ import annotations

import ast
import math
import re
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..memory import _LINES_SQL, missing_details
from ..refs import NOT_A_PARTY, pick_entity
from ..registry import SellerCtx, ToolProblem, tool
from ..timeparse import WhenError, human, parse_when
from ..util import inr, qty_str, sid
from .commerce_tools import D, OrderLineArg, describe_lines, money, price_lines
from .memory_tools import norm_key

ComputeKind = Literal[
    "order_total", "pending", "orders", "today_plan", "week_plan", "material_needed",
    "stock_on_hand", "sales_summary", "sales_compare", "reorder_due", "payments",
    "products", "people", "reminders", "shared", "money_summary",
]


class ComputeArgs(BaseModel):
    kind: ComputeKind = Field(description=(
        "order_total: price a list of lines without saving. "
        "pending: who owes money (all, or one person). "
        "orders: list orders, filtered by status, customer or dates. "
        "today_plan: what is due, to pack, to collect and to remember on a day. "
        "week_plan: how many of each product to make between two dates. "
        "material_needed: raw material required for open orders between two dates, against stock. "
        "stock_on_hand: raw material in stock. "
        "sales_summary: orders, revenue, money in and out, top products and customers between two dates. "
        "sales_compare: two periods side by side. "
        "reorder_due: customers who usually reorder and are due. "
        "payments: money received and paid out, entry by entry with ids, for one person or a period. "
        "money_summary: where the money went: in, out and what is left for today, this week and this month, "
        "money in by cash/UPI, money out by head (raw material, rent, salary...), and what customers still owe. "
        "products: everything sold, with prices. people: customers and everyone else, with what they owe. "
        "reminders: every open reminder and task. shared: the links the owner has shared, and whether they still work."))
    person: str | None = Field(None, description="A customer or other person, by name or id.")
    day: str | None = Field(None, description="For today_plan: which day. Default today.")
    date_from: str | None = Field(None, description="Start of the period: a date or words like today, monday.")
    date_to: str | None = Field(None, description="End of the period.")
    compare_from: str | None = Field(None, description="sales_compare: start of the second period.")
    compare_to: str | None = Field(None, description="sales_compare: end of the second period.")
    status: str | None = Field(None, description="orders: a stage, or 'open' for everything not delivered or cancelled.")
    lines: list[OrderLineArg] = Field(default_factory=list, description="order_total: the lines to price.")
    discount_inr: float = Field(0, ge=0)
    delivery_inr: float = Field(0, ge=0)


def _day(sc: SellerCtx, text: str | None, default: date) -> date:
    if not text:
        return default
    try:
        return parse_when(text, sc.now)[0].date()
    except WhenError as e:
        raise ToolProblem("invalid", str(e)) from e


def _label(sc: SellerCtx, d: date) -> str:
    return human(datetime.combine(d, time(0, 0), sc.now.tzinfo), sc.now, with_time=False)


def _bounds(sc: SellerCtx, first: date, last: date) -> tuple[datetime, datetime]:
    tz = sc.now.tzinfo
    return datetime.combine(first, time(0, 0), tz), datetime.combine(last + timedelta(days=1), time(0, 0), tz)


async def order_total(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    if not a.lines:
        raise ToolProblem("invalid", "Give the lines to price.")
    lines, cautions = await price_lines(sc, a.lines)
    subtotal = sum((D(x["line_total"]) for x in lines), Decimal(0))
    total = subtotal - money(a.discount_inr) + money(a.delivery_inr)
    return {"lines": [{"product": x["name"], "qty": qty_str(x["qty"]), "unit_price_inr": x["unit_price"],
                       "line_total_inr": x["line_total"]} for x in lines],
            "subtotal_inr": subtotal, "discount_inr": money(a.discount_inr), "delivery_inr": money(a.delivery_inr),
            "total_inr": total, "says": f"{describe_lines(lines)} = {inr(total)}", "cautions": cautions}


async def pending(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    c = sc.conn
    if a.person:
        person, note = await pick_entity(sc, a.person, exclude=(*NOT_A_PARTY, "business"), what="person",
                                         prefer_pending=True)
        sc.touch(person["id"])
        orders = await c.fetch(
            "select o.order_no, o.placed_at, o.status, b.total_inr, b.paid_inr, b.balance_inr,"
            f" {_LINES_SQL} as lines from order_balances b join orders o on o.id = b.order_id"
            " where b.customer_entity_id = $1 and b.balance_inr > 0 order by o.placed_at", person["id"])
        total = sum((r["balance_inr"] for r in orders), Decimal(0))
        out: dict[str, Any] = {
            "person": person["name"], "pending_inr": total,
            "orders": [{"order": f"#{r['order_no']}", "placed": f"{r['placed_at']:%d %b}", "status": r["status"],
                        "what": r["lines"], "total_inr": r["total_inr"], "paid_inr": r["paid_inr"],
                        "balance_inr": r["balance_inr"]} for r in orders],
            "says": f"{person['name']} owes {inr(total)}" if total else f"{person['name']} owes nothing",
        }
        if note:
            out["note"] = note
        return out
    rows = await c.fetch(
        "select e.name, p.pending_inr, p.open_orders, p.entity_id,"
        " (select min(o.placed_at) from order_balances b join orders o on o.id = b.order_id"
        "   where b.customer_entity_id = p.entity_id and b.balance_inr > 0) as oldest"
        " from pending_by_person p join entities e on e.id = p.entity_id order by p.pending_inr desc limit 50")
    total = sum((r["pending_inr"] for r in rows), Decimal(0))
    sc.touch(*[r["entity_id"] for r in rows[:10]])
    return {"total_pending_inr": total, "people": len(rows),
            "by_person": [{"name": r["name"], "pending_inr": r["pending_inr"], "orders": r["open_orders"],
                           "oldest": f"{r['oldest']:%d %b}" if r["oldest"] else None} for r in rows],
            "says": f"{inr(total)} pending from {len(rows)} people" if rows else "Nobody owes anything"}


async def list_orders(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    where, params = ["true"], []
    status = norm_key(a.status or "")
    if status == "open" or (not status and not a.date_from and not a.date_to and not a.person):
        where.append("o.status not in ('delivered', 'cancelled')")
    elif status and status != "all":
        params.append(status)
        where.append(f"o.status = ${len(params)}")
    if a.person:
        person, _ = await pick_entity(sc, a.person, exclude=(*NOT_A_PARTY, "business"), what="customer")
        sc.touch(person["id"])
        params.append(person["id"])
        where.append(f"o.customer_entity_id = ${len(params)}")
    if a.date_from or a.date_to:
        first = _day(sc, a.date_from, sc.now.date())
        last = _day(sc, a.date_to, first)
        lo, hi = _bounds(sc, first, last)
        params += [lo, hi]
        where.append(f"coalesce(o.due_at, o.placed_at) >= ${len(params) - 1} and coalesce(o.due_at, o.placed_at) < ${len(params)}")
    rows = await sc.conn.fetch(
        "select o.id, o.order_no, c.name as customer, o.status, o.total_inr, o.placed_at, o.due_at, o.attributes,"
        " o.discount_inr, o.delivery_inr, o.notes,"
        f" coalesce(b.balance_inr, 0) as balance_inr, {_LINES_SQL} as lines"
        " from orders o left join entities c on c.id = o.customer_entity_id"
        " left join order_balances b on b.order_id = o.id"
        f" where {' and '.join(where)} order by coalesce(o.due_at, o.placed_at) limit 60", *params)
    tz = sc.now.tzinfo
    return {"count": len(rows), "orders": [
        {"order": f"#{r['order_no']}", "customer": r["customer"], "status": r["status"], "what": r["lines"],
         "total_inr": r["total_inr"], "balance_inr": r["balance_inr"],
         "due": human(r["due_at"].astimezone(tz), sc.now, with_time=False) if r["due_at"] else None,
         "placed": f"{r['placed_at'].astimezone(tz):%d %b}",
         # an order placed on the shop page says how it goes out
         "from_page": bool((r["attributes"] or {}).get("page")), "fulfilment": (r["attributes"] or {}).get("fulfilment"),
         "address": (r["attributes"] or {}).get("address")} for r in rows],
        # What the Edit form starts from: each line, and the order's own amounts. The screen's only.
        "_display": {"edit": await _order_details(sc, rows)}}


async def _order_details(sc: SellerCtx, rows: list[Any]) -> dict[str, Any]:
    if not rows:
        return {}
    lines = await sc.conn.fetch(
        "select ol.order_id, ol.description, ol.qty, ol.unit, ol.unit_price_inr, i.entity_id"
        " from order_lines ol left join items i on i.id = ol.item_id where ol.order_id = any($1::uuid[]) order by ol.id",
        [r["id"] for r in rows])
    by_order: dict[str, list[dict[str, Any]]] = {}
    for x in lines:
        by_order.setdefault(str(x["order_id"]), []).append({
            "item": sid(x["entity_id"]) if x["entity_id"] else None, "name": x["description"],
            "qty": qty_str(x["qty"]), "unit": x["unit"], "price_inr": x["unit_price_inr"]})
    tz = sc.now.tzinfo
    return {f"#{r['order_no']}": {
        "lines": by_order.get(str(r["id"]), []),
        "due": f"{r['due_at'].astimezone(tz):%Y-%m-%d}" if r["due_at"] else None,
        "discount_inr": r["discount_inr"], "delivery_inr": r["delivery_inr"], "notes": r["notes"]} for r in rows}


async def today_plan(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    c = sc.conn
    day = _day(sc, a.day, sc.now.date())
    lo, hi = _bounds(sc, day, day)
    tz = sc.now.tzinfo
    due = await c.fetch(
        "select o.order_no, c.name as customer, o.status, o.total_inr, o.due_at,"
        f" coalesce(b.balance_inr, 0) as balance_inr, {_LINES_SQL} as lines"
        " from orders o left join entities c on c.id = o.customer_entity_id"
        " left join order_balances b on b.order_id = o.id"
        " where o.status not in ('delivered', 'cancelled') and o.due_at < $1 order by o.due_at", hi)
    tasks = await c.fetch(
        "select cm.id, cm.kind, cm.title, cm.details, cm.rests_on, coalesce(cm.remind_at, cm.due_at) as at, e.name as about"
        " from commitments cm left join entities e on e.id = cm.about_entity_id"
        " where cm.status in ('open', 'snoozed') and (coalesce(cm.remind_at, cm.due_at) < $1"
        "   or coalesce(cm.remind_at, cm.due_at) is null)"
        " order by coalesce(cm.remind_at, cm.due_at) nulls last", hi)
    coming = await c.fetch(
        "select cm.id, cm.kind, cm.title, cm.details, cm.rests_on, coalesce(cm.remind_at, cm.due_at) as at, e.name as about"
        " from commitments cm left join entities e on e.id = cm.about_entity_id"
        " where cm.status in ('open', 'snoozed') and coalesce(cm.remind_at, cm.due_at) >= $1"
        " and coalesce(cm.remind_at, cm.due_at) < $2 order by coalesce(cm.remind_at, cm.due_at) limit 15",
        hi, hi + timedelta(days=7))
    cal = await c.fetchrow("select status, note from calendar_days where day = $1", day)
    money_row = await c.fetchrow(
        "select coalesce(sum(pending_inr), 0) as pending, count(*) as people from pending_by_person")
    waiting = await c.fetch(
        "select q.proposal_id, q.question, q.asked_at, p.tool_name, p.args, p.validation->'plan' as plan"
        " from pending_questions q join proposals p on p.id = q.proposal_id"
        " where q.answered_at is null and q.expires_at > now() and p.outcome is null order by q.asked_at desc limit 10")

    def waiting_card(q: Any) -> dict[str, Any]:
        from .commerce_tools import describe_lines
        from .customer_tools import order_page_path, owner_whatsapp
        plan, args = q["plan"] or {}, q["args"] or {}
        source = plan.get("source") or {}
        kind = ("page_order" if q["tool_name"] == "record_order" and source.get("page")
                else "payment_claim" if source.get("claim") else "question")
        card: dict[str, Any] = {"proposal_id": str(q["proposal_id"]), "question": q["question"], "tool": q["tool_name"],
                                "kind": kind, "from_page": kind != "question",
                                "asked": human(q["asked_at"].astimezone(tz), sc.now)}
        if kind == "page_order":
            attrs = plan.get("attributes") or {}
            page = order_page_path(sc, q["proposal_id"])
            card.update({"customer": plan.get("customer_name"), "phone": (source.get("phone") or "")[-10:] or None,
                         "items": describe_lines(plan.get("lines") or []), "total_inr": plan.get("total"),
                         "fulfilment": attrs.get("fulfilment") or "pickup", "address": attrs.get("address"),
                         "note": attrs.get("note"), "page": page, "slot": attrs.get("slot"), "pay": attrs.get("pay") or "upi",
                         "whatsapp": owner_whatsapp(sc, source.get("phone"), plan.get("customer_name"),
                                                    plan.get("lines") or [], plan.get("total"), page)})
        elif kind == "payment_claim":
            card.update({"amount_inr": args.get("amount_inr"), "order": args.get("order"), "note": args.get("note"),
                         "customer": plan.get("party_name") or plan.get("customer_name")})
        else:
            # The same big values the conversation showed when it asked: who, how much, what.
            from types import SimpleNamespace
            from ..policy import readback
            card["readback"] = readback(sc, SimpleNamespace(tool=q["tool_name"], data=plan))
        return card
    make = await c.fetch("select item_name, unit, to_plan_qty from app.week_plan($1, $2, $2)", sc.seller_id, day)
    # The three things an owner asks first: what came in, what to make, who to collect from.
    came = await c.fetch(
        "select l.amount_inr, e.name from ledger_live l left join entities e on e.id = l.counterparty_entity_id"
        " where l.direction = 'in' and l.occurred_at >= $1 and l.occurred_at < $2 order by l.occurred_at", lo, hi)
    owing = await c.fetch(
        "select e.name, p.pending_inr, (select min(o.placed_at) from orders o join order_balances b on b.order_id = o.id"
        "   where o.customer_entity_id = p.entity_id and b.balance_inr > 0) as since"
        " from pending_by_person p join entities e on e.id = p.entity_id order by p.pending_inr desc limit 3")
    short = [m for m in (await material_needed(sc, ComputeArgs(kind="material_needed", date_from=day.isoformat(),
                                                                date_to=(day + timedelta(days=1)).isoformat())))["materials"]
             if not m["to_buy"].startswith("0 ")][:3]
    quiet = (await reorder_due(sc, ComputeArgs(kind="reorder_due")))["customers"][:4]
    from ..timeparse import upcoming_festivals
    near = upcoming_festivals(sc.now.date(), days=60)
    said = await c.fetch(
        "select payload, occurred_at from events where kind = 'feedback' and occurred_at > now() - interval '7 days'"
        " order by occurred_at desc limit 5")

    def row(r: Any) -> dict[str, Any]:
        return {"order": f"#{r['order_no']}", "customer": r["customer"], "status": r["status"], "what": r["lines"],
                "total_inr": r["total_inr"], "balance_inr": r["balance_inr"],
                "due": human(r["due_at"].astimezone(tz), sc.now, with_time=False),
                "at": r["due_at"].astimezone(tz).isoformat()}

    return {
        "day": _label(sc, day), "calendar": cal["status"] if cal else "open",
        "calendar_note": cal["note"] if cal else None,
        "orders_due": [row(r) for r in due if r["due_at"] >= lo],
        "orders_overdue": [row(r) for r in due if r["due_at"] < lo],
        "to_make": [{"product": m["item_name"], "qty": f"{qty_str(m['to_plan_qty'])} {m['unit']}"}
                    for m in make if m["to_plan_qty"] > 0],
        "reminders_and_tasks": [{"id": sid(t["id"]), "kind": t["kind"], "title": t["title"], "details": t["details"],
                                 "about": t["about"], "when": human(t["at"].astimezone(tz), sc.now) if t["at"] else None,
                                 "overdue": bool(t["at"] and t["at"] < sc.now), "rests_on": t["rests_on"],
                                 "at": t["at"].astimezone(tz).isoformat() if t["at"] else None} for t in tasks],
        "coming_up": [{"id": sid(t["id"]), "kind": t["kind"], "title": t["title"], "details": t["details"],
                       "about": t["about"], "when": human(t["at"].astimezone(tz), sc.now),
                       "rests_on": t["rests_on"]} for t in coming],
        "pending_money_inr": money_row["pending"], "people_owing": money_row["people"],
        "came_in_inr": sum((r["amount_inr"] for r in came), Decimal(0)), "came_in_count": len(came),
        "came_in": [{"name": r["name"], "amount_inr": r["amount_inr"]} for r in came][-5:],
        "to_collect": [{"name": r["name"], "pending_inr": r["pending_inr"],
                        "days": max((sc.now - r["since"]).days, 0) if r["since"] else None} for r in owing],
        "stock_short": [{"material": m["material"], "to_buy": m["to_buy"], "in_stock": m["in_stock"]} for m in short],
        "quiet_regulars": [{"name": q["name"], "days_overdue": q["days_overdue"]} for q in quiet],
        "festival": {"name": near[0][0], "date": near[0][1].isoformat(), "days": (near[0][1] - sc.now.date()).days} if near else None,
        # What customers said about their orders this week, for the owner's eyes only.
        "feedback": [{"customer": f["payload"].get("customer"), "order": f["payload"].get("order"),
                      "good": bool(f["payload"].get("good")), "text": f["payload"].get("text"),
                      "when": human(f["occurred_at"].astimezone(tz), sc.now)} for f in said],
        # Questions the assistant is holding, an order placed on the shared page among them: answered with a tap.
        "waiting": [waiting_card(q) for q in waiting],
    }


async def week_plan(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    first = _day(sc, a.date_from, sc.now.date())
    last = _day(sc, a.date_to, first + timedelta(days=6))
    rows = await sc.conn.fetch(
        "select item_name, unit, ordered_qty, planned_qty, to_plan_qty from app.week_plan($1, $2, $3)",
        sc.seller_id, first, last)
    closed = await sc.conn.fetch(
        "select day from calendar_days where day between $1 and $2 and status = 'closed' order by day", first, last)
    return {"from": _label(sc, first), "to": _label(sc, last),
            "closed_days": [_label(sc, r["day"]) for r in closed],
            "products": [{"product": r["item_name"], "ordered": f"{qty_str(r['ordered_qty'])} {r['unit']}",
                          "already_planned": f"{qty_str(r['planned_qty'])} {r['unit']}",
                          "to_make": f"{qty_str(r['to_plan_qty'])} {r['unit']}"} for r in rows],
            "says": "; ".join(f"{qty_str(r['to_plan_qty'])} {r['unit']} {r['item_name']}"
                              for r in rows if r["to_plan_qty"] > 0) or "Nothing to make in that period"}


async def material_needed(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    first = _day(sc, a.date_from, sc.now.date())
    last = _day(sc, a.date_to, first + timedelta(days=6))
    need = await sc.conn.fetch(
        "select material_entity_id, material_name, qty, unit from app.material_needed($1, $2, $3)",
        sc.seller_id, first, last)
    stock = {(str(r["material_entity_id"]), r["unit"]): r["qty"] for r in await sc.conn.fetch(
        "select material_entity_id, qty, unit from app.stock_on_hand($1)", sc.seller_id)}
    missing_recipe = await sc.conn.fetch(
        "select distinct i.name from orders o join order_lines ol on ol.order_id = o.id"
        " join items i on i.id = ol.item_id where o.status not in ('packed', 'shipped', 'delivered', 'cancelled')"
        " and not exists (select 1 from recipes r where r.item_id = i.id and r.effective_to is null)")
    rows = []
    for r in need:
        have = stock.get((str(r["material_entity_id"]), r["unit"]), Decimal(0))
        rows.append({"material": r["material_name"], "needed": f"{qty_str(r['qty'])} {r['unit']}",
                     "in_stock": f"{qty_str(have)} {r['unit']}",
                     "to_buy": f"{qty_str(max(r['qty'] - have, Decimal(0)))} {r['unit']}"})
        sc.touch(r["material_entity_id"])
    out: dict[str, Any] = {"from": _label(sc, first), "to": _label(sc, last), "materials": rows}
    if missing_recipe:
        out["no_recipe_yet"] = [r["name"] for r in missing_recipe]
        out["note"] = "These products have no recipe saved, so their materials are not counted."
    return out


async def stock_on_hand(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    rows = await sc.conn.fetch("select material_name, qty, unit from app.stock_on_hand($1)", sc.seller_id)
    today = sc.now.date()
    need = (await material_needed(sc, ComputeArgs(kind="material_needed", date_from=today.isoformat(),
                                                  date_to=(today + timedelta(days=1)).isoformat())))["materials"]
    return {"materials": [{"material": r["material_name"], "in_stock": f"{qty_str(r['qty'])} {r['unit']}"} for r in rows],
            # What today's and tomorrow's orders need that is not on hand: to buy first.
            "short": [m for m in need if not m["to_buy"].startswith("0 ")]}


async def _sales(sc: SellerCtx, first: date, last: date) -> dict[str, Any]:
    c = sc.conn
    lo, hi = _bounds(sc, first, last)
    head = await c.fetchrow(
        "select count(*) as orders, coalesce(sum(total_inr), 0) as revenue, count(distinct customer_entity_id) as customers"
        " from orders where status <> 'cancelled' and placed_at >= $1 and placed_at < $2", lo, hi)
    cash = await c.fetch(
        "select direction, coalesce(category, 'other') as category, sum(amount_inr) as amount from ledger_live"
        " where occurred_at >= $1 and occurred_at < $2 group by 1, 2 order by 3 desc", lo, hi)
    top_items = await c.fetch(
        "select ol.description, sum(ol.qty) as qty, sum(ol.line_total_inr) as value from order_lines ol"
        " join orders o on o.id = ol.order_id where o.status <> 'cancelled' and o.placed_at >= $1 and o.placed_at < $2"
        " group by 1 order by 3 desc limit 5", lo, hi)
    top_customers = await c.fetch(
        "select e.name, count(*) as orders, sum(o.total_inr) as value from orders o"
        " join entities e on e.id = o.customer_entity_id where o.status <> 'cancelled' and o.placed_at >= $1"
        " and o.placed_at < $2 group by 1 order by 3 desc limit 5", lo, hi)
    money_in = sum((r["amount"] for r in cash if r["direction"] == "in"), Decimal(0))
    money_out = sum((r["amount"] for r in cash if r["direction"] == "out"), Decimal(0))
    return {
        "from": _label(sc, first), "to": _label(sc, last), "orders": head["orders"], "customers": head["customers"],
        "order_value_inr": head["revenue"], "money_received_inr": money_in, "money_paid_out_inr": money_out,
        "paid_out_by_category": {r["category"]: r["amount"] for r in cash if r["direction"] == "out"},
        "top_products": [{"product": r["description"], "qty": qty_str(r["qty"]), "value_inr": r["value"]} for r in top_items],
        "top_customers": [{"name": r["name"], "orders": r["orders"], "value_inr": r["value"]} for r in top_customers],
    }


async def sales_summary(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    first = _day(sc, a.date_from, sc.now.date().replace(day=1))
    last = _day(sc, a.date_to, sc.now.date())
    return await _sales(sc, first, last)


async def sales_compare(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    if not (a.date_from and a.date_to and a.compare_from and a.compare_to):
        raise ToolProblem("invalid", "sales_compare needs date_from, date_to, compare_from and compare_to.")
    one = await _sales(sc, _day(sc, a.date_from, sc.now.date()), _day(sc, a.date_to, sc.now.date()))
    two = await _sales(sc, _day(sc, a.compare_from, sc.now.date()), _day(sc, a.compare_to, sc.now.date()))
    change = None
    if two["order_value_inr"]:
        change = round(float((one["order_value_inr"] - two["order_value_inr"]) / two["order_value_inr"] * 100), 1)
    return {"period": one, "compared_with": two, "order_value_change_percent": change}


async def reorder_due(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    """Customers with at least two orders whose usual gap has passed since their last one."""
    rows = await sc.conn.fetch(
        "select e.id, e.name, count(*) as orders, max(o.placed_at) as last_at, min(o.placed_at) as first_at,"
        " (select (select string_agg(rtrim(rtrim(ol.qty::text, '0'), '.') || ' x ' || ol.description, ', '"
        "            order by ol.id) from order_lines ol where ol.order_id = lo.id)"
        "   from orders lo where lo.customer_entity_id = e.id and lo.status <> 'cancelled'"
        "   order by lo.placed_at desc limit 1) as last_lines"
        " from orders o join entities e on e.id = o.customer_entity_id where o.status <> 'cancelled'"
        " group by e.id, e.name having count(*) >= 2")
    due = []
    for r in rows:
        gap = (r["last_at"] - r["first_at"]) / (r["orders"] - 1)
        if gap < timedelta(days=2):
            continue
        expected = r["last_at"] + gap
        if expected <= sc.now + timedelta(days=2):
            due.append({"name": r["name"], "orders_so_far": r["orders"], "usual_gap_days": round(gap.days + gap.seconds / 86400),
                        "last_order": f"{r['last_at'].astimezone(sc.now.tzinfo):%d %b}", "usually_takes": r["last_lines"],
                        "days_overdue": max((sc.now - expected).days, 0)})
            sc.touch(r["id"])
    due.sort(key=lambda x: -x["days_overdue"])
    return {"count": len(due), "customers": due,
            "says": ", ".join(x["name"] for x in due) + " may be due to reorder" if due else "Nobody is due to reorder yet"}


async def payments(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    """Money in and out, entry by entry. Entries that were corrected or removed are left out."""
    first = _day(sc, a.date_from, sc.now.date() - timedelta(days=30))
    last = _day(sc, a.date_to, sc.now.date())
    lo, hi = _bounds(sc, first, last)
    person, note = None, None
    if a.person:
        person, note = await pick_entity(sc, a.person, exclude=(*NOT_A_PARTY, "business"), what="person",
                                         prefer_pending=True)
        sc.touch(person["id"])
    rows = await sc.conn.fetch(
        "select l.id, l.direction, l.amount_inr, l.category, l.method, l.note, l.occurred_at, e.name as who, o.order_no"
        " from ledger_live l left join entities e on e.id = l.counterparty_entity_id"
        " left join orders o on o.id = l.order_id"
        " where l.occurred_at >= $1 and l.occurred_at < $2 and ($3::uuid is null or l.counterparty_entity_id = $3)"
        " order by l.occurred_at desc, l.created_at desc limit 40", lo, hi, person["id"] if person else None)
    out: dict[str, Any] = {
        "from": _label(sc, first), "to": _label(sc, last), "count": len(rows),
        "received_inr": sum((r["amount_inr"] for r in rows if r["direction"] == "in"), Decimal(0)),
        "paid_out_inr": sum((r["amount_inr"] for r in rows if r["direction"] == "out"), Decimal(0)),
        "entries": [{
            "id": sid(r["id"]), "when": f"{r['occurred_at'].astimezone(sc.now.tzinfo):%d %b}",
            "what": "received" if r["direction"] == "in" else "paid out", "amount_inr": r["amount_inr"],
            "with": r["who"], "for": r["category"], "by": r["method"],
            "order": f"#{r['order_no']}" if r["order_no"] else None, "note": r["note"]} for r in rows],
    }
    if person:
        out["person"] = person["name"]
    if note:
        out["note"] = note
    return out


async def products(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    from .files_tools import file_path

    rows = await sc.conn.fetch(
        "select i.entity_id, i.name, i.unit, i.active, i.attributes, e.aliases, app.price_at(i.id) as price_inr,"
        " i.image_file_id as picture, i.photos, i.description,"
        " (select coalesce(sum(ol.qty), 0) from order_lines ol join orders o on o.id = ol.order_id"
        "   where ol.item_id = i.id and o.status <> 'cancelled' and o.placed_at > now() - interval '30 days') as sold"
        " from items i join entities e on e.id = i.entity_id where e.status = 'active' order by i.active desc, i.name")
    without = [r["name"] for r in rows if r["active"] and not r["picture"]]
    from .page_tools import availability
    avail = await availability(sc)
    sold_out, limits = set(avail.get("sold_out") or []), avail.get("items") or {}

    def today_of(entity_id: Any) -> dict[str, Any] | None:
        """What a customer sees for this product today, as a state the screen colours."""
        key, lim = str(entity_id), limits.get(str(entity_id)) or {}
        if key in sold_out:
            return {"state": "out"}
        if lim.get("lead_days"):
            return {"state": "notice", "days": lim["lead_days"]}
        if lim.get("full_today"):
            return {"state": "full", "next": lim.get("next_free_text")}
        if lim and lim.get("capacity") is not None:
            return {"state": "left", "left": f"{qty_str(lim['left_today'])} {lim['unit']}", "of": f"{qty_str(lim['capacity'])} {lim['unit']}"}
        return None

    out: dict[str, Any] = {"count": len(rows), "products": [
        {"id": sid(r["entity_id"]), "name": r["name"], "unit": r["unit"], "price_inr": r["price_inr"],
         "active": r["active"], "also_called": list(r["aliases"] or [])[:4],
         "sold_last_30_days": f"{qty_str(r['sold'])} {r['unit']}" if r["sold"] else None,
         "has_picture": bool(r["picture"]), "pictures": len(r["photos"] or []) or (1 if r["picture"] else 0),
         "description": r["description"], "today": today_of(r["entity_id"]) if r["active"] else None} for r in rows],
        # The screen shows the pictures; the model only learns whether there is one.
        "_display": {"images": {sid(r["entity_id"]): file_path(sc, r["picture"]) for r in rows if r["picture"]},
                     # Every picture, cover first, with its id so the Edit form can take one off or make it the cover.
                     "photos": {sid(r["entity_id"]): [{"id": str(p), "url": file_path(sc, p)} for p in (r["photos"] or [])]
                                for r in rows if r["photos"]},
                     # What the Edit form starts from: every other name, and the limits and GST details.
                     "details": {sid(r["entity_id"]): {
                         "also_called": list(r["aliases"] or []), "description": r["description"] or "",
                         **{k: (r["attributes"] or {}).get(k) for k in ("daily_capacity", "lead_days", "hsn", "gst_rate")}}
                         for r in rows}}}
    if without and len(without) < len(rows):
        out["note"] = (f"{len(without)} product(s) have no picture yet for the catalogue: {', '.join(without[:5])}."
                       " The owner can send a photo and say which product it is.")
    return out


async def people(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    rows = await sc.conn.fetch(
        "select e.id, e.name, e.kind, e.phone, e.attributes->>'role' as role, coalesce(p.pending_inr, 0) as pending_inr,"
        " (select count(*) from orders o where o.customer_entity_id = e.id and o.status <> 'cancelled') as orders,"
        " (select max(o.placed_at) from orders o where o.customer_entity_id = e.id and o.status <> 'cancelled') as last_at"
        " from entities e left join pending_by_person p on p.entity_id = e.id"
        " where e.status = 'active' and e.kind not in ('item', 'material', 'batch', 'business', 'place')"
        " order by coalesce(p.pending_inr, 0) desc, e.name limit 300")
    tz = sc.now.tzinfo
    missing = await missing_details(sc, [r["id"] for r in rows])       # by the business's own lists
    return {"count": len(rows), "people": [
        {"id": sid(r["id"]), "name": r["name"], "role": r["role"] or r["kind"], "phone": r["phone"],
         "pending_inr": r["pending_inr"], "orders": r["orders"],
         "last_order": f"{r['last_at'].astimezone(tz):%d %b}" if r["last_at"] else None,
         "still_needed": missing.get(str(r["id"])) or []} for r in rows]}


async def reminders(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    rows = await sc.conn.fetch(
        "select cm.id, cm.kind, cm.title, cm.details, cm.recurrence, cm.rests_on, coalesce(cm.remind_at, cm.due_at) as at,"
        " e.name as about from commitments cm left join entities e on e.id = cm.about_entity_id"
        " where cm.status in ('open', 'snoozed') order by coalesce(cm.remind_at, cm.due_at) nulls last limit 100")
    tz = sc.now.tzinfo
    return {"count": len(rows), "reminders": [
        {"id": sid(r["id"]), "kind": r["kind"], "title": r["title"], "details": r["details"], "about": r["about"],
         "when": human(r["at"].astimezone(tz), sc.now) if r["at"] else None,
         "overdue": bool(r["at"] and r["at"] < sc.now), "repeats": bool(r["recurrence"]),
         "rests_on": r["rests_on"]} for r in rows]}


async def money_summary(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    """Where the money went, the way an owner asks it: today, this week, this month. Every figure is
    a sum over the live ledger; nothing here is estimated."""
    today = sc.now.date()
    spans = {"today": (today, today), "this_week": (today - timedelta(days=today.weekday()), today),
             "this_month": (today.replace(day=1), today)}
    out: dict[str, Any] = {"as_of": f"{sc.now:%d %b %Y}"}
    for name, (first, last) in spans.items():
        lo, hi = _bounds(sc, first, last)
        rows = await sc.conn.fetch(
            "select direction, coalesce(method, 'other') as method, coalesce(category, 'other') as head,"
            " sum(amount_inr) as total, count(*) as n from ledger_live"
            " where occurred_at >= $1 and occurred_at < $2 group by 1, 2, 3", lo, hi)
        came = sum((r["total"] for r in rows if r["direction"] == "in"), Decimal(0))
        went = sum((r["total"] for r in rows if r["direction"] == "out"), Decimal(0))
        by_method: dict[str, Decimal] = {}
        by_head: dict[str, Decimal] = {}
        for r in rows:
            if r["direction"] == "in":
                by_method[r["method"]] = by_method.get(r["method"], Decimal(0)) + r["total"]
            else:
                by_head[r["head"]] = by_head.get(r["head"], Decimal(0)) + r["total"]
        out[name] = {
            "from": first.isoformat(), "to": last.isoformat(), "in_inr": came, "out_inr": went, "left_inr": came - went,
            "entries": sum(r["n"] for r in rows),
            "in_by_method": dict(sorted(by_method.items(), key=lambda kv: -kv[1])),
            "out_by_head": dict(sorted(by_head.items(), key=lambda kv: -kv[1])),
        }
    owed = await pending(sc, ComputeArgs(kind="pending"))
    out["customers_owe_inr"] = owed["total_pending_inr"]
    out["customers_owing"] = len(owed["by_person"])
    out["note"] = ("left = money in minus money out in that period, from recorded entries only; what customers "
                   "owe is separate and not yet money in.")
    return out


async def shared(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    from .view_tools import shared_links        # the views live with their own tools
    return await shared_links(sc)


HANDLERS = {
    "order_total": order_total, "pending": pending, "orders": list_orders, "today_plan": today_plan,
    "week_plan": week_plan, "material_needed": material_needed, "stock_on_hand": stock_on_hand,
    "sales_summary": sales_summary, "sales_compare": sales_compare, "reorder_due": reorder_due,
    "payments": payments, "products": products, "people": people, "reminders": reminders, "shared": shared,
    "money_summary": money_summary,
}


@tool(
    "compute", model=ComputeArgs, kind="read",
    description="""Every number and list comes from here, never from your own arithmetic: price a set
    of lines, who owes how much, which orders are open or due, today's plan, what to make this week,
    raw material to buy, stock, sales for a period, two periods compared, and who is due to reorder.
    Pick the kind and fill only the fields it needs.""",
)
async def compute(sc: SellerCtx, a: ComputeArgs) -> dict[str, Any]:
    return {"status": "ok", "kind": a.kind, **await HANDLERS[a.kind](sc, a)}


# Named conveniences for third-party assistants. Same code, friendlier names.


class TodayPlanArgs(BaseModel):
    day: str | None = Field(None, description="Which day. Default today.")


@tool("get_today_plan", model=TodayPlanArgs, kind="read", scope="convenience",
      description="What is due today: orders to deliver, things to make, reminders, and money pending.")
async def get_today_plan(sc: SellerCtx, a: TodayPlanArgs) -> dict[str, Any]:
    return {"status": "ok", **await today_plan(sc, ComputeArgs(kind="today_plan", day=a.day))}


class NoArgs(BaseModel):
    pass


@tool("reorder_due", model=NoArgs, kind="read", scope="convenience",
      description="Customers who usually reorder and are due now, with what they usually take.")
async def reorder_due_tool(sc: SellerCtx, a: NoArgs) -> dict[str, Any]:
    return {"status": "ok", **await reorder_due(sc, ComputeArgs(kind="reorder_due"))}


class SalesCompareArgs(BaseModel):
    date_from: str
    date_to: str
    compare_from: str
    compare_to: str


@tool("sales_compare", model=SalesCompareArgs, kind="read", scope="convenience",
      description="Compare orders, revenue and money received between two periods, e.g. this Diwali and last.")
async def sales_compare_tool(sc: SellerCtx, a: SalesCompareArgs) -> dict[str, Any]:
    return {"status": "ok", **await sales_compare(sc, ComputeArgs(kind="sales_compare", **a.model_dump()))}


# ---------------------------------------------------------------------------
# calculate: sums the owner asks for that are not about saved records
# ---------------------------------------------------------------------------

_CALC_HELP = ("Only numbers, + - * / ( ) and round, min, max, abs, ceil, floor can be used. Write numbers "
              "without commas or units, for example 2.5 * 180 + 450.")


def _calc(node: ast.AST, depth: int = 0) -> Decimal:
    """Walk a parsed expression. Nothing is ever executed: only arithmetic nodes are accepted."""
    if depth > 40:
        raise ToolProblem("invalid", "That sum is nested too deeply.")
    if isinstance(node, ast.Expression):
        return _calc(node.body, depth + 1)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return Decimal(str(node.value))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = _calc(node.operand, depth + 1)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        a, b = _calc(node.left, depth + 1), _calc(node.right, depth + 1)
        if isinstance(node.op, ast.Add):
            return a + b
        if isinstance(node.op, ast.Sub):
            return a - b
        if isinstance(node.op, ast.Mult):
            return a * b
        if isinstance(node.op, ast.Div):
            if b == 0:
                raise ToolProblem("invalid", "That sum divides by zero.")
            return a / b
        if isinstance(node.op, ast.Pow):
            if b != b.to_integral_value() or not 0 <= b <= 6:
                raise ToolProblem("invalid", "A power must be a whole number from 0 to 6.")
            return a ** int(b)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        args = [_calc(x, depth + 1) for x in node.args]
        name = node.func.id
        if name in ("min", "max") and args:
            return min(args) if name == "min" else max(args)
        if name == "abs" and len(args) == 1:
            return abs(args[0])
        if name == "ceil" and len(args) == 1:
            return Decimal(math.ceil(args[0]))
        if name == "floor" and len(args) == 1:
            return Decimal(math.floor(args[0]))
        if name == "round" and len(args) in (1, 2):
            places = int(args[1]) if len(args) == 2 else 0
            if 0 <= places <= 6:
                return args[0].quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    raise ToolProblem("invalid", _CALC_HELP)


def evaluate(expression: str) -> tuple[str, Decimal]:
    """A plain arithmetic expression to (the cleaned expression, its value rounded to paise)."""
    text = expression.replace("₹", "").replace("×", "*").replace("÷", "/").replace("^", "**")
    text = re.sub(r"(?<=[\d)])\s*[xX]\s*(?=[\d(])", " * ", text).strip()
    if not text:
        raise ToolProblem("invalid", _CALC_HELP)
    if "%" in text:
        raise ToolProblem("invalid", "Write a percentage out in full: 18% of 450 is 450 * 18 / 100.")
    try:
        tree = ast.parse(text, mode="eval")
    except (SyntaxError, ValueError) as e:
        raise ToolProblem("invalid", _CALC_HELP) from e
    if isinstance(tree.body, ast.Tuple):
        raise ToolProblem("invalid", "Write numbers without commas: 1200, not 1,200.")
    try:
        value = _calc(tree)
        if not value.is_finite() or abs(value) >= Decimal("1e13"):
            raise ToolProblem("invalid", "That result is too large to be a real amount.")
        return text, value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except ArithmeticError as e:
        raise ToolProblem("invalid", "That sum could not be worked out.") from e


class CalculateArgs(BaseModel):
    expression: str = Field(max_length=300, description=(
        "Plain arithmetic with numbers only: + - * / ( ), and round(x), min(a, b), max(a, b), ceil(x), "
        "floor(x). No commas or units inside numbers. A percentage is written out: 18% of 450 is "
        "450 * 18 / 100. Example: 2.5 * 180 + 450"))
    what: str | None = Field(None, max_length=120, description=(
        "A few words on what is being worked out, e.g. cloth plus stitching charge."))


@tool(
    "calculate", model=CalculateArgs, kind="read",
    description="""Work out any sum the owner asks for that is not a total of saved records: cost of
    material at a rate, a discount, a share, profit on a piece, a month's wages, an instalment. Always
    use it instead of doing arithmetic yourself, then say the result it returns. For totals of saved
    orders, pending money or sales, use compute.""",
)
async def calculate(sc: SellerCtx, a: CalculateArgs) -> dict[str, Any]:
    text, value = evaluate(a.expression)
    label = f"{a.what.strip()}: " if a.what and a.what.strip() else ""
    whole = value == value.to_integral_value()
    return {"status": "ok", "expression": text, "value": int(value) if whole else float(value),
            "value_inr": inr(value), "says": f"{label}{text} = {qty_str(value)}"}
