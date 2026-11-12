"""The festival fortnight, on one screen: what last year's festival week was, what the shop can make in
a week now, who bought then and has gone quiet, and when to open pre-orders.

Everything is from the records; nothing is forecast. A business with no history yet is told so.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from ..registry import SellerCtx, ToolProblem, tool
from ..timeparse import FESTIVALS, WhenError, _FESTIVAL_NAMES, _festival_date, upcoming_festivals
from ..util import fold, inr, jsonable, qty_str

WEEK = 7                 # the festival "week": the seven days up to and including the day
PREORDER_LEAD = 14       # pre-orders are worth opening two weeks ahead


def festival_key(text: str | None, today: date) -> tuple[str, date]:
    if text:
        wanted = fold(text)
        for key, name in _FESTIVAL_NAMES.items():
            if fold(name) in wanted or wanted in fold(name) or wanted.replace(" ", "_") == key:
                try:
                    return key, _festival_date(key, None, today)
                except WhenError as e:
                    raise ToolProblem("invalid", str(e)) from e
        raise ToolProblem("not_found", f"I do not know the festival '{text}'. Known: " + ", ".join(_FESTIVAL_NAMES.values()) + ".")
    for name, day in upcoming_festivals(today, days=120):
        key = next(k for k, n in _FESTIVAL_NAMES.items() if n == name)
        return key, day
    raise ToolProblem("not_found", "No festival in the next four months in my calendar.")


class FestivalArgs(BaseModel):
    festival: str | None = Field(None, description="Which festival, in the owner's words. Empty for the next one.")


@tool("festival_plan", model=FestivalArgs, kind="read",
      description="""The plan for a festival fortnight: last year's festival week from the records (orders, kilos by
      product, takings), how much the shop can make in a week now, last year's festival buyers who have gone quiet, and
      when to open pre-orders. Use it when the owner asks how to prepare for a festival. Forecasts nothing.""")
async def festival_plan(sc: SellerCtx, a: FestivalArgs) -> dict[str, Any]:
    c = sc.conn
    tz = sc.now.tzinfo
    today = sc.now.date()
    key, day = festival_key(a.festival, today)
    name = _FESTIVAL_NAMES[key]
    last = FESTIVALS[key].get(day.year - 1)
    out: dict[str, Any] = {"status": "ok", "festival": name, "date": day.isoformat(), "days_left": (day - today).days,
                           "preorders_from": max(today, day - timedelta(days=PREORDER_LEAD)).isoformat()}

    if last is not None:
        lo = datetime.combine(last - timedelta(days=WEEK - 1), time(0, 0), tz)
        hi = datetime.combine(last + timedelta(days=1), time(0, 0), tz)
        lines = await c.fetch(
            "select coalesce(i.name, ol.description) as name, ol.unit, sum(ol.qty) as qty, count(distinct o.id) as orders"
            " from orders o join order_lines ol on ol.order_id = o.id left join items i on i.id = ol.item_id"
            " where o.status <> 'cancelled' and coalesce(o.due_at, o.placed_at) >= $1 and coalesce(o.due_at, o.placed_at) < $2"
            " group by 1, 2 order by sum(ol.qty) desc", lo, hi)
        head = await c.fetchrow(
            "select count(*) as orders, coalesce(sum(total_inr), 0) as value, count(distinct customer_entity_id) as customers"
            " from orders where status <> 'cancelled' and coalesce(due_at, placed_at) >= $1 and coalesce(due_at, placed_at) < $2",
            lo, hi)
        # A usual week, for comparison: the eight weeks before last year's festival week.
        usual = await c.fetchval(
            "select count(*) / 8.0 from orders where status <> 'cancelled' and coalesce(due_at, placed_at) >= $1"
            " and coalesce(due_at, placed_at) < $2", lo - timedelta(days=56), lo)
        buyers = await c.fetch(
            "select distinct e.id, e.name, (select max(o2.placed_at) from orders o2 where o2.customer_entity_id = e.id) as last_at"
            " from orders o join entities e on e.id = o.customer_entity_id where o.status <> 'cancelled'"
            " and coalesce(o.due_at, o.placed_at) >= $1 and coalesce(o.due_at, o.placed_at) < $2", lo, hi)
        quiet = [b["name"] for b in buyers if b["last_at"] is None or sc.now - b["last_at"] > timedelta(days=30)]
        out["last_year"] = {
            "date": last.isoformat(), "orders": head["orders"], "value_inr": head["value"], "customers": head["customers"],
            "times_a_usual_week": round(float(head["orders"]) / float(usual), 1) if usual else None,
            "products": [{"name": r["name"], "qty": f"{qty_str(r['qty'])} {r['unit']}", "qty_n": r["qty"], "unit": r["unit"],
                          "orders": r["orders"]} for r in lines],
        }
        out["tell"] = {"quiet_buyers": quiet[:20], "count": len(quiet), "all_buyers": len(buyers)}

    # What the shop can make in a festival week now, product by product, from the owner's own daily limits.
    items = await c.fetch(
        "select i.name, i.unit, nullif(i.attributes->>'daily_capacity', '')::numeric as per_day,"
        " nullif(i.attributes->>'lead_days', '')::int as lead"
        " from items i join entities e on e.id = i.entity_id where i.active and e.status = 'active' order by i.name")
    sold = {fold(p["name"]): p for p in (out.get("last_year") or {}).get("products", [])}
    can: list[dict[str, Any]] = []
    for r in items:
        before = sold.get(fold(r["name"]))
        row: dict[str, Any] = {"name": r["name"], "unit": r["unit"],
                               "per_day": qty_str(r["per_day"]) if r["per_day"] is not None else None,
                               "per_week": f"{qty_str(r['per_day'] * WEEK)} {r['unit']}" if r["per_day"] is not None else None,
                               "lead_days": r["lead"], "last_year": before["qty"] if before else None}
        if before and r["per_day"] is not None and Decimal(str(before["qty_n"])) > r["per_day"] * WEEK:
            row["short"] = True               # last year's festival week was more than a week of the limit now
        can.append(row)
    out["products"] = can
    out["has_history"] = bool((out.get("last_year") or {}).get("orders"))
    ly = out.get("last_year") or {}
    says = [f"{name} is in {out['days_left']} days ({day:%a %d %b})."]
    if out["has_history"]:
        says.append(f"Last year's {name} week: {ly['orders']} orders, {inr(ly['value_inr'])}"
                    + (f", {ly['times_a_usual_week']} times a usual week" if ly.get("times_a_usual_week") else "") + ".")
        short = [x["name"] for x in can if x.get("short")]
        if short:
            says.append("At today's daily limits, a week is less than last year's festival week for: " + ", ".join(short) + ".")
        if out["tell"]["count"]:
            says.append(f"{out['tell']['count']} of last year's festival buyers have not ordered for a month.")
    else:
        says.append("There is no record of last year's festival week, so this plan has only today's limits.")
    out["says"] = " ".join(says)
    return jsonable(out)
