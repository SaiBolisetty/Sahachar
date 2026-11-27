"""Memory: what the assistant is shown each turn, and what the graph page is shown.

build_context   - the per-turn bundle: profile, time, thread, mentioned nodes with their
                  facts, links, balances and reminders, semantic hits, open questions.
entity_cards    - one node with everything hanging off it.
graph_snapshot  - nodes, edges, operational satellites and layer counts for the visualiser.
turn_trace      - every event of one turn, in order, for "what happened internally".
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import timedelta
from decimal import Decimal
from typing import Any, Iterable

from .db import vec
from .registry import SellerCtx
from .timeparse import human, upcoming_festivals
from .util import best_mention, fold, inr, jsonable, qty_str, sid
from .learning import near_names, owner_examples, rejected_spellings

MENTION_THRESHOLD = 0.75
SEMANTIC_THRESHOLD = 0.55
DIRECTORY_LIMIT = 250

_LINES_SQL = (
    "(select string_agg(rtrim(rtrim(ol.qty::text, '0'), '.') || ' x ' || ol.description, ', ' order by ol.id)"
    " from order_lines ol where ol.order_id = o.id)"
)


def _unique(ids: Iterable[Any]) -> list[str]:
    seen: dict[str, None] = {}
    for i in ids:
        if i:
            seen.setdefault(str(i), None)
    return list(seen)


# ---------------------------------------------------------------------------
# Graph writes shared by tools
# ---------------------------------------------------------------------------


async def ensure_edge(
    sc: SellerCtx, from_id: Any, relation: str, to_id: Any, attributes: dict[str, Any] | None = None,
    confidence: float = 1.0, confirmed: bool = True,
) -> tuple[str, bool]:
    """Create the edge if it is not there, otherwise merge attributes. Returns (id, created)."""
    relation = relation.strip().lower().replace(" ", "_")
    row = await sc.conn.fetchrow(
        "select id, attributes from edges where from_entity_id = $1 and relation = $2 and to_entity_id = $3"
        " and valid_to is null",
        from_id, relation, to_id,
    )
    sc.touch(from_id, to_id)
    if row:
        if attributes:
            merged = {**(row["attributes"] or {}), **attributes}
            await sc.conn.execute(
                "update edges set attributes = $2, confidence = greatest(confidence, $3),"
                " confirmed = confirmed or $4 where id = $1",
                row["id"], merged, confidence, confirmed,
            )
        return str(row["id"]), False
    edge_id = await sc.conn.fetchval(
        "insert into edges (seller_id, from_entity_id, relation, to_entity_id, attributes, confidence,"
        " confirmed, source_event_id) values ($1, $2, $3, $4, $5, $6, $7, $8) returning id",
        sc.seller_id, from_id, relation, to_id, attributes or {}, confidence, confirmed, sc.call_event_id,
    )
    return str(edge_id), True


# How a person relates to the business, by the role the owner gave them.
# (relation, True when the edge runs from the person to the business)
ROLE_RELATIONS = {
    "customer": ("customer_of", True), "client": ("customer_of", True), "buyer": ("customer_of", True),
    "supplier": ("buys_from", False), "vendor": ("buys_from", False),
    "helper": ("works_for", True), "worker": ("works_for", True), "staff": ("works_for", True),
    "employee": ("works_for", True), "delivery_boy": ("delivers_for", True),
    "delivery_person": ("delivers_for", True), "agent": ("works_with", True),
}
NEUTRAL_RELATION = "known_to"


async def link_to_business(sc: SellerCtx, entity_id: Any, role: str | None = None) -> None:
    """Nobody floats. A person is tied to the business the moment they are saved: by their
    role when it is known, by a plain "known_to" link when it is not. Learning the role
    later replaces the plain link."""
    business = sc.business_entity_id
    if business is None or str(entity_id) == str(business):
        return
    relation, outward = ROLE_RELATIONS.get((role or "").strip().lower(), (NEUTRAL_RELATION, True))
    if relation == NEUTRAL_RELATION:
        already = await sc.conn.fetchval(
            "select 1 from edges where valid_to is null and ((from_entity_id = $1 and to_entity_id = $2)"
            " or (from_entity_id = $2 and to_entity_id = $1)) limit 1", entity_id, business)
        if already:
            return
    else:
        await sc.conn.execute(
            "update edges set valid_to = now() where valid_to is null and relation = $3"
            " and from_entity_id = $1 and to_entity_id = $2", entity_id, business, NEUTRAL_RELATION)
    if outward:
        await ensure_edge(sc, entity_id, relation, business)
    else:
        await ensure_edge(sc, business, relation, entity_id)


RELATION_ROLES = {"customer_of": "customer", "works_for": "helper", "delivers_for": "delivery_person",
                  "buys_from": "supplier"}


# Words a business uses for the people it deals with. The first group has a relation of its own
# to the business; the rest are noted on the person.
ROLE_WORDS = set(ROLE_RELATIONS) | {"tenant", "resident", "guest", "member", "student", "patient", "subscriber",
                                    "friend", "relative", "family", "owner"}
# People who join and stay, for whom a business usually collects a set of details.
JOINING = {"tenant", "resident", "guest", "member", "student", "patient", "subscriber",
           "helper", "worker", "staff", "employee"}


def role_from_relation(relation: str | None) -> str | None:
    """The role a relation to the business implies: tenant_of and has_tenant both say tenant."""
    relation = relation or ""
    if relation in RELATION_ROLES:
        return RELATION_ROLES[relation]
    word = re.sub(r"^(has|is)_|_(of|at|in)$", "", relation)
    return word if word in ROLE_WORDS else None


async def give_role(sc: SellerCtx, entity_id: Any, role: str | None, replace: bool = False) -> bool:
    """A person saved without a role, whose role is learned later: note it on the person and
    replace the plain link to the business with the role's own link. With `replace`, a role
    the owner states outright takes the place of one that was assumed."""
    role = re.sub(r"[^a-z0-9]+", "_", (role or "").strip().lower()).strip("_")
    if role not in ROLE_WORDS:
        return False
    changed = await sc.conn.fetchval(
        "update entities set attributes = attributes || jsonb_build_object('role', $2::text)"
        " where id = $1 and kind = 'person' and (coalesce(attributes->>'role', '') = '' or $3)"
        " and coalesce(attributes->>'role', '') <> $2 returning id",
        entity_id, role, replace)
    if changed and role in ROLE_RELATIONS:
        await link_to_business(sc, entity_id, role)
    return bool(changed)


def queue_embed(sc: SellerCtx, entity_ids: Iterable[Any] = (), fact_ids: Iterable[Any] = ()) -> None:
    """Refresh embeddings after this call's transaction commits."""
    from . import embeddings

    ents, facts = _unique(entity_ids), _unique(fact_ids)
    app, seller_id = sc.app, sc.seller_id
    if ents:
        sc.after_commit.append(lambda: embeddings.embed_entities(app, seller_id, ents))
    if facts:
        sc.after_commit.append(lambda: embeddings.embed_facts(app, seller_id, facts))


