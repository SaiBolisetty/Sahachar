"""What the shop page knows from the records, and what the records learn from the page.

Availability: a closed day, a full day (a capacity the owner set), and products whose recipe
cannot be made once from the stock on hand are not sold on the page; the page says which day it
is taking orders for. Signals: orders and opens from the page, and what waits for the owner's
word, for the brief and the day's memory. Nudges: an order or a payment claim that has waited
hours is put in front of the owner again. A status change on a page order hands the owner the
WhatsApp message for the customer, with the order page link in it.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from ..registry import Identity, SellerCtx, tool
from ..sharing import whatsapp_link
from ..timeparse import WhenError, _WEEKDAYS, _normalise, parse_when
from ..util import inr, jsonable, qty_str, spoken_numbers
from .customer_tools import order_page_path, phone_digits
from .share_tools import business_name

LOOK_AHEAD_DAYS = 14
NUDGE_AFTER_HOURS = 2
NUDGE_AGAIN_HOURS = 20


class Nothing(BaseModel):
    pass


async def capacity_fact(sc: SellerCtx) -> int | None:
    value = await sc.conn.fetchval(
        "select object_value from facts where subject_entity_id = $1 and predicate in"
        " ('capacity_orders_per_day', 'orders_per_day', 'capacity') and valid_to is null order by valid_from desc limit 1",
        sc.business_entity_id)
    digits = re.sub(r"\D", "", str(value or ""))
    return int(digits) if digits and int(digits) > 0 else None


CLOSED_WORDS = ("closed", "holiday", "off", "leave", "selavu", "band", "bandh", "chhutti", "chutti", "సెలవు", "बंद", "छुट्टी")
WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def weekdays_in(text: str, after_closed_word: bool = False) -> set[int]:
    """Weekday numbers named in a text, in any of the owner's languages. With `after_closed_word`,
    only the ones said after a word like closed, so "Monday to Saturday 9 to 8, closed Sunday" gives Sunday."""
    words = _normalise(text or "").replace(",", " ").split()
    if after_closed_word:
        starts = [i for i, w in enumerate(words) if w in CLOSED_WORDS]
        if not starts:
            return set()
        words = words[starts[0] + 1:]
    return {_WEEKDAYS[w] for w in words if w in _WEEKDAYS}


async def order_rules(sc: SellerCtx) -> dict[str, Any]:
    """The owner's rules for taking orders, from facts in their own words: a cut-off time
    ("orders after 6 pm are for the next day"), notice ("I need a day's notice"), weekly closed
    days ("closed Sunday", also read from the hours line)."""
    rows = await sc.conn.fetch(
        "select predicate, object_value from facts where subject_entity_id = $1 and valid_to is null"
        " and predicate in ('order_cutoff', 'cutoff', 'order_notice_days', 'notice_days', 'closed_days', 'weekly_off', 'hours')"
        " order by valid_from", sc.business_entity_id)
    facts = {r["predicate"]: str(r["object_value"]).strip() if r["object_value"] is not None else "" for r in rows}
    cutoff, cutoff_text = None, None
    text = facts.get("order_cutoff") or facts.get("cutoff") or ""
    if text:
        try:
            when, had_time = parse_when(text, sc.now)
            if had_time:
                cutoff, cutoff_text = when.timetz().replace(tzinfo=None), f"{when:%I:%M %p}".lstrip("0").replace(":00", "")
        except WhenError:
            pass
    notice = 0
    text = facts.get("order_notice_days") or facts.get("notice_days") or ""
    if text:
        digits = re.findall(r"\d+", text)
        numbers = sorted(spoken_numbers(text), key=float)
        notice = int(digits[0]) if digits else int(float(numbers[0])) if numbers else 0
    closed = weekdays_in(facts.get("closed_days") or facts.get("weekly_off") or "")
    closed |= weekdays_in(facts.get("hours") or "", after_closed_word=True)
    return {"cutoff": cutoff, "cutoff_text": cutoff_text, "notice_days": max(0, min(notice, 14)), "closed_weekdays": closed}


async def availability(sc: SellerCtx) -> dict[str, Any]:
    """Which day the page is taking orders for, and what cannot be sold today."""
    c = sc.conn
    today = sc.now.date()
    rules = await order_rules(sc)
    after_cutoff = rules["cutoff"] is not None and sc.now.time() >= rules["cutoff"]
    cal = {r["day"]: dict(r) for r in await c.fetch(
        "select day, status, note, capacity from calendar_days where day between $1 and $2", today, today + timedelta(days=LOOK_AHEAD_DAYS))}
    default_cap = await capacity_fact(sc)
    due_counts = {r["day"]: int(r["n"]) for r in await c.fetch(
        "select (coalesce(o.due_at, o.placed_at) at time zone $1)::date as day, count(*) as n from orders o"
        " where o.status not in ('delivered', 'cancelled') group by 1", sc.seller["timezone"] or "Asia/Kolkata")}
    def day_reason(d: date) -> str | None:
        """Why the page does not take orders for a day, or None when it does."""
        row = cal.get(d)
        if row and row["status"] == "closed":
            return "closed"
        if d.weekday() in rules["closed_weekdays"]:
            return "weekly_off"
        if (d - today).days < rules["notice_days"]:
            return "notice"
        if d == today and after_cutoff:
            return "cutoff"
        cap = default_cap
        if row and row["status"] == "limited" and isinstance(row.get("capacity"), dict) and row["capacity"].get("orders") is not None:
            cap = int(row["capacity"]["orders"])
        if cap is not None and due_counts.get(d, 0) >= cap:
            return "full"
        return None

    earliest: date | None = None
    for i in range(LOOK_AHEAD_DAYS + 1):
        d = today + timedelta(days=i)
        if day_reason(d) is None:
            earliest = d
            break
    today_row = cal.get(today) or {}
    reason = day_reason(today) if earliest != today else None
    notice_words = f"{rules['notice_days']} day{'s' if rules['notice_days'] != 1 else ''}' notice"
    reason_text = {
        None: None, "closed": "today is closed", "full": "today is full",
        "weekly_off": f"closed on {WEEKDAY_NAMES[today.weekday()]}s",
        "notice": f"the shop needs {notice_words}",
        "cutoff": f"orders after {rules['cutoff_text']} are for the next day",
    }[reason]

    # A product whose recipe cannot be made once from what is on hand is not sold today. Only when
    # the business counts its stock at all; a material never counted says nothing.
    stock = {(str(r["material_entity_id"]), r["unit"]): Decimal(str(r["qty"])) for r in await c.fetch(
        "select material_entity_id, qty, unit from app.stock_on_hand($1)", sc.seller_id)}
    sold_out: dict[str, str] = {}
    if stock:
        rows = await c.fetch(
            "select i.entity_id, i.name, r.yield_qty, rl.material_entity_id, rl.qty, rl.unit from items i"
            " join recipes r on r.item_id = i.id and r.effective_to is null join recipe_lines rl on rl.recipe_id = r.id"
            " where i.active")
        for r in rows:
            key = (str(r["material_entity_id"]), r["unit"])
            if key not in stock:
                continue
            per_unit = Decimal(str(r["qty"])) / Decimal(str(r["yield_qty"]))
            if stock[key] < per_unit:
                sold_out[str(r["entity_id"])] = r["name"]
    # Days the shop takes orders at all, in order: the per-product limits are checked along these.
    open_days: list[date] = [today + timedelta(days=i) for i in range(LOOK_AHEAD_DAYS + 1)
                             if day_reason(today + timedelta(days=i)) is None]

    # Per product: how much can be made a day, and how much is already ordered for each day.
    limits = {str(r["entity_id"]): {"capacity": Decimal(str(r["attributes"].get("daily_capacity") or 0)) or None, "unit": r["unit"],
                                     "name": r["name"], "item_id": str(r["id"]), "ordered": {},
                                     "lead_days": int(r["attributes"].get("lead_days") or 0)}
              for r in await c.fetch("select id, entity_id, name, unit, attributes from items where active"
                                     " and (attributes ? 'daily_capacity' or attributes ? 'lead_days')")
              if str(r["attributes"].get("daily_capacity") or "").strip() not in ("", "0", "0.00") or int(r["attributes"].get("lead_days") or 0) > 0}
    if limits:
        by_item = {v["item_id"]: k for k, v in limits.items()}
        for r in await c.fetch(
                "select ol.item_id, (coalesce(o.due_at, o.placed_at) at time zone $1)::date as day, sum(ol.qty) as qty"
                " from order_lines ol join orders o on o.id = ol.order_id"
                " where o.status not in ('packed', 'shipped', 'delivered', 'cancelled') and ol.item_id is not null group by 1, 2",
                sc.seller["timezone"] or "Asia/Kolkata"):
            key = by_item.get(str(r["item_id"]))
            if key:
                limits[key]["ordered"][r["day"].isoformat()] = Decimal(str(r["qty"]))
    items: dict[str, Any] = {}
    for key, lim in limits.items():
        cap = lim["capacity"]
        used = lim["ordered"].get(today.isoformat(), Decimal(0))
        first = today + timedelta(days=lim["lead_days"])
        next_free = next((d for d in open_days if d >= first and (cap is None or lim["ordered"].get(d.isoformat(), Decimal(0)) < cap)), None)
        items[key] = {"name": lim["name"], "capacity": str(cap) if cap is not None else None, "unit": lim["unit"],
                      "ordered_today": str(used), "left_today": str(max(cap - used, Decimal(0))) if cap is not None else None,
                      "full_today": (cap is not None and cap - used <= 0) or today not in open_days or lim["lead_days"] > 0,
                      "lead_days": lim["lead_days"],
                      "next_free": next_free.isoformat() if next_free else None,
                      "next_free_text": f"{next_free:%a %d %b}" if next_free else None,
                      "_ordered": {k: str(v) for k, v in lim["ordered"].items()}}
    return {
        "today": today.isoformat(), "weekday": today.weekday(),
        "closed_today": today_row.get("status") == "closed", "closed_note": today_row.get("note"),
        "earliest": earliest.isoformat() if earliest and earliest != today else None,
        "earliest_text": f"{earliest:%A %d %b}" if earliest and earliest != today else None,
        "reason": reason, "reason_text": reason_text, "capacity": default_cap, "sold_out": sorted(sold_out),
        "sold_out_names": sorted(sold_out.values()), "no_day": earliest is None, "open_days": [d.isoformat() for d in open_days],
        "items": items, "rules": {"cutoff": rules["cutoff_text"], "notice_days": rules["notice_days"],
                                  "closed_weekdays": sorted(WEEKDAY_NAMES[w] for w in rules["closed_weekdays"])},
    }


def fit_day(avail: dict[str, Any], lines: list[tuple[str, Decimal]], today: date) -> tuple[date | None, list[str]]:
    """The first open day on which every line fits its product's daily limit, and why it is not
    today. None when nothing fits in the look-ahead. A line above a whole day's limit never fits."""
    items = avail.get("items") or {}
    for item_id, qty in lines:
        lim = items.get(item_id)
        if lim and lim.get("capacity") is not None and qty > Decimal(lim["capacity"]):
            problem = ValueError(f"The shop makes at most {qty_str(lim['capacity'])} {lim['unit']} of {lim['name'] if 'name' in lim else 'this'} a day. "
                                 f"Order up to {qty_str(lim['capacity'])} {lim['unit']}, or message the shop.")
            problem.detail = {"name": lim.get("name"), "most": qty_str(lim["capacity"]), "unit": lim["unit"]}
            raise problem
    why: list[str] = []
    for day_text in avail.get("open_days") or []:
        d = date.fromisoformat(day_text)
        waiting = [items[i] for i, q in lines if i in items and (d - today).days < int(items[i].get("lead_days") or 0)]
        blocking = [items[i] for i, q in lines if i in items and items[i].get("capacity") is not None
                    and Decimal(items[i]["_ordered"].get(day_text, "0")) + q > Decimal(items[i]["capacity"])]
        if not waiting and not blocking:
            if d != today and not why:
                why.append(avail.get("reason_text") or "today is full")
            return d, why
        if d == today or not why:
            why = [f"{b.get('name') or 'a product'} needs {b['lead_days']} day{'s' if b['lead_days'] != 1 else ''}' notice" for b in waiting]
            why += [f"{b.get('name') or 'a product'} is full for {d:%A}" + (f" ({qty_str(b['capacity'])} {b['unit']} a day)" if d == today else "")
                    for b in blocking]
    return None, why


