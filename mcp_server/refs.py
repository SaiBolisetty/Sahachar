"""Turning what a caller said ("Sai", "#12", "3f2a9c1b") into exactly one row, or an
honest "which one?"."""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Iterable

from .lexicon import same_thing
from .registry import SellerCtx, ToolProblem
from .util import clean_id, fold, inr, looks_like_id, sid, similar

BUSINESS_WORDS = {"business", "my business", "me", "self", "owner", "shop", "naa business", "mana business"}
NOT_A_PARTY = ("item", "material", "place", "batch")


async def match_entities(
    sc: SellerCtx, ref: str, kinds: Iterable[str] | None = None, exclude: Iterable[str] | None = None
) -> tuple[list[dict[str, Any]], str]:
    """Returns (matches, how) where how is id | exact | partial | fuzzy | lexicon | none."""
    ref = (ref or "").strip()
    if not ref:
        return [], "none"
    kinds_set = {k.lower() for k in kinds} if kinds else None
    exclude_set = {k.lower() for k in exclude} if exclude else set()

    def allowed(e: dict[str, Any]) -> bool:
        return (kinds_set is None or e["kind"] in kinds_set) and e["kind"] not in exclude_set

    directory = await sc.directory()
    if looks_like_id(ref):
        prefix = clean_id(ref)
        hits = [e for e in directory if str(e["id"]).startswith(prefix[:8]) and (len(prefix) == 8 or str(e["id"]) == prefix)]
        return hits, "id" if hits else "none"
    if ref.lower() in BUSINESS_WORDS:
        return [e for e in directory if e["id"] == sc.business_entity_id], "exact"

    f = fold(ref)
    candidates = [e for e in directory if allowed(e)]
    exact = [e for e in candidates if fold(e["name"]) == f or any(fold(a) == f for a in e["aliases"])]
    if exact:
        return exact, "exact"
    # A loose match must never land on the business itself: in "Sai Pickles", "Sai" is a person.
    candidates = [e for e in candidates if e["id"] != sc.business_entity_id]
    partial = [e for e in candidates if f in fold(e["name"]).split() or fold(e["name"]).startswith(f + " ")]
    if partial:
        return partial, "partial"
    # Spelling may be loose, numbers may not: "250g" is never a fuzzy match for "500g".
    ref_digits = re.findall(r"\d+", ref)
    scored = []
    for e in candidates:
        names = [n for n in (e["name"], *e["aliases"])
                 if not (ref_digits and re.findall(r"\d+", n) and re.findall(r"\d+", n) != ref_digits)]
        best = max((similar(ref, n) for n in names), default=0.0)
        if best >= 0.84:
            scored.append((best, e))
    scored.sort(key=lambda x: -x[0])
    if scored:
        return [e for _, e in scored[:5]], "fuzzy"
    # The same thing in another language: "lemon pickle" for the item saved as "Nimmakaya 500g".
    # Only things are found this way; a person called Sona is not "gold". Sizes stay apart.
    found = [
        e for e in candidates
        if e["kind"] not in ("person", "business")
        and not (ref_digits and re.findall(r"\d+", e["name"]) and re.findall(r"\d+", e["name"]) != ref_digits)
        and any(same_thing(ref, n) for n in (e["name"], *e["aliases"]))
    ]
    if found:
        sized = [e for e in found if re.findall(r"\d+", e["name"]) == ref_digits] if ref_digits else []
        return (sized or found)[:5], "lexicon"
    return [], "none"


async def pending_for(sc: SellerCtx, entity_ids: list[Any]) -> dict[str, Decimal]:
    rows = await sc.conn.fetch(
        "select entity_id, pending_inr from pending_by_person where entity_id = any($1::uuid[])", entity_ids
    )
    return {str(r["entity_id"]): r["pending_inr"] for r in rows}