async def add_usage(
    conn: Any, seller_id: Any, *, budget_inr: float, turns: int = 0, tokens_in: int = 0, tokens_out: int = 0,
    stt_seconds: float = 0.0, cost_inr: float = 0.0,
) -> dict[str, Any]:
    row = await conn.fetchrow(
        "insert into usage_monthly (seller_id, month, turns, tokens_in, tokens_out, stt_seconds, cost_inr, budget_inr)"
        " values ($1, date_trunc('month', now())::date, $2, $3, $4, $5, $6, $7)"
        " on conflict (seller_id, month) do update set turns = usage_monthly.turns + excluded.turns,"
        " tokens_in = usage_monthly.tokens_in + excluded.tokens_in,"
        " tokens_out = usage_monthly.tokens_out + excluded.tokens_out,"
        " stt_seconds = usage_monthly.stt_seconds + excluded.stt_seconds,"
        " cost_inr = usage_monthly.cost_inr + excluded.cost_inr,"
        " budget_inr = coalesce(usage_monthly.budget_inr, excluded.budget_inr)"
        " returning turns, tokens_in, tokens_out, stt_seconds, cost_inr, budget_inr",
        seller_id, turns, tokens_in, tokens_out, Decimal(str(round(stt_seconds, 1))),
        Decimal(str(round(cost_inr, 4))), Decimal(str(budget_inr)),
    )
    return dict(row)


# ---------------------------------------------------------------------------
# Node cards
# ---------------------------------------------------------------------------


async def entity_cards(sc: SellerCtx, ids: Iterable[Any]) -> list[dict[str, Any]]:
    """Each node with its properties, links, money, open orders and reminders."""
    id_list = _unique(ids)
    if not id_list:
        return []
    c = sc.conn
    ents = await c.fetch(
        "select id, kind, name, aliases, phone, attributes, created_at from entities"
        " where id = any($1::uuid[]) and status = 'active'", id_list)
    facts = await c.fetch(
        "select subject_entity_id, predicate, object_value from facts where valid_to is null"
        " and subject_entity_id = any($1::uuid[]) order by valid_from", id_list)
    edges = await c.fetch(
        "select e.from_entity_id, e.to_entity_id, e.relation, e.attributes, a.name as from_name,"
        " a.kind as from_kind, b.name as to_name, b.kind as to_kind"
        " from edges e join entities a on a.id = e.from_entity_id join entities b on b.id = e.to_entity_id"
        " where e.valid_to is null and (e.from_entity_id = any($1::uuid[]) or e.to_entity_id = any($1::uuid[]))",
        id_list)
    pending = await c.fetch(
        "select entity_id, pending_inr, open_orders from pending_by_person where entity_id = any($1::uuid[])", id_list)
    orders = await c.fetch(
        "select o.id, o.order_no, o.customer_entity_id, o.status, o.total_inr, o.due_at, o.placed_at,"
        f" b.balance_inr, {_LINES_SQL} as lines"
        " from orders o join order_balances b on b.order_id = o.id"
        " where o.customer_entity_id = any($1::uuid[])"
        " and (o.status not in ('delivered', 'cancelled') or b.balance_inr > 0)"
        " order by o.placed_at desc", id_list)
    last_orders = await c.fetch(
        "select distinct on (o.customer_entity_id) o.customer_entity_id, o.order_no, o.placed_at, o.total_inr,"
        f" o.status, {_LINES_SQL} as lines, (select count(*) from orders x where x.customer_entity_id ="
        " o.customer_entity_id and x.status <> 'cancelled') as order_count"
        " from orders o where o.customer_entity_id = any($1::uuid[]) and o.status <> 'cancelled'"
        " order by o.customer_entity_id, o.placed_at desc", id_list)
    commitments = await c.fetch(
        "select id, kind, title, due_at, remind_at, about_entity_id from commitments"
        " where status in ('open', 'snoozed') and about_entity_id = any($1::uuid[])"
        " order by coalesce(remind_at, due_at)", id_list)
    items = await c.fetch(
        "select i.entity_id, i.unit, i.active, app.price_at(i.id) as price_inr from items i"
        " where i.entity_id = any($1::uuid[])", id_list)
    stock = await c.fetch(
        "select material_entity_id, unit, sum(case when direction = 'in' then qty else -qty end) as qty"
        " from stock_moves where material_entity_id = any($1::uuid[]) group by 1, 2", id_list)

    pending_by = {str(r["entity_id"]): r for r in pending}
    last_by = {str(r["customer_entity_id"]): r for r in last_orders}
    item_by = {str(r["entity_id"]): r for r in items}
    cards: dict[str, dict[str, Any]] = {}
    for e in ents:
        key = str(e["id"])
        card: dict[str, Any] = {
            "id": sid(e["id"]), "uid": key, "kind": e["kind"], "name": e["name"],
            "aliases": list(e["aliases"] or []),
            "facts": {}, "links": [], "open_orders": [], "reminders": [],
        }
        if e["phone"]:
            card["phone"] = e["phone"]
        if e["attributes"]:
            card["attributes"] = e["attributes"]
        if key in pending_by:
            card["pending_inr"] = pending_by[key]["pending_inr"]
        if key in last_by:
            lo = last_by[key]
            card["last_order"] = {
                "order": f"#{lo['order_no']}", "placed": lo["placed_at"], "total_inr": lo["total_inr"],
                "lines": lo["lines"], "orders_so_far": lo["order_count"],
            }
        if key in item_by:
            card["price_inr"] = item_by[key]["price_inr"]
            card["unit"] = item_by[key]["unit"]
            card["active"] = item_by[key]["active"]
        cards[key] = card
    for f in facts:
        cards.get(str(f["subject_entity_id"]), {}).get("facts", {})[f["predicate"]] = f["object_value"]
    for ed in edges:
        a, b = str(ed["from_entity_id"]), str(ed["to_entity_id"])
        if a in cards:
            cards[a]["links"].append({"rel": ed["relation"], "dir": "out", "other": ed["to_name"],
                                      "other_id": sid(b), "other_kind": ed["to_kind"],
                                      "attributes": ed["attributes"] or {}})
        if b in cards:
            cards[b]["links"].append({"rel": ed["relation"], "dir": "in", "other": ed["from_name"],
                                      "other_id": sid(a), "other_kind": ed["from_kind"],
                                      "attributes": ed["attributes"] or {}})
    for o in orders:
        card = cards.get(str(o["customer_entity_id"]))
        if card is not None and len(card["open_orders"]) < 5:
            card["open_orders"].append({
                "order": f"#{o['order_no']}", "status": o["status"], "total_inr": o["total_inr"],
                "balance_inr": o["balance_inr"], "due": o["due_at"], "placed": o["placed_at"], "lines": o["lines"],
            })
    for cm in commitments:
        card = cards.get(str(cm["about_entity_id"]))
        if card is not None:
            card["reminders"].append({"id": sid(cm["id"]), "kind": cm["kind"], "title": cm["title"],
                                      "when": cm["remind_at"] or cm["due_at"]})
    for s in stock:
        card = cards.get(str(s["material_entity_id"]))
        if card is not None:
            card.setdefault("stock", []).append({"qty": s["qty"], "unit": s["unit"]})
    return [cards[i] for i in id_list if i in cards]