async def page_stats(sc: SellerCtx, days: int = 7) -> dict[str, Any]:
    """What the shop page did lately, and what from it waits for the owner."""
    c = sc.conn
    since = sc.now - timedelta(days=days)
    orders = await c.fetchrow(
        "select count(*) as n, coalesce(sum(total_inr), 0) as value from orders"
        " where attributes->>'page' is not null and placed_at >= $1", since)
    items = await c.fetch(
        "select ol.description as name, sum(ol.qty) as qty, max(ol.unit) as unit from order_lines ol"
        " join orders o on o.id = ol.order_id where o.attributes->>'page' is not null and o.placed_at >= $1"
        " group by ol.description order by sum(ol.qty * ol.unit_price_inr) desc limit 3", since)
    opens = await c.fetchval("select count(*) from events where kind = 'page_open' and occurred_at >= $1", since)
    waiting = await c.fetch(
        "select q.asked_at, p.validation->'plan'->'source' as source from pending_questions q join proposals p on p.id = q.proposal_id"
        " where q.answered_at is null and q.expires_at > now() and p.outcome is null"
        " and (p.validation->'plan'->'source'->>'page' is not null or p.validation->'plan'->'source'->>'claim' is not null)")
    orders_waiting = [w for w in waiting if not (w["source"] or {}).get("claim")]
    claims_waiting = [w for w in waiting if (w["source"] or {}).get("claim")]
    oldest = min((w["asked_at"] for w in orders_waiting), default=None)
    return {
        "days": days, "orders": int(orders["n"]), "value_inr": orders["value"],
        "top_items": [f"{r['name']} {qty_str(r['qty'])} {r['unit']}" for r in items],
        "opens": int(opens or 0), "waiting_orders": len(orders_waiting), "waiting_claims": len(claims_waiting),
        "oldest_hours": int((sc.now - oldest).total_seconds() // 3600) if oldest else None,
    }


STATUS_WORDS = {
    "confirmed": "is confirmed", "in_production": "is being prepared", "packed": "is ready",
    "shipped": "is out for delivery", "delivered": "has been delivered. Thank you!", "cancelled": "had to be cancelled, sorry",
}
# What a customer is told when their order moves, in their language: the one they ordered in on the
# shop page, else the owner's.
STATUS_MSG = {
    "en": {"hello": "Namaste{name}, {shop} here.", "name": " {name}", "confirmed": "Your order #{n} is confirmed.",
           "in_production": "Your order #{n} is being prepared.", "packed_pickup": "Your order #{n} is ready for pickup.",
           "packed_delivery": "Your order #{n} is ready and will go out soon.", "shipped": "Your order #{n} is out for delivery.",
           "delivered": "Your order #{n} has been delivered. Thank you!", "cancelled": "Your order #{n} had to be cancelled, sorry.",
           "link": "Details and payment: {link}"},
    "te": {"hello": "నమస్తే{name}, {shop} నుంచి.", "name": " {name} గారు", "confirmed": "మీ ఆర్డర్ #{n} ఒప్పుకున్నాము.",
           "in_production": "మీ ఆర్డర్ #{n} తయారవుతోంది.", "packed_pickup": "మీ ఆర్డర్ #{n} సిద్ధం, షాప్ నుంచి తీసుకోండి.",
           "packed_delivery": "మీ ఆర్డర్ #{n} సిద్ధం, త్వరలో పంపుతాము.", "shipped": "మీ ఆర్డర్ #{n} డెలివరీకి బయలుదేరింది.",
           "delivered": "మీ ఆర్డర్ #{n} అందింది. ధన్యవాదాలు!", "cancelled": "క్షమించండి, మీ ఆర్డర్ #{n} రద్దు చేయాల్సి వచ్చింది.",
           "link": "వివరాలు, చెల్లింపు: {link}"},
    "hi": {"hello": "नमस्ते{name}, {shop} से।", "name": " {name} जी", "confirmed": "आपका ऑर्डर #{n} पक्का हो गया।",
           "in_production": "आपका ऑर्डर #{n} बन रहा है।", "packed_pickup": "आपका ऑर्डर #{n} तैयार है, दुकान से ले लें।",
           "packed_delivery": "आपका ऑर्डर #{n} तैयार है, जल्द भेजेंगे।", "shipped": "आपका ऑर्डर #{n} डिलीवरी के लिए निकल गया।",
           "delivered": "आपका ऑर्डर #{n} पहुँच गया। धन्यवाद!", "cancelled": "माफ़ कीजिए, आपका ऑर्डर #{n} रद्द करना पड़ा।",
           "link": "विवरण और भुगतान: {link}"},
}


def status_text(sc: SellerCtx, name: str | None, order_no: Any, status: str, fulfilment: str | None,
                link: str | None, lang: str | None = None) -> str:
    code = (lang or sc.seller.get("primary_language") or "en")[:2]
    words = STATUS_MSG.get(code, STATUS_MSG["en"])
    key = ("packed_delivery" if fulfilment == "delivery" else "packed_pickup") if status == "packed" else status
    text = (words["hello"].format(name=words["name"].format(name=name) if name else "", shop=business_name(sc))
            + " " + words[key].format(n=order_no))
    return text + (" " + words["link"].format(link=link) if link else "")
async def page_order_share(sc: SellerCtx, order_id: Any, status: str | None) -> dict[str, Any] | None:
    """For an order placed on the shop page: the WhatsApp message telling the customer where it stands,
    with their order page link in it. The owner sends it with one tap; nothing is sent by itself."""
    if status not in STATUS_WORDS:
        return None
    o = await sc.conn.fetchrow(
        "select o.order_no, o.attributes, c.name, c.phone from orders o left join entities c on c.id = o.customer_entity_id"
        " where o.id = $1", order_id)
    if o is None or not (o["attributes"] or {}).get("page"):
        return None
    digits = phone_digits(o["phone"] or (o["attributes"] or {}).get("phone"))
    if not digits:
        return None
    proposal_id = await sc.conn.fetchval(
        "select id from proposals where tool_name = 'record_order' and result->'order'->>'number' = $1"
        " and validation->'plan'->'source'->>'page' is not null order by created_at desc limit 1", f"#{o['order_no']}")
    attrs = o["attributes"] or {}
    link = ((sc.app.settings.public_url or "") + order_page_path(sc, proposal_id)) if proposal_id is not None else None
    text = status_text(sc, o["name"], o["order_no"], status, attrs.get("fulfilment"), link, attrs.get("lang"))
    return {"kind": "message", "to": o["name"], "phone": digits, "text": text, "link": whatsapp_link(digits, text),
            "order": f"#{o['order_no']}", "status": status}


@tool("nudges_due", model=Nothing, scope="ops", kind="control", needs_seller=False, log=False,
      description="Scheduler use: page orders and payment claims that have waited hours for the owner's word, "
                  "each once a day, across all sellers.")
async def nudges_due(app: Any, identity: Identity, a: Nothing) -> dict[str, Any]:
    async with app.db.admin_tx() as conn:
        rows = await conn.fetch(
            "select p.seller_id, p.id as proposal_id, q.asked_at, q.question, p.validation->'plan' as plan"
            " from pending_questions q join proposals p on p.id = q.proposal_id"
            " where q.answered_at is null and q.expires_at > now() and p.outcome is null"
            "   and q.asked_at < now() - make_interval(hours => $1)"
            "   and (p.validation->'plan'->'source'->>'page' is not null or p.validation->'plan'->'source'->>'claim' is not null)"
            "   and not exists (select 1 from events e where e.seller_id = p.seller_id and e.kind = 'order_nudge'"
            "                   and e.payload->>'proposal_id' = p.id::text and e.occurred_at > now() - make_interval(hours => $2))"
            " order by q.asked_at limit 50", NUDGE_AFTER_HOURS, NUDGE_AGAIN_HOURS)
    out = []
    for r in rows:
        hours = int((datetime.now(r["asked_at"].tzinfo) - r["asked_at"]).total_seconds() // 3600)
        plan = r["plan"] or {}
        claim = bool((plan.get("source") or {}).get("claim"))
        head = re.sub(r"\.?\s*Save it\?$", "", r["question"]).strip()
        text = (f"Still unconfirmed after {hours} h: {head}. Check your UPI app and mark it received in Sahachar."
                if claim else f"Still waiting after {hours} h: {head}. Accept or decline in Sahachar; the customer is waiting.")
        async with app.db.seller_tx(r["seller_id"]) as conn:
            await conn.execute(
                "insert into events (seller_id, channel, kind, actor, thread_key, payload)"
                " values ($1, 'web', 'order_nudge', 'system', 'nudge', $2)",
                r["seller_id"], {"text": text, "proposal_id": str(r["proposal_id"]), "hours": hours})
        out.append({"seller_id": str(r["seller_id"]), "text": text, "kind": "order_nudge", "proposal_id": str(r["proposal_id"])})
    return {"status": "ok", "nudges": jsonable(out)}


__all__ = ["availability", "page_stats", "page_order_share", "nudges_due", "capacity_fact", "inr"]
