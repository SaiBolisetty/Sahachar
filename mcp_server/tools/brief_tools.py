"""The morning brief: what the owner would want to know before the day starts, said first.

Code gathers it from the records, so every figure in it is theirs. The channel only puts it
into the owner's language. Three operations tools, used by the scheduler:

  brief_due     whose brief is due now (their local morning, once a day, unless they said stop)
  brief_build   the facts for one business, as plain lines
  brief_record  log what was sent (or that there was nothing to say today)
"""
from __future__ import annotations

import re
from datetime import datetime, time as dtime, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from ..memory import add_usage
from ..registry import Identity, SellerCtx, tool
from ..util import inr, qty_str
from .compute_tools import ComputeArgs, _sales, pending, reorder_due, today_plan

OFF_WORDS = {"off", "no", "false", "stop", "never", "none", "vaddu", "nahi", "0"}
WINDOW = timedelta(hours=4)        # a brief that could not go out by then is not sent late
QUIET_AFTER = timedelta(days=14)   # an owner who stopped using the assistant is left alone


class Nothing(BaseModel):
    pass


def brief_time(wish: Any, default_hour: int) -> dtime | None:
    """When this owner wants the brief. They set it by saying so: the assistant saves a fact
    `morning_brief` on the business with "off", "on" or a time such as "07:30" or "6 pm"."""
    if wish is None:
        return dtime(default_hour)
    text = str(wish).strip().lower()
    if text in OFF_WORDS:
        return None
    m = re.search(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?", text)
    if not m:
        return dtime(default_hour)
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3) == "pm" and hour < 12:
        hour += 12
    if m.group(3) == "am" and hour == 12:
        hour = 0
    return dtime(hour, minute) if hour < 24 and minute < 60 else dtime(default_hour)


def is_due(now: datetime, at: dtime | None, last_turn: datetime | None, last_brief: datetime | None) -> bool:
    if at is None or last_turn is None or now - last_turn > QUIET_AFTER:
        return False
    start = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
    if not start <= now < start + WINDOW:
        return False
    return last_brief is None or last_brief.astimezone(now.tzinfo).date() < now.date()


@tool("brief_due", model=Nothing, scope="ops", kind="read", needs_seller=False, log=False,
      description="Scheduler use: the businesses whose daily brief is due right now.")
async def brief_due(app: Any, identity: Identity, a: Nothing) -> dict[str, Any]:
    if not app.settings.morning_brief:
        return {"status": "ok", "sellers": []}
    async with app.db.admin_tx() as conn:
        rows = await conn.fetch(
            "select s.id, s.timezone,"
            " (select max(e.occurred_at) from events e where e.seller_id = s.id and e.kind = 'message_in') as last_turn,"
            " (select max(e.occurred_at) from events e where e.seller_id = s.id and e.kind = 'brief_sent') as last_brief,"
            " (select f.object_value from facts f where f.subject_entity_id = s.business_entity_id"
            "    and f.predicate = 'morning_brief' and f.valid_to is null order by f.valid_from desc limit 1) as wish"
            " from sellers s")
    due = []
    for r in rows:
        now = datetime.now(ZoneInfo(r["timezone"] or "Asia/Kolkata"))
        last_turn = r["last_turn"].astimezone(now.tzinfo) if r["last_turn"] else None
        if is_due(now, brief_time(r["wish"], app.settings.morning_brief_hour), last_turn, r["last_brief"]):
            due.append(str(r["id"]))
    return {"status": "ok", "sellers": due}


def listed(rows: list[Any], limit: int, say: Callable[[Any], str]) -> str:
    more = len(rows) - limit
    return "; ".join(say(r) for r in rows[:limit]) + (f"; and {more} more" if more > 0 else "")


@tool("brief_build", model=Nothing, scope="ops", kind="read", log=False,
      description="Scheduler use: today's facts for this business as plain lines, all from its records.")