# ---------------------------------------------------------------------------
# What is still to be collected about a person
# ---------------------------------------------------------------------------
# A business has its own list of what it needs to know about each kind of person: a hostel
# wants a tenant's phone, id proof, room, joining date and advance; a tailor wants a customer's
# phone and measurements. The list is a fact about the business (details_for_tenant), written
# by the owner or proposed once by the assistant. What a given person still lacks is worked
# out here, so the assistant asks for exactly that and the screens can show it.

DETAILS = "details_for_"
_PHONE = {"phone", "mobile", "number", "phone_number", "mobile_number", "contact", "whatsapp"}
_PAID = {"advance", "deposit", "payment", "advance_paid", "advance_amount", "rent_advance", "first_payment"}


def _key(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")


def detail_list(value: Any) -> list[str]:
    """A list of details as the owner or the assistant wrote it: a JSON list or words with commas."""
    parts = [str(v) for v in value] if isinstance(value, list) else re.split(r"[,;\n]+", str(value or ""))
    return [p.strip() for p in parts if p.strip()][:12]


def _has(item: str, have: set[str]) -> bool:
    return item in have or any(len(h) >= 3 and len(item) >= 3 and (item in h or h in item) for h in have)


async def missing_details(sc: SellerCtx, ids: Iterable[Any]) -> dict[str, list[str]]:
    """For each of these people the business keeps a list for: what is still missing. An empty
    list means everything is in. Someone of a kind with no list is left out."""
    ids = list(ids)
    lists = await sc.conn.fetch(
        "select predicate, object_value from facts where subject_entity_id = $1 and valid_to is null"
        " and predicate like 'details_for_%'", sc.business_entity_id)
    if not lists or not ids:
        return {}
    wanted = {r["predicate"][len(DETAILS):].rstrip("s"): detail_list(r["object_value"]) for r in lists}
    people = await sc.conn.fetch(
        "select id, kind, phone, attributes from entities where id = any($1::uuid[]) and status = 'active'", ids)
    known = {r["subject_entity_id"]: r["keys"] for r in await sc.conn.fetch(
        "select subject_entity_id, array_agg(predicate) as keys from facts where valid_to is null"
        " and subject_entity_id = any($1::uuid[]) group by 1", ids)}
    said = {r["subject_entity_id"]: r["object_value"] for r in await sc.conn.fetch(     # a role saved as a fact
        "select subject_entity_id, object_value from facts where valid_to is null and predicate = 'role'"
        " and subject_entity_id = any($1::uuid[])", ids)}
    paid = {r["counterparty_entity_id"] for r in await sc.conn.fetch(
        "select distinct counterparty_entity_id from ledger_live where direction = 'in'"
        " and counterparty_entity_id = any($1::uuid[])", ids)}
    out: dict[str, list[str]] = {}
    for p in people:
        attributes = p["attributes"] or {}
        roles = [_key(r).rstrip("s") for r in (attributes.get("role"), said.get(p["id"]), p["kind"]) if r]
        items = next((wanted[r] for r in roles if r in wanted), None)
        if not items:
            continue
        have = {_key(k) for k in known.get(p["id"], [])} | {_key(k) for k in attributes} | {"name", "full_name"}
        if p["phone"]:
            have |= _PHONE
        if p["id"] in paid:
            have |= _PAID
        out[str(p["id"])] = [item for item in items if not _has(_key(item), have)]
    return out


async def details_note(sc: SellerCtx, entity_id: Any, new: bool = False) -> dict[str, Any]:
    """What a tool result says about one person's details: what to ask for next, or that all is in.
    For someone who has just joined a business that keeps no list yet for such people, it says so,
    so the assistant makes the list once and asks from it."""
    missing = (await missing_details(sc, [entity_id])).get(str(entity_id))
    if missing is not None:
        return {"still_needed": missing} if missing else {"details_complete": True}
    if not new:
        return {}
    role = await sc.conn.fetchval(
        "select attributes->>'role' from entities where id = $1 and kind = 'person'", entity_id)
    if role not in JOINING:
        return {}
    return {"no_list_yet": (
        f"The business has no list of what to collect about a {role}. Make one now from what such a business "
        f"needs (three to six things): remember_fact(subject='business', predicate='{DETAILS}{role}', "
        f"value='phone, ...'). Tell the owner what you will ask for each time, then ask for it.")}


# ---------------------------------------------------------------------------
# Getting to know a new business
# ---------------------------------------------------------------------------
# A new owner should not face an empty screen. For their first minutes the assistant leads:
# it asks, they talk. What is still unknown is worked out here from the records, so the
# conversation ends when the basics are in and never asks for something already said.

# Questions that only ask to remember something; an owner who lets one pass twice has answered with silence.
SOFT_QUESTIONS = {"remember_fact", "remember_entity", "link", "remember_vocabulary"}

STEPS = (
    ("business", "what the business does or makes", "remember_fact, subject business, predicate business_type"),
    ("sells", "what they sell or charge for, with the prices", "set_item for each"),
    ("people", "the people they deal with regularly (customers, tenants, students, suppliers or helpers); names are "
               "enough", "remember_entity for each"),
    ("today", "one thing they want kept track of right now: an order to deliver, money someone owes them, or "
              "something to be reminded of", "record_order, schedule_commitment or record_money"),
)


async def getting_started(sc: SellerCtx) -> list[dict[str, Any]]:
    """The basics of a business, and which of them are in the records already."""
    row = await sc.conn.fetchrow(
        "select exists(select 1 from facts where subject_entity_id = $1 and predicate = 'business_type'"
        "   and valid_to is null) as business,"
        " exists(select 1 from items i join entities e on e.id = i.entity_id where i.active and e.status = 'active'"
        "   and app.price_at(i.id) is not null) as sells,"
        " exists(select 1 from entities where kind = 'person' and status = 'active') as people,"
        " (exists(select 1 from orders) or exists(select 1 from commitments) or exists(select 1 from ledger_live)) as today",
        sc.business_entity_id)
    return [{"key": key, "done": bool(row[key]), "about": about, "how": how} for key, about, how in STEPS]


def interview_block(steps: list[dict[str, Any]]) -> list[str]:
    """What the assistant is told while it is still getting to know the business."""
    known = [s["about"].split(" (")[0].split(";")[0] for s in steps if s["done"]]
    left = [s for s in steps if not s["done"]]
    return [
        "GETTING TO KNOW THIS BUSINESS (the owner is new and this is their first conversation; you lead it):",
        "- Known so far: " + ("; ".join(known) if known else "nothing yet") + ".",
        "- Still to learn, in this order: " + "; ".join(
            f"{n}) {s['about']} (save with {s['how']})" for n, s in enumerate(left, 1)) + ".",
        "- First save everything they just told you, with the usual tools. Then ask about the first thing still to "
        "learn: ONE short question, the way a person would ask it across the counter. No example answers, no "
        "made-up names or sample prices, no 'now a small question'. Only that one question, and nothing after it.",
        "- Names are enough for people: do not ask for phone numbers or other details yet. Do not explain features.",
        "- If they ask you something or want something done, do that first, then ask your one question.",
        "- If they put your question off ('later', 'not now', తర్వాత, बाद में), call setup_later with that step and "
        "do not ask it again; ask the next one only in a later message, or not at all if they seem busy.",
    ]


def render_card(card: dict[str, Any], now: Any = None) -> str:
    """One node as compact text for the model."""
    head = f"- [{card['id']}] {card['kind']} {card['name']}"
    if card.get("aliases"):
        head += f" (aka {', '.join(card['aliases'][:5])})"
    bits: list[str] = []
    if card.get("price_inr") is not None:
        bits.append(f"{inr(card['price_inr'])}/{card.get('unit', 'pc')}")
    if card.get("phone"):
        bits.append(card["phone"])
    if card.get("pending_inr"):
        bits.append(f"PENDING {inr(card['pending_inr'])}")
    elif card["kind"] == "person":
        bits.append("nothing pending")
    for s in card.get("stock", []):
        bits.append(f"stock {qty_str(s['qty'])} {s['unit']}")
    if bits:
        head += " · " + " · ".join(bits)
    lines = [head]
    if card.get("attributes"):
        lines.append("    attributes: " + "; ".join(f"{k}={v}" for k, v in card["attributes"].items()))
    if card.get("facts"):
        lines.append("    facts: " + "; ".join(f"{k}={v}" for k, v in card["facts"].items()))
    if card.get("still_needed"):
        lines.append("    STILL TO COLLECT (ask for these, save each under the same word): " + ", ".join(card["still_needed"]))
    if card.get("links"):
        shown = []
        for link in card["links"][:10]:
            arrow = f"{link['rel']} -> {link['other']}" if link["dir"] == "out" else f"{link['other']} -> {link['rel']}"
            extra = link.get("attributes") or {}
            if extra:
                arrow += " {" + ", ".join(f"{k}: {v}" for k, v in list(extra.items())[:3]) + "}"
            shown.append(arrow)
        lines.append("    links: " + "; ".join(shown))
    for o in card.get("open_orders", []):
        due = f", due {human(o['due'], now, with_time=False)}" if o.get("due") else ""
        lines.append(
            f"    order {o['order']} {o['status']}: {o['lines']} = {inr(o['total_inr'])},"
            f" balance {inr(o['balance_inr'])}{due}"
        )
    lo = card.get("last_order")
    if lo and not card.get("open_orders"):
        lines.append(
            f"    last order {lo['order']} on {lo['placed']:%d %b}: {lo['lines']} = {inr(lo['total_inr'])}"
            f" ({lo['orders_so_far']} orders so far)"
        )
    for r in card.get("reminders", []):
        when = human(r["when"], now) if r.get("when") else "no time"
        lines.append(f"    reminder [{r['id']}] {r['kind']}: {r['title']} ({when})")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------


async def find_mentions(sc: SellerCtx, text: str, limit: int = 8) -> list[dict[str, Any]]:
    """Nodes named in the text, in any script, best match first."""
    tokens = fold(text).split()
    if not tokens:
        return []
    scored = []
    for e in await sc.directory():
        if e["id"] == sc.business_entity_id:
            continue
        score, matched = best_mention([e["name"], *e["aliases"]], tokens)
        if score >= MENTION_THRESHOLD:
            scored.append({"id": str(e["id"]), "kind": e["kind"], "name": e["name"], "matched": matched,
                           "score": round(score, 2)})
    # A spelling the owner has twice said does not mean this person is not a fuzzy match for them.
    rejected = await rejected_spellings(sc)
    if rejected:
        said = set(tokens)
        scored = [m for m in scored if m["score"] >= 0.99 or not (rejected.get(m["id"], set()) & said)]
    scored.sort(key=lambda m: -m["score"])
    # A name said one letter off (a recogniser's slip, a new spelling) still points at the person,
    # marked with what was heard so the assistant can say so and the owner can confirm once.
    by_id = {m["id"]: m for m in scored}
    for near in await near_names(sc, text):
        already = by_id.get(near["id"])
        if already is not None:
            if already["score"] < 0.99:                                   # a fuzzy hit: now we know which word it was
                already["heard"] = near["heard"]
        elif len(scored) < limit:
            scored.append({**near, "matched": near["heard"]})
    return scored[:limit]


async def semantic_hits(sc: SellerCtx, text: str, k: int = 8, timeout: float = 3.0,
                        vector: list[float] | None = None) -> list[dict[str, Any]]:
    if vector is None:
        vector = await sc.app.embedder.embed(text, timeout=timeout)
    if vector is None:
        return []
    rows = await sc.conn.fetch(
        "select source, id, entity_id, content, score from app.semantic_recall($1, $2::text::vector, $3)",
        sc.seller_id, vec(vector), k,
    )
    return [
        {"source": r["source"], "id": str(r["id"]), "entity_id": str(r["entity_id"]) if r["entity_id"] else None,
         "content": r["content"], "score": round(float(r["score"]), 3)}
        for r in rows if float(r["score"]) >= SEMANTIC_THRESHOLD
    ]


async def build_context(sc: SellerCtx, text: str) -> dict[str, Any]:
    """Everything the assistant should know before answering this message."""
    c, now = sc.conn, sc.now
    # Meaning-based recall needs an embedding, which is a network call and by far the slowest
    # part of this function. It runs while the database reads below do, and the reply waits
    # for it only up to a budget. Names lead anyway; meaning only adds to them.
    began = time.perf_counter()
    embedding = asyncio.ensure_future(sc.app.embedder.embed(text, timeout=8.0))
    sc.app.background.add(embedding)
    embedding.add_done_callback(sc.app.background.discard)
    mentions = await find_mentions(sc, text)

    policies = await c.fetch(
        "select predicate, object_value from facts where subject_entity_id = $1 and valid_to is null"
        " order by valid_from", sc.business_entity_id)
    items = await c.fetch(
        "select i.entity_id, i.name, i.unit, e.aliases, app.price_at(i.id) as price_inr from items i"
        " join entities e on e.id = i.entity_id where i.active and e.status = 'active' order by i.name")
    vocabulary = await c.fetch(
        "select v.phrase, v.target_value, e.name as entity_name from vocabulary v"
        " left join entities e on e.id = v.target_entity_id where v.confirmed and v.target_kind <> 'not_entity'"
        " order by v.hit_count desc limit 60")
    calendar = await c.fetch(
        "select day, status, note from calendar_days where day between $1 and $2 and status <> 'open' order by day",
        now.date(), now.date() + timedelta(days=14))
    due = await c.fetch(
        "select cm.id, cm.kind, cm.title, cm.status, coalesce(cm.remind_at, cm.due_at) as at, e.name as about"
        " from commitments cm left join entities e on e.id = cm.about_entity_id"
        " where cm.status in ('open', 'snoozed') and coalesce(cm.remind_at, cm.due_at) < $1"
        " order by coalesce(cm.remind_at, cm.due_at) limit 12", now + timedelta(days=3))
    # What the assistant needs in order to think one step ahead: reminders whose time was worked
    # out from numbers (however far off they are), what is in stock, and the links that are out.
    resting = await c.fetch(
        "select id, kind, title, rests_on, scale_of, scale_count, uses, coalesce(remind_at, due_at) as at, created_at"
        " from commitments where status in ('open', 'snoozed') and rests_on is not null"
        " order by coalesce(remind_at, due_at) nulls last limit 8")
    stock = await c.fetch("select material_name, qty, unit from app.stock_on_hand($1) where qty > 0 limit 20", sc.seller_id)
    links = await c.fetch(
        "select id, kind, title, spec from shared_views where revoked_at is null and expires_at > now()"
        " order by created_at desc limit 6")
    questions = await c.fetch(
        "select q.proposal_id, q.question, q.asked_at, p.tool_name from pending_questions q"
        " join proposals p on p.id = q.proposal_id"
        " where q.answered_at is null and q.expires_at > now() and p.outcome is null"
        " order by q.asked_at desc limit 5")
    thread = await c.fetch(
        "select role, text, created_at from thread_turns where thread_key = $1 and expires_at > now()"
        " order by created_at desc limit 10", sc.thread_key)
    totals = await c.fetchrow(
        "select (select count(*) from orders where status not in ('delivered', 'cancelled')) as open_orders,"
        " (select coalesce(sum(pending_inr), 0) from pending_by_person) as pending_inr,"
        " (select count(*) from pending_by_person) as people_owing")

    budget = sc.app.settings.semantic_wait_ms / 1000 - (time.perf_counter() - began)
    if sc.channel == "live":
        # A spoken turn's model already has its context from when the conversation began, and every
        # moment here is silence on the line. Names are still matched above; meaning is not waited for.
        budget = 0.0
    arrived, _ = await asyncio.wait({embedding}, timeout=max(budget, 0.0))
    vector = embedding.result() if arrived else None
    semantic = await semantic_hits(sc, text, vector=vector) if vector is not None else []
    meaning = "used" if vector is not None else ("late" if not arrived else "off")
    meaning_ms = int((time.perf_counter() - began) * 1000)

    card_ids = [m["id"] for m in mentions]
    # Names lead. Meaning adds at most three more cards: similarity scores on short,
    # romanised sentences sit close together, so the tail is mostly noise.
    by_meaning = [h["entity_id"] for h in semantic if h["entity_id"] and h["entity_id"] != str(sc.business_entity_id)]
    card_ids += _unique(by_meaning)[:3]
    cards = await entity_cards(sc, _unique(card_ids)[:8])
    carded = {card["id"] for card in cards}
    # Whose details are still incomplete, by the business's own lists: the people in this message,
    # and the latest few others, so the assistant can ask at the right moment.
    lacking: list[str] = []
    if any(p["predicate"].startswith(DETAILS) for p in policies):
        recent = await c.fetch(
            "select id, name, kind, attributes->>'role' as role from entities where status = 'active'"
            " and kind not in ('item', 'material', 'batch', 'business', 'place') order by created_at desc limit 40")
        missing = await missing_details(sc, [r["id"] for r in recent])
        for card in cards:
            full = next((str(r["id"]) for r in recent if sid(r["id"]) == card["id"]), None)
            if full and missing.get(full):
                card["still_needed"] = missing[full]
        lacking = [f"{r['name']} [{sid(r['id'])}] ({r['role'] or r['kind']}): {', '.join(missing[str(r['id'])])}"
                   for r in recent if missing.get(str(r["id"])) and sid(r["id"]) not in carded][:6]

    tomorrow = now + timedelta(days=1)
    out: list[str] = [
        f"NOW: {now:%A} {now:%Y-%m-%d} {now:%H:%M} ({sc.seller['timezone']}). Tomorrow is {tomorrow:%A} {tomorrow:%Y-%m-%d}.",
        f"BUSINESS: {sc.seller['business_name'] or sc.seller['display_name']}, owner {sc.seller['display_name']},"
        f" language {sc.seller['primary_language']}.",
        f"STATE: {totals['open_orders']} open orders; {inr(totals['pending_inr'])} pending from"
        f" {totals['people_owing']} people.",
    ]
    if policies:
        out.append("ABOUT THE BUSINESS (what it does, rules, preferences): " +
                   "; ".join(f"{p['predicate']}={p['object_value']}" for p in policies))
    else:
        out.append("ABOUT THE BUSINESS: nothing is saved yet about what it makes or does. Work it out from its "
                   "name and what the owner says, and save it with remember_fact(subject=business, "
                   "predicate=business_type).")
    if items:
        out.append("PRODUCTS:")
        for it in items:
            aka = f" (aka {', '.join(it['aliases'][:4])})" if it["aliases"] else ""
            price = inr(it["price_inr"]) if it["price_inr"] is not None else "NO PRICE SET"
            out.append(f"- [{sid(it['entity_id'])}] {it['name']}{aka}: {price}/{it['unit']}")
    else:
        out.append("PRODUCTS: none yet. When the owner names a product and its price, save it with set_item.")
    if vocabulary:
        out.append("OWNER'S WORDS: " + "; ".join(
            f"\"{v['phrase']}\" = {v['entity_name'] or v['target_value']}" for v in vocabulary))
    if calendar:
        out.append("CALENDAR: " + "; ".join(
            f"{human(_at(d['day'], now), now, with_time=False)} {d['status']}" + (f" ({d['note']})" if d["note"] else "")
            for d in calendar))
    ahead = upcoming_festivals(now.date())
    if ahead:
        out.append("FESTIVALS AHEAD (dates the tools know; no web lookup needed): " +
                   "; ".join(f"{name} {day:%a %d %b %Y}" for name, day in ahead))
    if due:
        out.append("REMINDERS AND TASKS DUE SOON:")
        for d in due:
            about = f", about {d['about']}" if d["about"] else ""
            when = human(d["at"], now) if d["at"] else "no time"
            out.append(f"- [{sid(d['id'])}] {d['kind']}: {d['title']} ({when}{about})")
    if resting:
        out.append("RESTING ON NUMBERS (if this message changes one of these numbers, work it out again now):")
        for r in resting:
            when = human(r["at"].astimezone(now.tzinfo), now) if r["at"] else "no time"
            line = f"- [{sid(r['id'])}] {r['kind']}: {r['title']} ({when}). Rests on: {r['rests_on']}"
            line += f" Worked out on {r['created_at'].astimezone(now.tzinfo):%a %d %b}."
            alone = [f"{u['name']} stock is recorded with record_stock_move" for u in r["uses"] or []]
            if r["scale_of"] and r["scale_count"] is not None:
                alone.append(f"the business fact {r['scale_of']} changes (worked out for {qty_str(r['scale_count'])})")
            if alone:
                line += " Moves by itself when " + ", or ".join(alone) + "."
            out.append(line)
    if lacking:
        out.append("DETAILS STILL TO COLLECT: " + "; ".join(lacking))
    if stock:
        out.append("STOCK ON HAND: " + "; ".join(f"{s['material_name']} {qty_str(s['qty'])} {s['unit']}" for s in stock))
    if links:
        out.append("LINKS SHARED AND STILL WORKING (to add lines to a list of your own: share_list, kind custom, "
                   "add_to its id, lines the new ones): " + "; ".join(
            f"[{sid(v['id'])}] {v['title']}"
            + (f" ({len((v['spec'] or {}).get('lines') or [])} lines of your own)" if v["kind"] == "custom" else "")
            for v in links))
    # A small thing to remember that the owner has let pass twice is not raised again: they saw the card.
    owner_turns = [t["created_at"] for t in thread if t["role"] == "owner"]
    questions = [q for q in questions if not (q["tool_name"] in SOFT_QUESTIONS
                 and sum(1 for at in owner_turns if at > q["asked_at"]) >= 2)]
    if questions:
        out.append("QUESTIONS WAITING FOR THE OWNER'S ANSWER (each is already on their screen as a card with Yes and "
                   "No; never repeat or re-ask it in your reply; call confirm only when their message answers it):")
        for q in questions:
            out.append(f"- [{sid(q['proposal_id'])}] {q['question']} (asked {human(q['asked_at'].astimezone(now.tzinfo), now)})")
    if cards:
        out.append("MENTIONED OR RELATED:")
        out += [render_card(card, now) for card in cards]
    loose = [h for h in semantic if h["source"] == "episode"]
    if loose:
        out.append("EARLIER, POSSIBLY RELATED:")
        out += [f"- {h['content']}" for h in loose[:3]]

    directory = [e for e in await sc.directory() if e["kind"] != "item" and e["id"] != sc.business_entity_id]
    if directory and len(directory) <= DIRECTORY_LIMIT:
        by_kind: dict[str, list[str]] = {}
        for e in directory:
            if sid(e["id"]) not in carded:
                by_kind.setdefault(e["kind"], []).append(f"{e['name']} [{sid(e['id'])}]")
        if by_kind:
            out.append("EVERYONE AND EVERYTHING ELSE I KNOW (use recall for details):")
            out += [f"- {kind}: " + ", ".join(names) for kind, names in sorted(by_kind.items())]
    elif directory:
        out.append(f"I know {len(directory)} people, places and things. Use recall to look any of them up.")
    heard = [m for m in mentions if m.get("heard")]
    if heard:
        out.append("LIKELY NAMES IN THIS MESSAGE (said one letter off a known name; use the known one, and if you save "
                   "anything with it the spelling is learned): " + "; ".join(
                       f"\"{m['heard']}\" -> {m['name']} [{sid(m['id'])}]" for m in heard))
    examples = await owner_examples(sc, text)
    if examples:
        out.append("HOW THIS OWNER SAID SIMILAR THINGS BEFORE, AND WHAT WAS DONE (follow their way of putting it):")
        out += examples
    if thread:
        out.append("RECENT CONVERSATION:")
        out += [f"{t['role']}: {t['text']}" for t in reversed(thread)]

    # A new owner: the assistant leads until the basics are in.
    if sc.seller.get("onboarded_at") is None:
        left = await getting_started(sc)
        # A question the owner put off today ("later", "not now") waits until tomorrow.
        later = await c.fetchval("select settings->'setup_later' from sellers where id = $1", sc.seller_id)
        later = json.loads(later) if isinstance(later, str) else (later or {})
        today = now.date().isoformat()
        left = [s for s in left if later.get(s["key"]) != today]
        if any(not s["done"] for s in left):
            out += interview_block(left)

    # How the owner last wrote, for a turn that has no words of theirs to mirror (a photo alone).
    writes_like = next((t["text"].split("\n[PHOTO")[0] for t in thread
                        if t["role"] == "owner" and not t["text"].startswith(("(", "[PHOTO"))), "")
    return {
        "text": "\n".join(out),
        "writes_like": writes_like,
        "mentions": mentions,
        "semantic": semantic,
        "cards": [card["id"] for card in cards],
        "stats": {
            "open_orders": totals["open_orders"], "pending_inr": totals["pending_inr"],
            "products": len(items), "known_nodes": len(directory), "thread_turns": len(thread),
            "open_questions": len(questions), "due_soon": len(due), "chars": sum(len(x) for x in out),
            # "late" means the embedding did not arrive within the budget and the turn went on without it.
            "meaning": meaning, "meaning_ms": meaning_ms,
        },
        "questions": [
            {"proposal_id": sid(q["proposal_id"]), "question": q["question"], "tool": q["tool_name"]} for q in questions
        ],
    }


def _at(day: Any, now: Any) -> Any:
    from datetime import datetime, time

    return datetime.combine(day, time(0, 0), now.tzinfo)


# ---------------------------------------------------------------------------
# What the graph page reads
# ---------------------------------------------------------------------------


async def graph_snapshot(sc: SellerCtx) -> dict[str, Any]:
    c = sc.conn
    nodes = await c.fetch(
        "select e.id, e.kind, e.name, e.aliases, e.phone, e.attributes, e.created_at,"
        " (e.embedding is not null) as embedded,"
        " (select count(*) from facts f where f.subject_entity_id = e.id and f.valid_to is null) as facts,"
        " (select count(*) from event_entities ee where ee.entity_id = e.id) as mentions,"
        " (select max(ev.occurred_at) from event_entities ee join events ev on ev.id = ee.event_id"
        "   where ee.entity_id = e.id) as last_touched,"
        " (select t.parent_event_id from events t where t.id = e.created_by_event_id) as created_turn"
        " from entities e where e.status = 'active' order by e.created_at")
    pending = {str(r["entity_id"]): r["pending_inr"] for r in await c.fetch(
        "select entity_id, pending_inr from pending_by_person")}
    edges = await c.fetch(
        "select e.id, e.from_entity_id, e.to_entity_id, e.relation, e.attributes, e.confidence, e.confirmed,"
        " e.created_at, (select t.parent_event_id from events t where t.id = e.source_event_id) as created_turn"
        " from edges e where e.valid_to is null order by e.created_at")
    orders = await c.fetch(
        "select o.id, o.order_no, o.customer_entity_id, o.status, o.total_inr, o.due_at, o.placed_at,"
        f" coalesce(b.balance_inr, 0) as balance_inr, {_LINES_SQL} as lines,"
        " (select array_agg(distinct i.entity_id) from order_lines ol join items i on i.id = ol.item_id"
        "   where ol.order_id = o.id) as item_entities"
        " from orders o left join order_balances b on b.order_id = o.id"
        " where o.status <> 'cancelled' order by o.placed_at desc limit 300")
    commitments = await c.fetch(
        "select id, kind, title, status, due_at, remind_at, about_entity_id, about_order_id, created_at"
        " from commitments where status in ('open', 'snoozed') order by coalesce(remind_at, due_at) limit 200")
    episodes = await c.fetch(
        "select id, period_start, summary, entity_ids, created_at from episodes order by period_start desc limit 30")
    layers = await c.fetchrow(
        "select (select count(*) from entities where status = 'active') as nodes,"
        " (select count(*) from edges where valid_to is null) as edges,"
        " (select count(*) from facts where valid_to is null) as facts,"
        " (select count(*) from facts where valid_to is not null) as facts_superseded,"
        " (select count(*) from vocabulary) as vocabulary,"
        " (select count(*) from items where active) as products,"
        " (select count(*) from orders) as orders,"
        " (select count(*) from orders where status not in ('delivered', 'cancelled')) as orders_open,"
        " (select count(*) from ledger) as ledger_rows,"
        " (select count(*) from commitments where status in ('open', 'snoozed')) as reminders_open,"
        " (select count(*) from calendar_days where status <> 'open' and day >= current_date) as calendar_marks,"
        " (select count(*) from thread_turns where expires_at > now()) as thread_turns,"
        " (select count(*) from episodes) as episodes,"
        " (select count(*) from events) as events,"
        " (select count(*) from events where kind = 'message_in') as turns,"
        " (select count(*) from proposals where decision = 'auto') as writes_auto,"
        " (select count(*) from proposals where decision = 'ask') as writes_asked,"
        " (select count(*) from pending_questions q join proposals p on p.id = q.proposal_id"
        "   where q.answered_at is null and p.outcome is null) as questions_open,"
        " (select count(*) from capability_requests) as capability_requests,"
        " (select count(*) from eval_cases where seller_id = app.current_seller_id()) as eval_cases,"
        " (select count(*) from entities where status = 'active' and embedding is not null) as nodes_embedded,"
        " (select count(*) from facts where valid_to is null and embedding is not null) as facts_embedded")
    return {
        "business_id": str(sc.business_entity_id),
        "nodes": [
            {**jsonable(dict(n)), "id": str(n["id"]), "pending_inr": jsonable(pending.get(str(n["id"]), 0))}
            for n in nodes
        ],
        "edges": [jsonable(dict(e)) for e in edges],
        "orders": [jsonable(dict(o)) for o in orders],
        "commitments": [jsonable(dict(cm)) for cm in commitments],
        "episodes": [jsonable(dict(ep)) for ep in episodes],
        "layers": jsonable(dict(layers)),
    }


async def node_detail(sc: SellerCtx, entity_id: str) -> dict[str, Any] | None:
    c = sc.conn
    row = await c.fetchrow(
        "select id, kind, name, aliases, phone, attributes, status, created_at, updated_at,"
        " (embedding is not null) as embedded from entities where id::text like $1",
        entity_id[:8] + "%" if len(entity_id) == 8 else entity_id)
    if row is None:
        return None
    eid = row["id"]
    cards = await entity_cards(sc, [eid])
    facts = await c.fetch(
        "select f.predicate, f.object_value, f.confidence, f.confirmed, f.valid_from, f.valid_to,"
        " (select t.parent_event_id from events t where t.id = f.source_event_id) as turn_id"
        " from facts f where f.subject_entity_id = $1 order by f.valid_to nulls first, f.valid_from desc limit 60", eid)
    edges = await c.fetch(
        "select e.id, e.relation, e.attributes, e.confidence, e.confirmed, e.created_at, e.from_entity_id,"
        " e.to_entity_id, a.name as from_name, b.name as to_name,"
        " (select t.parent_event_id from events t where t.id = e.source_event_id) as turn_id"
        " from edges e join entities a on a.id = e.from_entity_id join entities b on b.id = e.to_entity_id"
        " where e.valid_to is null and (e.from_entity_id = $1 or e.to_entity_id = $1) order by e.created_at", eid)
    orders = await c.fetch(
        "select o.id, o.order_no, o.status, o.total_inr, o.placed_at, o.due_at,"
        f" coalesce(b.balance_inr, 0) as balance_inr, {_LINES_SQL} as lines"
        " from orders o left join order_balances b on b.order_id = o.id"
        " where o.customer_entity_id = $1 order by o.placed_at desc limit 12", eid)
    ledger = await c.fetch(
        "select direction, amount_inr, category, method, occurred_at, note,"
        " (select order_no from orders o where o.id = l.order_id) as order_no"
        " from ledger_live l where counterparty_entity_id = $1 order by occurred_at desc limit 12", eid)
    mentions = await c.fetch(
        "select distinct on (turn.id) turn.id as turn_id, turn.occurred_at, turn.payload->>'text' as text, ee.role"
        " from event_entities ee join events call on call.id = ee.event_id"
        " join events turn on turn.id = coalesce(call.parent_event_id, call.id)"
        " where ee.entity_id = $1 order by turn.id, turn.occurred_at desc", eid)
    episodes = await c.fetch(
        "select period_start, summary from episodes where $1 = any(entity_ids) order by period_start desc limit 5", eid)
    return {
        "node": jsonable(dict(row)),
        "card": jsonable(cards[0]) if cards else None,
        "facts": [jsonable(dict(f)) for f in facts],
        "edges": [jsonable(dict(e)) for e in edges],
        "orders": [jsonable(dict(o)) for o in orders],
        "ledger": [jsonable(dict(x)) for x in ledger],
        "mentions": sorted([jsonable(dict(m)) for m in mentions], key=lambda m: m["occurred_at"], reverse=True)[:15],
        "episodes": [jsonable(dict(ep)) for ep in episodes],
    }


async def recent_turns(sc: SellerCtx, limit: int = 40) -> list[dict[str, Any]]:
    rows = await sc.conn.fetch(
        "select t.id, t.occurred_at, t.channel, t.payload->>'text' as text,"
        " (select r.payload->>'text' from events r where r.parent_event_id = t.id and r.kind = 'reply_out'"
        "   order by r.occurred_at desc limit 1) as reply,"
        " (select count(*) from events k where k.parent_event_id = t.id and k.kind = 'tool_call') as tool_calls,"
        " (select jsonb_agg(jsonb_build_object('tool', k.payload->>'tool', 'status', coalesce("
        "    (select r.payload->>'status' from events r where r.parent_event_id = k.id and r.kind = 'tool_result'"
        "     limit 1), 'running')) order by k.occurred_at)"
        "   from events k where k.parent_event_id = t.id and k.kind = 'tool_call') as tools,"
        " (select array_agg(distinct ee.entity_id) from events k join event_entities ee on ee.event_id = k.id"
        "   where k.parent_event_id = t.id) as entities,"
        # What a map or web lookup found, so the screen can show the cards and sources again later.
        " (select r.payload->'result'->'_display' from events k join events r on r.parent_event_id = k.id"
        "   where k.parent_event_id = t.id and k.kind = 'tool_call' and r.kind = 'tool_result'"
        "   and k.payload->>'tool' = 'find_nearby' and r.payload->>'status' = 'ok'"
        "   order by r.occurred_at desc limit 1) as places,"
        " (select r.payload->'result'->'_display' || jsonb_build_object('as_of', r.payload->'result'->'as_of')"
        "   from events k join events r on r.parent_event_id = k.id"
        "   where k.parent_event_id = t.id and k.kind = 'tool_call' and r.kind = 'tool_result'"
        "   and k.payload->>'tool' = 'look_up' and r.payload->>'status' = 'ok'"
        "   and (r.payload->'result'->>'from_the_web')::boolean"
        "   order by r.occurred_at desc limit 1) as sources"
        " from events t where t.kind = 'message_in' order by t.occurred_at desc limit $1", limit)
    return [jsonable(dict(r)) for r in rows]


async def turn_trace(sc: SellerCtx, turn_id: str) -> dict[str, Any] | None:
    c = sc.conn
    turn = await c.fetchrow(
        "select id, occurred_at, channel, payload from events where id = $1 and kind = 'message_in'", turn_id)
    if turn is None:
        return None
    children = await c.fetch(
        "select id, occurred_at, kind, actor, payload, model, tokens_in, tokens_out, cost_inr from events"
        " where parent_event_id = $1 order by occurred_at, id", turn_id)
    call_ids = [ch["id"] for ch in children if ch["kind"] == "tool_call"]
    results = {str(r["parent_event_id"]): r for r in await c.fetch(
        "select parent_event_id, payload from events where parent_event_id = any($1::uuid[]) and kind = 'tool_result'",
        call_ids)}
    touched = await c.fetch(
        "select ee.event_id, ee.entity_id, ee.role, e.name, e.kind from event_entities ee"
        " join entities e on e.id = ee.entity_id where ee.event_id = any($1::uuid[])", call_ids)
    proposals = {str(p["event_id"]): p for p in await c.fetch(
        "select event_id, id, risk, confidence, decision, outcome from proposals where event_id = any($1::uuid[])",
        call_ids)}
    edges = await c.fetch(
        "select id from edges where source_event_id = any($1::uuid[])", call_ids)
    touched_by: dict[str, list[dict[str, Any]]] = {}
    for t in touched:
        touched_by.setdefault(str(t["event_id"]), []).append(
            {"id": str(t["entity_id"]), "name": t["name"], "kind": t["kind"], "role": t["role"]})
    steps, context, reply = [], None, None
    for ch in children:
        if ch["kind"] == "context":
            context = ch["payload"]
        elif ch["kind"] == "reply_out":
            reply = {"text": ch["payload"].get("text"), "model": ch["model"], "tokens_in": ch["tokens_in"],
                     "tokens_out": ch["tokens_out"], "cost_inr": jsonable(ch["cost_inr"]),
                     "ms": ch["payload"].get("ms"), "at": jsonable(ch["occurred_at"]),
                     "llm_calls": ch["payload"].get("llm_calls"), "tokens_cached": ch["payload"].get("tokens_cached"),
                     "timing": ch["payload"].get("timing"), "guard": ch["payload"].get("guard")}
        elif ch["kind"] == "tool_call":
            res = results.get(str(ch["id"]))
            prop = proposals.get(str(ch["id"]))
            steps.append({
                "id": str(ch["id"]), "tool": ch["payload"].get("tool"), "args": ch["payload"].get("args"),
                "status": res["payload"].get("status") if res else "running",
                "ms": res["payload"].get("ms") if res else None,
                "result": res["payload"].get("result") if res else None,
                "touched": touched_by.get(str(ch["id"]), []),
                "proposal": {"id": sid(prop["id"]), "risk": prop["risk"], "confidence": jsonable(prop["confidence"]),
                             "decision": prop["decision"], "outcome": prop["outcome"]} if prop else None,
            })
    entity_ids = _unique(t["entity_id"] for t in touched)
    return {
        "id": str(turn["id"]), "at": jsonable(turn["occurred_at"]), "channel": turn["channel"],
        "text": turn["payload"].get("text"), "heard": turn["payload"].get("stt"),
        "context": context, "steps": steps, "reply": reply,
        "entities": entity_ids, "edges": [str(e["id"]) for e in edges],
    }
