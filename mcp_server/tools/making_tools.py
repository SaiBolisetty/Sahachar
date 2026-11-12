"""What to make today, by product: the owner's question is "how much avakaya", not "which order".

making_board  reads it: today's open orders (and older ones still open), grouped by product, each
              with the orders it serves and whether that part is made.
mark_made     the owner says a product is made. Every open order with it notes it; an order whose
              every product is made becomes ready (packed), and a message for each such customer
              comes back, in the language they ordered in, for the owner to send with one tap.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import timedelta
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from ..policy import FAMILY, Plan, applier, planner, submit
from ..registry import SellerCtx, ToolProblem, tool
from ..timeparse import human
from ..util import jsonable, qty_str
from .commerce_tools import UpdateOrderArgs, plan_update_order, resolve_item
from .compute_tools import _bounds, _day, _label
from .memory_tools import conf

TO_MAKE = ("received", "confirmed", "in_production")
FAMILY["mark_made"] = "orders"


async def _open_lines(sc: SellerCtx, until: Any) -> list[Any]:
    """Lines of orders still to be made, due before `until` or with no date."""
    return await sc.conn.fetch(
        "select o.id as order_id, o.order_no, o.status, o.due_at, coalesce(o.attributes, '{}'::jsonb) as attributes,"
        " c.name as customer, ol.item_id, i.entity_id, coalesce(i.name, ol.description) as name, ol.qty, ol.unit"
        " from orders o join order_lines ol on ol.order_id = o.id"
        " left join items i on i.id = ol.item_id left join entities c on c.id = o.customer_entity_id"
        " where o.status = any($1::text[]) and (o.due_at < $2 or o.due_at is null)"
        " order by o.due_at nulls last, o.order_no, ol.id", list(TO_MAKE), until)


def _made(row: Any) -> bool:
    return str(row["item_id"]) in {str(x) for x in (row["attributes"].get("made") or [])}


class BoardArgs(BaseModel):
    day: str | None = Field(None, description="The day, in the owner's words or a date. Default today.")


@tool("making_board", model=BoardArgs, kind="read",
      description="""What to make today by product: how much of each, for which orders, and what is already made.
      Use it when the owner asks what to make or how much of something is needed today.""")
async def making_board(sc: SellerCtx, a: BoardArgs) -> dict[str, Any]:
    day = _day(sc, a.day, sc.now.date())
    lo, hi = _bounds(sc, day, day)
    rows = await _open_lines(sc, hi)
    products: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
    for r in rows:
        key = str(r["item_id"] or r["name"])
        p = products.setdefault(key, {"name": r["name"], "unit": r["unit"], "qty": Decimal(0), "made_qty": Decimal(0), "orders": []})
        made = _made(r)
        p["qty"] += Decimal(str(r["qty"]))
        if made:
            p["made_qty"] += Decimal(str(r["qty"]))
        p["orders"].append({
            "order": f"#{r['order_no']}", "customer": r["customer"], "qty": f"{qty_str(r['qty'])} {r['unit']}",
            "due": human(r["due_at"].astimezone(sc.now.tzinfo), sc.now) if r["due_at"] else None,
            "late": bool(r["due_at"] and r["due_at"] < lo), "made": made,
            "fulfilment": r["attributes"].get("fulfilment") or "pickup"})
    tomorrow = await _open_lines(sc, hi + timedelta(days=1))
    later: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
    for r in tomorrow:
        if r["due_at"] is None or r["due_at"] < hi:
            continue
        p = later.setdefault(str(r["item_id"] or r["name"]), {"name": r["name"], "unit": r["unit"], "qty": Decimal(0), "orders": 0})
        p["qty"] += Decimal(str(r["qty"]))
        p["orders"] += 1
    out = [{"name": p["name"], "qty": f"{qty_str(p['qty'])} {p['unit']}", "orders": p["orders"],
            "made": p["made_qty"] >= p["qty"], "left": f"{qty_str(p['qty'] - p['made_qty'])} {p['unit']}"}
           for p in products.values()]
    out.sort(key=lambda p: (p["made"], -len(p["orders"])))
    return {"status": "ok", "day": _label(sc, day), "products": jsonable(out),
            "tomorrow": [{"name": p["name"], "qty": f"{qty_str(p['qty'])} {p['unit']}", "orders": p["orders"]} for p in later.values()]}


class MarkMadeArgs(BaseModel):
    product: str = Field(description="The product that is made, as the owner said it.")
    day: str | None = Field(None, description="Whose orders: the day they are due. Default today.")
    confidence: float = conf()


@planner("mark_made", MarkMadeArgs)
async def plan_mark_made(sc: SellerCtx, a: MarkMadeArgs) -> Plan:
    item = await resolve_item(sc, a.product)
    day = _day(sc, a.day, sc.now.date())
    _, hi = _bounds(sc, day, day)
    rows = await _open_lines(sc, hi)
    by_order: "OrderedDict[str, list[Any]]" = OrderedDict()
    for r in rows:
        by_order.setdefault(str(r["order_id"]), []).append(r)
    orders = []
    for order_id, lines in by_order.items():
        mine = [r for r in lines if r["item_id"] == item["item_id"] and not _made(r)]
        if not mine:
            continue
        rest = [r for r in lines if r["item_id"] != item["item_id"] and r["item_id"] is not None and not _made(r)]
        orders.append({"id": order_id, "order_no": mine[0]["order_no"], "customer": mine[0]["customer"],
                       "qty": str(sum((Decimal(str(r["qty"])) for r in mine), Decimal(0))), "unit": mine[0]["unit"],
                       "status": mine[0]["status"], "complete": not rest})
    if not orders:
        raise ToolProblem("not_found", f"No open order needs {item['name']} by {_label(sc, day)}. Nothing to mark.")
    total = sum((Decimal(x["qty"]) for x in orders), Decimal(0))
    ready = [x for x in orders if x["complete"]]
    summary = (f"Made {qty_str(total)} {orders[0]['unit']} {item['name']} for " + ", ".join(
        f"#{x['order_no']}" + (f" {x['customer']}" if x["customer"] else "") for x in orders)
        + (f"; ready: " + ", ".join(f"#{x['order_no']}" for x in ready) if ready else ""))
    return Plan("mark_made", "low", summary, {"item_id": str(item["item_id"]), "name": item["name"], "orders": orders,
                                              "total": str(total)}, [])


@applier("mark_made")
async def apply_mark_made(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    from ..policy import APPLIERS
    c = sc.conn
    ready, shares = [], []
    for o in d["orders"]:
        await c.execute(
            "update orders set attributes = jsonb_set(coalesce(attributes, '{}'::jsonb), '{made}',"
            " coalesce(attributes->'made', '[]'::jsonb) || to_jsonb($2::text)) where id = $1::uuid", o["id"], d["item_id"])
        target = "packed" if o["complete"] else ("in_production" if o["status"] in ("received", "confirmed") else None)
        if target is None:
            continue
        moved = await APPLIERS["update_order"](sc, (await plan_update_order(sc, UpdateOrderArgs(
            order=f"#{o['order_no']}", status=target, confidence=1.0))).data)
        if target == "packed":
            ready.append(f"#{o['order_no']}")
            share = moved.get("share") or await customer_message(sc, o["id"], "packed")
            if share:
                shares.append(share)
    out: dict[str, Any] = {"made": {"product": d["name"], "qty": d["total"], "orders": [f"#{o['order_no']}" for o in d["orders"]]},
                           "ready": ready}
    if shares:
        out["share"], out["shares"] = shares[0], shares
        out["says"] = f"{len(shares)} customer message(s) ready to send: " + ", ".join(s["to"] or s["order"] for s in shares) + "."
    return out


async def customer_message(sc: SellerCtx, order_id: Any, status: str) -> dict[str, Any] | None:
    """For an order not placed on the shop page: the same short message, to a customer whose number is known."""
    from .page_tools import status_text
    from .customer_tools import phone_digits
    from ..sharing import whatsapp_link
    o = await sc.conn.fetchrow(
        "select o.order_no, o.attributes, c.name, c.phone from orders o left join entities c on c.id = o.customer_entity_id"
        " where o.id = $1::uuid", order_id)
    digits = phone_digits(o["phone"]) if o else None
    if not digits:
        return None
    text = status_text(sc, o["name"], o["order_no"], status, (o["attributes"] or {}).get("fulfilment"), None,
                       (o["attributes"] or {}).get("lang"))
    return {"kind": "message", "to": o["name"], "phone": digits, "text": text, "link": whatsapp_link(digits, text),
            "order": f"#{o['order_no']}", "status": status}


@tool("mark_made", model=MarkMadeArgs, kind="write",
      description="""The owner made a product ("avakaya ayipoyindi", "magaya ready"). Marks it made on every open
      order due by that day; an order whose products are all made becomes ready, and a message for each of those
      customers comes back for the owner to send. Offer to send them.""")
async def mark_made(sc: SellerCtx, a: MarkMadeArgs) -> dict[str, Any]:
    return await submit(sc, await plan_mark_made(sc, a), a.confidence, a)