async def describe_candidates(sc: SellerCtx, entities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pending = await pending_for(sc, [e["id"] for e in entities])
    last = await sc.conn.fetch(
        "select distinct on (customer_entity_id) customer_entity_id, order_no, placed_at, total_inr"
        " from orders where customer_entity_id = any($1::uuid[]) order by customer_entity_id, placed_at desc",
        [e["id"] for e in entities],
    )
    last_by = {str(r["customer_entity_id"]): r for r in last}
    out = []
    for e in entities:
        row = last_by.get(str(e["id"]))
        out.append({
            "id": sid(e["id"]), "kind": e["kind"], "name": e["name"], "aliases": e["aliases"],
            "pending": inr(pending.get(str(e["id"]), 0)),
            "last_order": f"#{row['order_no']} on {row['placed_at']:%d %b}, {inr(row['total_inr'])}" if row else None,
        })
    return out


async def pick_entity(
    sc: SellerCtx,
    ref: str,
    *,
    kinds: Iterable[str] | None = None,
    exclude: Iterable[str] | None = None,
    what: str = "person",
    prefer_pending: bool = False,
    required: bool = True,
) -> tuple[dict[str, Any] | None, str | None]:
    """Exactly one node, or None when nothing matches and it is not required.

    Returns (entity, note). The note is an assumption the owner should hear, for example
    when "Sai" was resolved to the only Sai who owes money. Raises an `ambiguous` problem
    when several nodes fit and nothing separates them.
    """
    matches, how = await match_entities(sc, ref, kinds, exclude)
    if not matches:
        if required:
            raise ToolProblem("not_found", f"I don't know any {what} called '{ref}'.")
        return None, None
    if len(matches) == 1:
        e = matches[0]
        note = f"Matched '{ref}' to {e['name']}." if how == "fuzzy" else None
        return e, note
    if prefer_pending:
        pending = await pending_for(sc, [e["id"] for e in matches])
        owing = [e for e in matches if pending.get(str(e["id"]), 0) > 0]
        if len(owing) == 1:
            e = owing[0]
            return e, f"Took '{ref}' to mean {e['name']}, the only one with money pending."
    raise ToolProblem(
        "ambiguous",
        f"More than one {what} matches '{ref}'. Ask the owner which one, then call again with the id.",
        candidates=await describe_candidates(sc, matches),
    )


_ORDER_NO = re.compile(r"^(?:order\s*)?#?\s*(\d{1,6})$", re.I)


async def pick_order(
    sc: SellerCtx, ref: str | None = None, customer_id: Any = None, open_only: bool = True
) -> dict[str, Any]:
    base = (
        "select o.id, o.order_no, o.customer_entity_id, o.status, o.placed_at, o.due_at, o.subtotal_inr,"
        " o.discount_inr, o.delivery_inr, o.total_inr, o.notes, c.name as customer_name,"
        " coalesce(b.balance_inr, 0) as balance_inr"
        " from orders o left join entities c on c.id = o.customer_entity_id"
        " left join order_balances b on b.order_id = o.id"
    )
    if ref:
        ref = ref.strip()
        m = _ORDER_NO.match(ref)
        if m:
            row = await sc.conn.fetchrow(base + " where o.order_no = $1", int(m.group(1)))
        elif looks_like_id(ref):
            row = await sc.conn.fetchrow(base + " where o.id::text like $1", clean_id(ref)[:8] + "%")
        else:
            row = None
        if row is None:
            raise ToolProblem("not_found", f"There is no order '{ref}'.")
        return dict(row)
    if customer_id is None:
        raise ToolProblem("invalid", "Say which order: give the order number or the customer.")
    cond = " where o.customer_entity_id = $1"
    if open_only:
        cond += " and o.status not in ('delivered', 'cancelled')"
    rows = await sc.conn.fetch(base + cond + " order by o.placed_at desc limit 6", customer_id)
    if not rows:
        raise ToolProblem("not_found", "That customer has no open order.")
    if len(rows) > 1:
        raise ToolProblem(
            "ambiguous",
            "That customer has more than one open order. Ask which one, then call again with the order number.",
            candidates=[
                {"order": f"#{r['order_no']}", "status": r["status"], "total": inr(r["total_inr"]),
                 "placed": f"{r['placed_at']:%d %b}"} for r in rows
            ],
        )
    return dict(rows[0])


async def pick_commitment(sc: SellerCtx, ref: str) -> dict[str, Any]:
    ref = (ref or "").strip()
    cols = ("id, kind, title, details, about_entity_id, about_order_id, due_at, remind_at, recurrence, status,"
            " rests_on, scale_of, scale_count, uses, lead_seconds")
    if looks_like_id(ref):
        row = await sc.conn.fetchrow(f"select {cols} from commitments where id::text like $1", clean_id(ref)[:8] + "%")
        if row:
            return dict(row)
    rows = await sc.conn.fetch(
        f"select {cols} from commitments where status in ('open', 'snoozed') order by created_at desc limit 100"
    )
    f = fold(ref)
    scored = sorted(
        ((1.0 if f and f in fold(r["title"]) else similar(ref, r["title"]), r) for r in rows), key=lambda x: -x[0]
    )
    good = [r for s, r in scored if s >= 0.6]
    if not good:
        raise ToolProblem("not_found", f"No open reminder or task matches '{ref}'.")
    if len(good) > 1 and scored[0][0] < 1.0:
        raise ToolProblem(
            "ambiguous", "More than one open reminder or task matches. Ask which one.",
            candidates=[{"id": sid(r["id"]), "title": r["title"]} for r in good[:5]],
        )
    return dict(good[0])


async def tied_with(sc: SellerCtx, entity: dict[str, Any]) -> list[dict[str, Any]]:
    """Other nodes that the owner's words in this turn fit just as well as `entity`.

    The model sees the whole context and may pass "Sai Kumar" when the owner only said
    "Sai". That is the model choosing for the owner. This looks at what was actually said.
    """
    mentions = await sc.turn_mentions()
    mine = next((m for m in mentions if m["id"] == str(entity["id"])), None)
    if mine is None:
        return []
    word = (fold(mine["matched"]).split() or [""])[0]
    return [
        m for m in mentions
        if m["id"] != mine["id"] and m["kind"] == mine["kind"] and abs(m["score"] - mine["score"]) < 0.05
        and (fold(m["matched"]).split() or [""])[0] == word
    ]


async def check_choice(
    sc: SellerCtx, entity: dict[str, Any], *, pending_breaks_tie: bool
) -> tuple[str | None, str | None]:
    """Returns (reason_to_ask, note). If the owner's words fit several people, either a
    fact separates them (exactly one owes money) and we say so, or we ask."""
    others = await tied_with(sc, entity)
    if not others:
        return None, None
    names = " or ".join(o["name"] for o in others)
    if pending_breaks_tie:
        pending = await pending_for(sc, [entity["id"], *[o["id"] for o in others]])
        if pending.get(str(entity["id"]), 0) > 0 and not any(pending.get(o["id"], 0) > 0 for o in others):
            return None, f"Took this to be {entity['name']}, the only one with money pending, not {names}."
    return f"what you said could also mean {names}", None
