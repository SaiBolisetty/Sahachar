"""Corrections: fixing or removing a money entry, and undoing the last thing saved.

Money is never deleted. A wrong entry is marked void and stays in the history; the right one,
if there is one, is saved fresh through the same code as any other payment and points back at
what it replaced. An undo is a change of its own: logged, confirmable, and itself undoable
for money.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any, Awaitable, Callable, Literal

from pydantic import BaseModel, Field

from ..policy import Plan, applier, planner, submit
from ..refs import NOT_A_PARTY, pick_entity
from ..registry import SellerCtx, ToolProblem, tool
from ..timeparse import human
from ..util import clean_id, inr, looks_like_id
from .commerce_tools import D, RecordMoneyArgs, apply_record_money, apply_set_item, plan_record_money
from .memory_tools import conf

# One payment can be several ledger rows: part against one order, part against another, the
# rest as an advance. They share the event they were saved under, and are corrected together.
_PAYMENTS = (
    "select coalesce(l.source_event_id, l.id) as grp, l.counterparty_entity_id as party_id, max(e.name) as who,"
    " l.direction, sum(l.amount_inr) as amount, min(l.occurred_at) as occurred_at, max(l.created_at) as created_at,"
    " array_agg(l.id) as ids, array_agg(l.order_id) as order_ids, max(l.category) as category,"
    " max(l.method) as method, max(l.note) as note"
    " from ledger_live l left join entities e on e.id = l.counterparty_entity_id"
)


class CorrectMoneyArgs(BaseModel):
    entry: str | None = Field(None, description=(
        "The entry's id, from compute(kind=payments). Without it, say which payment: counterparty and "
        "was_inr. With none of the three it means the last money entry saved in this conversation."))
    counterparty: str | None = Field(None, description="Who the wrong entry was saved against.")
    was_inr: float | None = Field(None, gt=0, description="The amount as it was saved.")
    remove: bool = Field(False, description="True when the entry should not exist at all.")
    amount_inr: float | None = Field(None, gt=0, description="The right amount.")
    direction: Literal["in", "out"] | None = Field(None, description="The right direction, if it was saved the wrong way round.")
    counterparty_to: str | None = Field(None, description="The right person, if it was saved against the wrong one.")
    category: str | None = None
    method: str | None = None
    confidence: float = conf()


async def find_payment(sc: SellerCtx, a: CorrectMoneyArgs) -> tuple[dict[str, Any], int]:
    """The payment meant, and how many others fit the same description."""
    c = sc.conn
    if a.entry:
        if not looks_like_id(a.entry):
            raise ToolProblem("invalid", "That is not an entry id. compute(kind=payments) lists entries with their ids.")
        rows = await c.fetch(
            _PAYMENTS + " where coalesce(l.source_event_id, l.id) = (select coalesce(source_event_id, id) from"
            " ledger_live where id::text like $1 limit 1) group by 1, 2, l.direction", clean_id(a.entry)[:8] + "%")
    else:
        party = None
        if a.counterparty:
            party, _ = await pick_entity(sc, a.counterparty, exclude=(*NOT_A_PARTY, "business"), what="person",
                                         prefer_pending=True)
        here = party is None and a.was_inr is None       # nothing to go on: the last one in this conversation
        rows = await c.fetch(
            _PAYMENTS + " where ($1::uuid is null or l.counterparty_entity_id = $1)"
            " and (not $2::boolean or exists (select 1 from events ev where ev.id = l.source_event_id"
            "      and ev.thread_key = $3 and ev.occurred_at > now() - interval '24 hours'))"
            " group by 1, 2, l.direction having ($4::numeric is null or sum(l.amount_inr) = $4"
            "      or $4 = any(array_agg(l.amount_inr)))"
            " order by max(l.created_at) desc limit 5",
            party["id"] if party else None, here, sc.thread_key, D(a.was_inr) if a.was_inr else None)
    if not rows:
        raise ToolProblem("not_found", "I cannot find that money entry. compute(kind=payments) lists entries with "
                          "their ids; ask the owner which one they mean.")
    return dict(rows[0]), len(rows)


def describe(p: dict[str, Any], sc: SellerCtx) -> str:
    who = (" from " if p["direction"] == "in" else " to ") + p["who"] if p["who"] else ""
    return f"{inr(p['amount'])} {'received' if p['direction'] == 'in' else 'paid out'}{who} on " \
           f"{p['occurred_at'].astimezone(sc.now.tzinfo):%d %b}"


@planner("correct_money", CorrectMoneyArgs)
async def plan_correct_money(sc: SellerCtx, a: CorrectMoneyArgs) -> Plan:
    payment, alike = await find_payment(sc, a)
    reasons: list[str] = []
    if alike > 1 and (a.counterparty or a.was_inr):      # a description that fits several, not "the last one"
        reasons.append(f"{alike} entries fit that description, and I took the latest one")
    if sc.now - payment["occurred_at"].astimezone(sc.now.tzinfo) > timedelta(days=2):
        reasons.append("this entry is more than two days old, so I am checking before I change it")
    changes: list[str] = []
    fresh: dict[str, Any] | None = None
    if not a.remove:
        orders = {o for o in payment["order_ids"] if o is not None}
        order_no = None
        if len(orders) == 1 and len(payment["ids"]) == 1 and not a.counterparty_to:
            order_no = await sc.conn.fetchval("select order_no from orders where id = $1", next(iter(orders)))
        fresh = {
            "direction": a.direction or payment["direction"], "amount_inr": float(a.amount_inr or payment["amount"]),
            "counterparty": a.counterparty_to or (str(payment["party_id"]) if payment["party_id"] else None),
            "order": str(order_no) if order_no else None, "method": a.method or payment["method"],
            "note": payment["note"], "occurred": f"{payment['occurred_at'].astimezone(sc.now.tzinfo):%Y-%m-%d}",
            "category": a.category or (None if payment["category"] == "advance" else payment["category"]),
            "confidence": 1.0,
        }
        if a.amount_inr and D(a.amount_inr) != payment["amount"]:
            changes.append(f"amount {inr(payment['amount'])} to {inr(a.amount_inr)}")
        if a.direction and a.direction != payment["direction"]:
            changes.append("money received to money paid out" if a.direction == "out" else "money paid out to money received")
        if a.counterparty_to:
            changes.append(f"{payment['who'] or 'nobody named'} to {a.counterparty_to.strip()}")
        if a.category and a.category != payment["category"]:
            changes.append(f"{payment['category'] or 'no category'} to {a.category}")
        if a.method and a.method != payment["method"]:
            changes.append(f"paid by {a.method}")
        if not changes:
            raise ToolProblem("invalid", "Say what is wrong with the entry: the amount, the direction, the person, "
                              "what it was for, or that it should be removed.")
    summary = (f"Remove the entry of {describe(payment, sc)}. It stays in the history, marked as a mistake"
               if a.remove else f"Correct the entry of {describe(payment, sc)}: " + "; ".join(changes))
    return Plan("correct_money", "money", summary, {
        "ids": [str(i) for i in payment["ids"]], "was": describe(payment, sc), "fresh": fresh}, reasons)


@applier("correct_money")
async def apply_correct_money(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    c = sc.conn
    voided = await c.fetch(
        "update ledger set voided_at = now(), voided_event_id = $2 where id = any($1::uuid[]) and voided_at is null"
        " returning id, counterparty_entity_id", d["ids"], sc.call_event_id)
    if not voided:
        raise ToolProblem("invalid", "That entry was already corrected or removed.")
    sc.touch(*[r["counterparty_entity_id"] for r in voided if r["counterparty_entity_id"]])
    out: dict[str, Any] = {"was": d["was"], "removed": d["fresh"] is None}
    if d["fresh"] is not None:
        # Saved the way any payment is, now that the wrong entry no longer counts: the same
        # rules decide which order it pays off and what is left over as an advance.
        inner = await plan_record_money(sc, RecordMoneyArgs(**d["fresh"]))
        out.update(await apply_record_money(sc, inner.data))
        await c.execute(
            "update ledger set replaces_id = $2 where source_event_id = $1 and voided_at is null and replaces_id is null",
            sc.call_event_id, voided[0]["id"])
        if inner.ask_reasons or inner.notes:
            out["notes"] = [*inner.ask_reasons, *inner.notes]
    return out


@tool(
    "correct_money", model=CorrectMoneyArgs, kind="write",
    description="""Fix a money entry that was saved wrong, or remove one that should not exist: the wrong
    amount, received instead of paid, the wrong person, the wrong category. Use it when the owner says a
    payment or expense is wrong ("500 kaadu 300", "adi Sunitha ichindi, Lakshmi kaadu", "aa payment
    teesey"). The old entry is kept in the history as a mistake. To see entries and their ids, call
    compute with kind payments.""",
)
async def correct_money(sc: SellerCtx, a: CorrectMoneyArgs) -> dict[str, Any]:
    return await submit(sc, await plan_correct_money(sc, a), a.confidence, a)


# ---------------------------------------------------------------------------
# undo_last: take back the last thing saved in this conversation
# ---------------------------------------------------------------------------

Inverse = Callable[[SellerCtx, Any, dict[str, Any]], Awaitable[None]]


async def _undo_money(sc: SellerCtx, event_id: Any, plan: dict[str, Any]) -> None:
    await sc.conn.execute(
        "update ledger set voided_at = now(), voided_event_id = $2 where source_event_id = $1 and voided_at is null",
        event_id, sc.call_event_id)


async def _undo_correction(sc: SellerCtx, event_id: Any, plan: dict[str, Any]) -> None:
    await _undo_money(sc, event_id, plan)       # the corrected entry goes, and the original counts again
    await sc.conn.execute(
        "update ledger set voided_at = null, voided_event_id = null where voided_event_id = $1", event_id)


async def _undo_order(sc: SellerCtx, event_id: Any, plan: dict[str, Any]) -> None:
    orders = [r["id"] for r in await sc.conn.fetch("select id from orders where source_event_id = $1", event_id)]
    # An advance that was set against the order becomes a free advance again.
    await sc.conn.execute(
        "update ledger set order_id = null where order_id = any($1::uuid[]) and category = 'advance'", orders)
    await sc.conn.execute("update orders set status = 'cancelled' where id = any($1::uuid[])", orders)


async def _undo_commitment(sc: SellerCtx, event_id: Any, plan: dict[str, Any]) -> None:
    gone = await sc.conn.fetch(
        "update commitments set status = 'cancelled' where created_from_event_id = $1 returning id", event_id)
    await sc.conn.execute(
        "update scheduled_jobs set status = 'cancelled' where status = 'queued' and commitment_id = any($1::uuid[])",
        [r["id"] for r in gone])
    # The count it was worked out for, if this reminder is what first put it on record.
    await sc.conn.execute("update facts set valid_to = now() where source_event_id = $1 and valid_to is null", event_id)


async def _undo_stock(sc: SellerCtx, event_id: Any, plan: dict[str, Any]) -> None:
    await sc.conn.execute(
        "insert into stock_moves (seller_id, material_entity_id, direction, qty, unit, reason, source_event_id)"
        " select seller_id, material_entity_id, case direction when 'in' then 'out' else 'in' end, qty, unit, 'undo', $2"
        " from stock_moves where source_event_id = $1", event_id, sc.call_event_id)
    await _undo_money(sc, event_id, plan)
    if plan.get("rework"):                  # reminders that moved with the stock go back with it
        from .time_tools import apply_rework
        await apply_rework(sc, plan["rework"], back=True)


async def _undo_item(sc: SellerCtx, event_id: Any, plan: dict[str, Any]) -> None:
    if plan.get("item_id") is None:             # the product was new: it is no longer offered
        await sc.conn.execute(
            "update items set active = false where entity_id in"
            " (select id from entities where created_by_event_id = $1 and kind = 'item')", event_id)
    elif plan.get("price") != plan.get("old_price") and plan.get("old_price") is not None:
        await apply_set_item(sc, {**plan, "aliases": [], "active": None, "photos": None, "description_changed": False,
                                  "attributes": {}, "price": plan["old_price"], "old_price": plan["price"]})
    await sc.directory(refresh=True)


async def _undo_fact(sc: SellerCtx, event_id: Any, plan: dict[str, Any]) -> None:
    ended = await sc.conn.fetch(
        "update facts set valid_to = now() where source_event_id = $1 and valid_to is null returning id", event_id)
    await sc.conn.execute(
        "update facts set valid_to = null, superseded_by = null where superseded_by = any($1::uuid[])",
        [r["id"] for r in ended])
    if plan.get("rework"):                  # reminders that moved with the number go back with it
        from .time_tools import apply_rework
        await apply_rework(sc, plan["rework"], back=True)


async def _undo_entity(sc: SellerCtx, event_id: Any, plan: dict[str, Any]) -> None:
    await sc.conn.execute("update entities set status = 'archived' where created_by_event_id = $1", event_id)
    await sc.directory(refresh=True)


async def _undo_share(sc: SellerCtx, event_id: Any, plan: dict[str, Any]) -> None:
    if plan.get("change_id"):       # a list that was changed goes back to what it said
        before = plan.get("before") or {}
        await sc.conn.execute("update shared_views set title = $2, spec = $3, note = $4 where id = $1",
                              plan["change_id"], before.get("title"), before.get("spec"), before.get("note"))
        return
    await sc.conn.execute(
        "update shared_views set revoked_at = now() where source_event_id = $1 and revoked_at is null", event_id)


INVERSES: dict[str, Inverse] = {
    "record_money": _undo_money, "correct_money": _undo_correction, "record_order": _undo_order,
    "schedule_commitment": _undo_commitment, "record_stock_move": _undo_stock, "set_item": _undo_item,
    "remember_fact": _undo_fact, "remember_entity": _undo_entity, "share_list": _undo_share,
}
NOT_CHANGES = ["confirm", "request_capability", "undo_last", "notice_facts"]
MONEY_TOOLS = {"record_money", "correct_money", "record_order", "record_stock_move"}


class UndoArgs(BaseModel):
    confidence: float = conf()


@planner("undo_last", UndoArgs)
async def plan_undo_last(sc: SellerCtx, a: UndoArgs) -> Plan:
    c = sc.conn
    last = await c.fetchrow(
        "select p.id, p.tool_name, p.validation, p.result, p.applied_event_id, p.decided_at from proposals p"
        " join events e on e.id = p.event_id where e.thread_key = $1 and p.applied_event_id is not null"
        " and p.outcome in ('executed', 'approved', 'edited') and p.tool_name <> all($2::text[])"
        " order by p.decided_at desc limit 1", sc.thread_key, NOT_CHANGES)
    if last is None:
        raise ToolProblem("not_found", "Nothing saved in this conversation is left to undo.")
    tool_name, stored = last["tool_name"], last["validation"] or {}
    what = stored.get("summary") or tool_name
    created_nothing = tool_name == "remember_entity" and not (last["result"] or {}).get("created")
    if tool_name not in INVERSES or created_nothing:
        raise ToolProblem("invalid", f"The last thing saved was: {what}. That kind of change is not undone in one "
                          "step. Ask the owner what it should be instead and make that change.")
    if tool_name == "record_order" and await c.fetchval(
            "select 1 from ledger_live l join orders o on o.id = l.order_id where o.source_event_id = $1"
            " and l.category <> 'advance' limit 1", last["applied_event_id"]):
        raise ToolProblem("invalid", f"The last thing saved was: {what}. A payment has been recorded against it "
                          "since, so it is not undone in one step. Correct the payment first, or cancel the order.")
    reasons = []
    if sc.now - last["decided_at"].astimezone(sc.now.tzinfo) > timedelta(minutes=30):
        reasons.append(f"this was saved {human(last['decided_at'].astimezone(sc.now.tzinfo), sc.now)}, "
                       "so I am checking before I undo it")
    return Plan("undo_last", "money" if tool_name in MONEY_TOOLS else "low", f"Undo: {what}", {
        "proposal_id": str(last["id"]), "tool": tool_name, "applied_event_id": str(last["applied_event_id"]),
        "plan": stored.get("plan") or {}, "what": what}, reasons)


@applier("undo_last")
async def apply_undo_last(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    still = await sc.conn.fetchval(
        "update proposals set outcome = 'undone' where id = $1 and outcome in ('executed', 'approved', 'edited')"
        " returning id", d["proposal_id"])
    if still is None:
        raise ToolProblem("invalid", "That was already undone.")
    await INVERSES[d["tool"]](sc, d["applied_event_id"], d["plan"])
    return {"undone": d["what"]}


@tool(
    "undo_last", model=UndoArgs, kind="write",
    description="""Take back the last thing saved in this conversation, when the owner says it was a
    mistake without saying what it should be instead ("adi tappu, teesey", "undo", "galat hai, hata do").
    Code finds what was saved last and reverses it. Call it again to go one step further back. When the
    owner says what it should be instead, make that change directly: correct_money for money,
    update_order, update_commitment, set_item, remember_fact.""",
)
async def undo_last(sc: SellerCtx, a: UndoArgs) -> dict[str, Any]:
    return await submit(sc, await plan_undo_last(sc, a), a.confidence, a)