async def brief_build(sc: SellerCtx, a: Nothing) -> dict[str, Any]:
    plan = await today_plan(sc, ComputeArgs(kind="today_plan"))
    owed = await pending(sc, ComputeArgs(kind="pending"))
    again = await reorder_due(sc, ComputeArgs(kind="reorder_due"))
    yesterday = sc.now.date() - timedelta(days=1)
    sales = await _sales(sc, yesterday, yesterday)

    lines: list[str] = []
    if plan["calendar"] != "open":
        note = f" ({plan['calendar_note']})" if plan["calendar_note"] else ""
        lines.append(f"The calendar marks today as {plan['calendar']}{note}.")
    if plan["orders_due"]:
        lines.append(f"Orders due today ({len(plan['orders_due'])}): " + listed(
            plan["orders_due"], 6, lambda o: f"{o['order']} {o['customer'] or 'no name'}: {o['what']}, " + (
                f"{inr(o['balance_inr'])} still to collect" if o["balance_inr"] else "fully paid")) + ".")
    if plan["orders_overdue"]:
        lines.append(f"Overdue orders ({len(plan['orders_overdue'])}): " + listed(
            plan["orders_overdue"], 4, lambda o: f"{o['order']} {o['customer'] or 'no name'}: {o['what']}, was due {o['due']}") + ".")
    if plan["to_make"]:
        lines.append("To make today: " + ", ".join(f"{m['qty']} {m['product']}" for m in plan["to_make"][:8]) + ".")
    if plan["reminders_and_tasks"]:
        lines.append(f"Reminders and tasks today ({len(plan['reminders_and_tasks'])}): " + listed(
            plan["reminders_and_tasks"], 6, lambda t: t["title"] + (f" ({t['when']})" if t["when"] else "")) + ".")
    if owed["people"]:
        lines.append(
            f"Money to collect: {inr(owed['total_pending_inr'])} from {owed['people']} "
            f"{'person' if owed['people'] == 1 else 'people'}: " + listed(
                owed["by_person"], 4, lambda p: f"{p['name']} {inr(p['pending_inr'])}" + (
                    f" since {p['oldest']}" if p["oldest"] else "")) + ".")
    if again["customers"]:
        lines.append("May be due to order again: " + listed(
            again["customers"], 3, lambda r: f"{r['name']} (last order {r['last_order']}, usually {r['usually_takes']})") + ".")
    if sales["orders"] or sales["money_received_inr"] or sales["money_paid_out_inr"]:
        lines.append(f"Yesterday: {sales['orders']} orders worth {inr(sales['order_value_inr'])}, "
                     f"{inr(sales['money_received_inr'])} received, {inr(sales['money_paid_out_inr'])} paid out.")
    from .page_tools import availability, page_stats
    page = await page_stats(sc)
    if page["waiting_orders"] or page["waiting_claims"]:
        parts = []
        if page["waiting_orders"]:
            parts.append(f"{page['waiting_orders']} order{'s' if page['waiting_orders'] != 1 else ''} from the shop page"
                         + (f" (the oldest {page['oldest_hours']} hours ago)" if page["oldest_hours"] else ""))
        if page["waiting_claims"]:
            parts.append(f"{page['waiting_claims']} payment{'s' if page['waiting_claims'] != 1 else ''} to check in your UPI app")
        lines.append("Waiting for your word: " + " and ".join(parts) + ".")
    if page["orders"]:
        lines.append(f"Shop page this week: {page['orders']} order{'s' if page['orders'] != 1 else ''} worth {inr(page['value_inr'])}"
                     + (f" ({', '.join(page['top_items'])})" if page["top_items"] else "")
                     + (f", opened {page['opens']} times" if page["opens"] else "") + ".")
    avail = await availability(sc)
    if avail["earliest"]:
        lines.append(f"The shop page is taking orders for {avail['earliest_text']}: {avail.get('reason_text') or 'today is ' + str(avail['reason'])}.")
    elif avail["no_day"]:
        lines.append("The shop page is not taking orders: every day for two weeks is closed or full.")
    if avail["sold_out_names"]:
        lines.append("Shown as sold out on the page (stock below one batch): " + ", ".join(avail["sold_out_names"]) + ".")
    if avail.get("items"):
        said = []
        for lim in avail["items"].values():
            if float(lim["ordered_today"]) > 0 or lim["full_today"]:
                said.append(f"{lim['name']} {qty_str(lim['ordered_today'])} of {qty_str(lim['capacity'])} {lim['unit']} ordered"
                            + (" (full" + (f", next free {lim['next_free_text']}" if lim.get("next_free_text") else "") + ")" if lim["full_today"] else ""))
        if said:
            lines.append("Making today: " + "; ".join(said) + ".")
    sample = await sc.conn.fetchval(
        "select payload->>'text' from events where kind = 'message_in' and payload->>'text' not like '(%'"
        " order by occurred_at desc limit 1")
    return {"status": "ok", "empty": not lines, "day": f"{sc.now:%A %d %b}", "lines": lines,
            "language": sc.seller["primary_language"], "owner": sc.seller["display_name"],
            "business": sc.seller["business_name"], "owner_writes_like": sample or ""}


class BriefRecordArgs(BaseModel):
    text: str | None = Field(None, description="What was sent. Empty when nothing was.")
    reason: str | None = Field(None, description="Why nothing was sent.")
    threads: list[str] = Field(default_factory=list, description="Conversations it should appear in.")
    model: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0


@tool("brief_record", model=BriefRecordArgs, scope="ops", kind="control", log=False,
      description="Scheduler use: log today's brief, or that there was nothing to say, so it is not built again today.")
async def brief_record(sc: SellerCtx, a: BriefRecordArgs) -> dict[str, Any]:
    c, s = sc.conn, sc.app.settings
    cost = (a.tokens_in * s.price_in_usd_per_mtok + a.tokens_out * s.price_out_usd_per_mtok) / 1_000_000 * s.usd_inr
    event_id = await c.fetchval(
        "insert into events (seller_id, channel, kind, actor, thread_key, payload, model, tokens_in, tokens_out, cost_inr)"
        " values ($1, $2, 'brief_sent', 'assistant', $3, $4, $5, $6, $7, $8) returning id",
        sc.seller_id, sc.channel, sc.thread_key, {"text": a.text, "skipped": a.reason}, a.model,
        a.tokens_in, a.tokens_out, round(cost, 4))
    if a.text:      # the owner may answer it ("remind the second one"), so it belongs in the conversation
        await c.executemany(
            "insert into thread_turns (seller_id, thread_key, role, text, event_id) values ($1, $2, 'assistant', $3, $4)",
            [(sc.seller_id, key, a.text, event_id) for key in a.threads])
    await add_usage(c, sc.seller_id, budget_inr=s.budget_inr, tokens_in=a.tokens_in, tokens_out=a.tokens_out, cost_inr=cost)
    return {"status": "ok", "event_id": str(event_id), "cost_inr": round(cost, 4)}
