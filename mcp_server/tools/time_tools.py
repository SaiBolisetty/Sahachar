"""Time tools: schedule_commitment, update_commitment, set_calendar.

"Repu Sai ki dabbulu gurthu chey" lands here: the relative day is resolved in the seller's
timezone, "Sai" is resolved against the graph, and the pending amount is looked up, not guessed.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from dateutil.relativedelta import relativedelta
from pydantic import BaseModel, Field

from ..memory import give_role, link_to_business, queue_embed
from ..policy import Plan, applier, planner, submit
from ..refs import NOT_A_PARTY, check_choice, pick_commitment, pick_entity, pick_order
from ..registry import SellerCtx, ToolProblem, tool
from ..timeparse import WhenError, human, parse_when
from ..util import inr, qty_str, sid
from .commerce_tools import create_node
from .memory_tools import ROLE_KINDS, conf, norm_key

REPEATS = {"daily": "daily", "everyday": "daily", "every_day": "daily", "weekly": "weekly", "every_week": "weekly",
           "monthly": "monthly", "every_month": "monthly", "yearly": "yearly", "every_year": "yearly"}
MONEY_KINDS = ("collect", "payment", "pending", "dabbulu", "money")


def next_occurrence(at: datetime, recurrence: str) -> datetime | None:
    step = {"daily": relativedelta(days=1), "weekly": relativedelta(weeks=1),
            "monthly": relativedelta(months=1), "yearly": relativedelta(years=1)}.get(recurrence)
    return at + step if step else None


async def queue_reminder(sc: SellerCtx, commitment_id: Any, run_at: datetime) -> None:
    await sc.conn.execute(
        "update scheduled_jobs set status = 'cancelled' where commitment_id = $1 and status = 'queued'", commitment_id)
    await sc.conn.execute(
        "insert into scheduled_jobs (seller_id, run_at, job_type, commitment_id) values ($1, $2, 'send_reminder', $3)",
        sc.seller_id, run_at, commitment_id)


# ---------------------------------------------------------------------------
# schedule_commitment
# ---------------------------------------------------------------------------


class ScheduleArgs(BaseModel):
    kind: str = Field("reminder", description="reminder, todo, collect (money someone owes the owner), pay (money "
                                              "the owner owes), deliver, follow_up, call, or any other word.")
    title: str = Field(description="What to do or remember, short, in the owner's own language.")
    when: str | None = Field(None, description="When it is due. Pass the owner's own words or a date, do not "
                                               "calculate: tomorrow, repu, ellundi, sunday 6pm, +3d, 2026-11-07 18:00.")
    remind: str | None = Field(None, description="When to send the reminder, if different from when.")
    about: str | None = Field(None, description="The one person or thing it is about, by name or id. Someone "
                                                "not seen before is saved automatically. Leave empty when it is "
                                                "about several things or about stock in general.")
    about_kind: str | None = Field(None, description="If `about` is new: what they are (customer, supplier, "
                                                     "helper, person, place). Default person.")
    about_order: str | None = Field(None, description="Order number it is about, if any.")
    details: str | None = None
    repeat: str | None = Field(None, description="daily, weekly, monthly or yearly. Leave empty for once.")
    rests_on: str | None = Field(None, description=(
        "When the time was worked out from numbers that can change, those numbers in one line: '25 kg rice "
        "and 25 kg potato feed 10 people for 5 days'. It is shown to you again later, so the time can be "
        "worked out afresh when a number changes."))
    count: float | None = Field(None, gt=0, description="With rests_on: how many people or things the time was "
                                                        "worked out for (10).")
    count_of: str | None = Field(None, description=(
        "What that number counts, in snake_case: people_eating, tenants, machines_running. It is kept as a fact "
        "about the business. When that fact changes, this reminder is moved by itself."))
    lasts_days: float | None = Field(None, gt=0, le=3650, description=(
        "When it is about stock running out: how many days the owner said what is there will last (5)."))
    stock: list[str] = Field(default_factory=list, description=(
        "With lasts_days: the materials it is about (Rice, Potato). Record what is on hand first with "
        "record_stock_move. The reminder then moves by itself when more is bought, some is lost or it is counted again."))
    confidence: float = conf()


# ---------------------------------------------------------------------------
# Reminders that rest on numbers
# ---------------------------------------------------------------------------
# "This rice lasts 10 people 5 days, remind me before it is over" is a reminder whose time is a
# sum: how much there is, how fast it goes, and for how many. When any of those changes, the
# time is worked out again here, in code. The model only reports what happened (four people
# joined, another bag came). It never does this sum.

RESTING = ("select id, title, remind_at, due_at, scale_of, scale_count, uses, lead_seconds from commitments"
           " where status in ('open', 'snoozed') and coalesce(remind_at, due_at) > now()")


def as_number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = Decimal(str(value).strip())
    except (ArithmeticError, ValueError):
        return None
    return number if number.is_finite() and number > 0 else None


def settle_time(moved: datetime, now: datetime, hour: int) -> datetime:
    """A worked-out time, brought to a time of day a person can act on: the last morning or
    evening slot that is not more than three hours after it. Never sooner than an hour from now."""
    slots = [(moved - timedelta(days=back)).replace(hour=h, minute=0, second=0, microsecond=0)
             for back in (0, 1) for h in (hour, 18)]
    fits = [slot for slot in slots if slot <= moved + timedelta(hours=3)]
    best = max(fits) if fits else min(slots)
    return max(best, (now + timedelta(hours=1)).replace(second=0, microsecond=0))


def from_uses(uses: list[dict[str, Any]], lead_seconds: int | None, now: datetime, hour: int) -> datetime:
    """The reminder's time: so long before the first thing runs out."""
    first = min(datetime.fromisoformat(u["until"]) for u in uses)
    return settle_time(first - timedelta(seconds=lead_seconds or 0), now, hour)


def _move(sc: SellerCtx, r: Any, to: datetime, why: str, count: Decimal | None = None,
          uses: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    was = (r["remind_at"] or r["due_at"]).astimezone(sc.now.tzinfo)
    old = str(r["scale_count"]) if r["scale_count"] is not None else None
    return {
        "id": str(r["id"]), "title": r["title"], "was": was.isoformat(), "to": to.isoformat(),
        "was_text": human(was, sc.now), "to_text": human(to, sc.now), "why": why,
        "had_due": r["due_at"] is not None, "had_remind": r["remind_at"] is not None,
        "old_count": old, "new_count": str(count) if count is not None else old,
        "old_uses": r["uses"], "new_uses": uses if uses is not None else r["uses"]}


async def plan_rework(sc: SellerCtx, predicate: str, value: Any) -> list[dict[str, Any]]:
    """A number about the business changed. The open reminders worked out for its old value, and
    where each one goes: what is left of the time shrinks or grows in proportion."""
    new = as_number(value)
    if new is None:
        return []
    rows = await sc.conn.fetch(
        RESTING + " and scale_of = $1 and scale_count is not null and scale_count > 0 and scale_count <> $2"
        " order by coalesce(remind_at, due_at) limit 10", predicate, new)
    moves, now, hour = [], sc.now, sc.app.settings.default_reminder_hour
    for r in rows:
        ratio = float(r["scale_count"] / new)
        why = f"{predicate.replace('_', ' ')} went from {qty_str(r['scale_count'])} to {qty_str(new)}"
        if r["uses"]:
            uses = [{**u, "per_day": u["per_day"] / ratio, "until": (now + timedelta(seconds=max(
                (datetime.fromisoformat(u["until"]) - now).total_seconds(), 0.0) * ratio)).isoformat()} for u in r["uses"]]
            to = from_uses(uses, r["lead_seconds"], now, hour)
        else:
            was = (r["remind_at"] or r["due_at"]).astimezone(now.tzinfo)
            uses = None
            to = settle_time(now + timedelta(seconds=max((was - now).total_seconds(), 0.0) * ratio), now, hour)
        moves.append(_move(sc, r, to, why, count=new, uses=uses))
    return moves


async def plan_rework_stock(sc: SellerCtx, material_id: str | None, name: str, unit: str, *,
                            added: Decimal | None = None, level: Decimal | None = None,
                            why: str | None = None) -> list[dict[str, Any]]:
    """Stock of a material changed: more came (`added` above zero), some went (below zero), or it
    was counted (`level`). The open reminders about it running out, and where each one goes."""
    if material_id is None:
        return []
    rows = await sc.conn.fetch(
        RESTING + " and uses @> $1::jsonb order by coalesce(remind_at, due_at) limit 10", [{"material_id": material_id}])
    moves, now, hour = [], sc.now, sc.app.settings.default_reminder_hour
    for r in rows:
        uses, touched = [], False
        for u in r["uses"]:
            if u["material_id"] == material_id and u.get("unit") == unit and u["per_day"] > 0:
                until = datetime.fromisoformat(u["until"])
                if level is not None:
                    until = now + timedelta(days=float(level) / u["per_day"])
                elif added is not None and added > 0:
                    until = max(until, now) + timedelta(days=float(added) / u["per_day"])
                elif added is not None:
                    until = until + timedelta(days=float(added) / u["per_day"])
                u, touched = {**u, "until": until.isoformat()}, True
            uses.append(u)
        if not touched:
            continue
        if why:
            reason = why
        elif level is not None:
            reason = f"{name} was counted: {qty_str(level)} {unit}"
        else:
            reason = f"{qty_str(abs(added))} {unit} of {name} {'came in' if added > 0 else 'went out'}"
        # The other things it rests on have not changed, so the first of them to run out still decides.
        moves.append(_move(sc, r, from_uses(uses, r["lead_seconds"], now, hour), reason, uses=uses))
    return moves


def rework_notes(moves: list[dict[str, Any]]) -> list[str]:
    said = []
    for m in moves:
        if m["to"] == m["was"]:
            others = [u["name"] for u in m["new_uses"] or [] if u["until"] == min(x["until"] for x in m["new_uses"])]
            said.append(f"'{m['title']}' stays at {m['was_text']}: {m['why']}, but {' and '.join(others) or 'the rest'} "
                        f"still runs out then.")
        else:
            way = "sooner" if m["to"] < m["was"] else "later"
            said.append(f"'{m['title']}' now comes {way}, moved from {m['was_text']} to {m['to_text']}: {m['why']}.")
    return said


SINCE = " Since then: "


def with_change(rests_on: str | None, why: str, back: bool = False) -> str | None:
    """The line a reminder rests on, with what has changed since it was written. The owner and
    the assistant both read this line, so it must not go on saying ten people when there are fourteen."""
    if not rests_on:
        return rests_on
    base, _, trail = rests_on.partition(SINCE)
    changes = [c for c in trail.split("; ") if c]
    if back and changes and changes[-1] == why:
        changes.pop()
    elif not back:
        changes.append(why)
    return (base + (SINCE + "; ".join(changes[-4:]) if changes else ""))[:600]


async def apply_rework(sc: SellerCtx, moves: list[dict[str, Any]], back: bool = False) -> list[dict[str, Any]]:
    """Move each reminder, or with `back` put it where it was (an undo)."""
    out = []
    for m in moves:
        at = datetime.fromisoformat(m["was"] if back else m["to"])
        count = m["old_count"] if back else m["new_count"]
        changed = await sc.conn.fetchval(
            "update commitments set remind_at = case when $3 then $2 else remind_at end,"
            " due_at = case when $4 then $2 else due_at end, scale_count = coalesce($5::numeric, scale_count),"
            " uses = coalesce($6::jsonb, uses) where id = $1 and status in ('open', 'snoozed') returning id",
            m["id"], at, m["had_remind"], m["had_due"], Decimal(count) if count else None,
            m["old_uses"] if back else m["new_uses"])
        if changed:
            line = await sc.conn.fetchval("select rests_on from commitments where id = $1", changed)
            await sc.conn.execute("update commitments set rests_on = $2 where id = $1", changed,
                                  with_change(line, m["why"], back))
        if changed and m["had_remind"] and m["to"] != m["was"]:
            await queue_reminder(sc, changed, at)
        if changed and m["to"] != m["was"]:
            out.append({"reminder": m["title"], "was": m["was_text"], "now": m["to_text"], "because": m["why"]})
    return out


@planner("schedule_commitment", ScheduleArgs)
async def plan_schedule(sc: SellerCtx, a: ScheduleArgs) -> Plan:
    kind = norm_key(a.kind) or "reminder"
    title = a.title.strip()
    if not title:
        raise ToolProblem("invalid", "Say what the reminder or task is.")
    notes: list[str] = []
    reasons: list[str] = []
    hour = sc.app.settings.default_reminder_hour
    now = sc.now

    due = remind = None
    try:
        if a.when:
            due, had_time = parse_when(a.when, now, hour)
            if not had_time and due.date() == now.date() and due <= now:
                due = (now + timedelta(hours=1)).replace(second=0, microsecond=0)
            remind = due
        if a.remind:
            remind, had_time = parse_when(a.remind, now, hour)
            if not had_time and remind.date() == now.date() and remind <= now:
                remind = (now + timedelta(hours=1)).replace(second=0, microsecond=0)
    except WhenError as e:
        raise ToolProblem("invalid", str(e)) from e
    if remind is not None and remind <= now:
        raise ToolProblem("invalid", f"{human(remind, now)} has already passed. Ask the owner for a later time.")

    about, new_about, about_role = None, None, None
    if a.about:
        about, assumption = await pick_entity(
            sc, a.about, what="person or thing", prefer_pending=True, required=False)
        if about is None:
            # Someone the owner has not mentioned before. Save them rather than refuse.
            about_kind, role = norm_key(a.about_kind or "person") or "person", None
            if about_kind in ROLE_KINDS:
                role, about_kind = about_kind, "person"
            new_about = {"name": a.about.strip(), "kind": about_kind, "role": role}
            notes.append(f"{new_about['name']} is new to me, added now.")
        else:
            if about["kind"] == "person" and norm_key(a.about_kind or "") in ROLE_KINDS:
                about_role = norm_key(a.about_kind)    # known already, but perhaps not in this role
            if assumption:
                notes.append(assumption)
            ask, said = await check_choice(sc, about, pending_breaks_tie=kind in MONEY_KINDS)
            if ask:
                reasons.append(ask)
            if said and not assumption:
                notes.append(said)
    about_name = about["name"] if about else (new_about["name"] if new_about else None)

    order, details = None, (a.details or "").strip() or None
    if a.about_order:
        order = await pick_order(sc, a.about_order)
    if about is not None and about["kind"] not in NOT_A_PARTY:
        owed = await sc.conn.fetch(
            "select b.order_id, o.order_no, b.balance_inr, o.placed_at from order_balances b"
            " join orders o on o.id = b.order_id where b.customer_entity_id = $1 and b.balance_inr > 0"
            " order by o.placed_at", about["id"])
        if owed and (kind in MONEY_KINDS or order is None):
            total = sum((r["balance_inr"] for r in owed), Decimal(0))
            if len(owed) == 1:
                money_line = f"{about['name']} owes {inr(total)} on order #{owed[0]['order_no']} ({owed[0]['placed_at']:%d %b})"
                if order is None and kind in MONEY_KINDS:
                    order = {"id": owed[0]["order_id"], "order_no": owed[0]["order_no"]}
            else:
                money_line = f"{about['name']} owes {inr(total)} across {len(owed)} orders"
            if kind in MONEY_KINDS:
                details = f"{details}. {money_line}" if details else money_line
        elif kind in MONEY_KINDS and not owed:
            notes.append(f"{about['name']} has nothing pending in my records right now.")

    repeat = None
    if a.repeat:
        repeat = REPEATS.get(norm_key(a.repeat))
        if repeat is None:
            raise ToolProblem("invalid", "repeat can be daily, weekly, monthly or yearly.")
        if remind is None:
            raise ToolProblem("invalid", "A repeating reminder needs a first time.")

    summary = f"{kind.replace('_', ' ').capitalize()}: {title}"
    if remind:
        summary += f", {human(remind, now)}"
    elif due:
        summary += f", due {human(due, now)}"
    if repeat:
        summary += f", repeating {repeat}"
    if about_name:
        summary += f" (about {about_name})"
    if details:
        summary += f". {details}"

    rests_on = (a.rests_on or "").strip()[:300] or None
    scale_of, scale_count, new_count_fact = None, None, False
    if rests_on and a.count and a.count_of and norm_key(a.count_of) and (remind or due):
        scale_of, scale_count = norm_key(a.count_of), as_number(a.count)
        known = await sc.conn.fetchval(
            "select object_value from facts where subject_entity_id = $1 and predicate = $2 and valid_to is null",
            sc.business_entity_id, scale_of)
        if known is None:
            new_count_fact = True       # the count becomes a fact, so a later change has something to change
        elif as_number(known) is not None and as_number(known) != scale_count:
            notes.append(f"The records say {scale_of.replace('_', ' ')} is {known}; this was worked out for "
                         f"{a.count:g}, as the owner said.")
    # Something running out: how much of each material goes in a day, and when it is gone.
    uses: list[dict[str, Any]] = []
    lead = None
    if rests_on and a.lasts_days and a.stock and (remind or due):
        end = now + timedelta(days=a.lasts_days)
        for wanted in a.stock[:6]:
            material, _ = await pick_entity(sc, wanted, kinds=["material"], what="raw material", required=False)
            held = material and await sc.conn.fetchrow(
                "select unit, sum(case when direction = 'in' then qty else -qty end) as qty from stock_moves"
                " where material_entity_id = $1 group by unit"
                " having sum(case when direction = 'in' then qty else -qty end) > 0 order by 2 desc limit 1", material["id"])
            if not held:
                notes.append(f"No stock of {wanted} is on record, so this reminder will not move when {wanted} is "
                             f"bought. Record what is on hand with record_stock_move (direction count) first.")
                continue
            uses.append({"material_id": str(material["id"]), "name": material["name"], "unit": held["unit"],
                         "per_day": float(held["qty"]) / a.lasts_days, "until": end.isoformat()})
        if uses:
            lead = max(0, int((end - (remind or due)).total_seconds()))
    if rests_on:
        summary += f". Rests on: {rests_on}"
    return Plan("schedule_commitment", "low", summary, {
        "uses": uses or None, "lead_seconds": lead,
        "kind": kind, "title": title, "details": details,
        "about_id": str(about["id"]) if about else None, "about_name": about_name, "new_about": new_about,
        "about_role": about_role,
        "order_id": str(order["id"]) if order else None, "order_no": order["order_no"] if order else None,
        "due_at": due.isoformat() if due else None, "remind_at": remind.isoformat() if remind else None,
        "recurrence": repeat, "rests_on": rests_on, "scale_of": scale_of,
        "scale_count": str(scale_count) if scale_count is not None else None, "new_count_fact": new_count_fact,
    }, reasons, notes)


@applier("schedule_commitment")
async def apply_schedule(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    due = datetime.fromisoformat(d["due_at"]) if d["due_at"] else None
    remind = datetime.fromisoformat(d["remind_at"]) if d["remind_at"] else None
    new_about = d.get("new_about")
    if new_about and not d["about_id"]:
        attrs = {"role": new_about["role"]} if new_about.get("role") else {}
        d["about_id"] = await create_node(sc, new_about["kind"], new_about["name"], attrs)
        if new_about["kind"] == "person":
            await link_to_business(sc, d["about_id"], new_about.get("role"))
        queue_embed(sc, [d["about_id"]])
    elif d.get("about_role") and d["about_id"]:
        await give_role(sc, d["about_id"], d["about_role"])
    count = Decimal(d["scale_count"]) if d.get("scale_count") else None
    commitment_id = await sc.conn.fetchval(
        "insert into commitments (seller_id, kind, title, details, about_entity_id, about_order_id, due_at,"
        " remind_at, recurrence, created_from_event_id, rests_on, scale_of, scale_count, uses, lead_seconds)"
        " values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15) returning id",
        sc.seller_id, d["kind"], d["title"], d["details"], d["about_id"], d["order_id"], due, remind,
        d["recurrence"], sc.call_event_id, d.get("rests_on"), d.get("scale_of"), count, d.get("uses"),
        d.get("lead_seconds"))
    if d.get("new_count_fact"):
        whole = count == count.to_integral_value()
        await sc.conn.execute(
            "insert into facts (seller_id, subject_entity_id, predicate, object_value, confidence, confirmed,"
            " source_event_id) values ($1, $2, $3, $4, 1.0, true, $5)",
            sc.seller_id, sc.business_entity_id, d["scale_of"], int(count) if whole else float(count), sc.call_event_id)
    if remind:
        await queue_reminder(sc, commitment_id, remind)
    if d["about_id"]:
        sc.touch(d["about_id"])
    out = {
        "id": sid(commitment_id), "kind": d["kind"], "title": d["title"],
        "when": human(remind or due, sc.now) if (remind or due) else None,
        "about": d["about_name"], "details": d["details"],
    }
    if d.get("rests_on"):
        out["rests_on"] = d["rests_on"]
    moves_with = [f"stock of {u['name']}" for u in d.get("uses") or []]
    if d.get("scale_of"):
        moves_with.append(f"the business fact {d['scale_of']} (now {d['scale_count']})")
    if moves_with:
        out["moves_by_itself_with"] = moves_with
    return {"reminder": out}


@tool(
    "schedule_commitment", model=ScheduleArgs, kind="write",
    description="""Save something to do or remember at a time: a reminder, a task, money to collect or
    pay, a delivery, a call, a follow-up. Pass the owner's own time words in `when` (tomorrow, repu,
    sunday 6pm); the date is worked out in code. For money to collect, set kind=collect and `about` to
    the person: the amount they owe is looked up and added. The owner is reminded at that time.
    When the time comes from a sum over numbers that can change (stock that lasts so many people so many
    days), fill rests_on, count and count_of, so the reminder moves when the number does.""",
)
async def schedule_commitment(sc: SellerCtx, a: ScheduleArgs) -> dict[str, Any]:
    return await submit(sc, await plan_schedule(sc, a), a.confidence, a)


# ---------------------------------------------------------------------------
# update_commitment
# ---------------------------------------------------------------------------


class UpdateCommitmentArgs(BaseModel):
    commitment: str = Field(description="Its id from the context, or a few words of its title.")
    status: Literal["done", "cancelled", "open"] | None = None
    snooze: str | None = Field(None, description="Remind again at this time instead: tomorrow, +2h, sunday.")
    when: str | None = Field(None, description="A new due time.")
    title: str | None = None
    rests_on: str | None = Field(None, description="When the time was worked out again from new numbers: "
                                                   "those numbers in one line, replacing the old line.")
    confidence: float = conf()


@planner("update_commitment", UpdateCommitmentArgs)
async def plan_update_commitment(sc: SellerCtx, a: UpdateCommitmentArgs) -> Plan:
    cm = await pick_commitment(sc, a.commitment)
    changes: list[str] = []
    hour = sc.app.settings.default_reminder_hour
    remind = due = None
    try:
        if a.snooze:
            remind, _ = parse_when(a.snooze, sc.now, hour)
            changes.append(f"remind again {human(remind, sc.now)}")
        if a.when:
            due, _ = parse_when(a.when, sc.now, hour)
            remind = remind or due
            changes.append(f"move to {human(due, sc.now)}")
    except WhenError as e:
        raise ToolProblem("invalid", str(e)) from e
    if remind is not None and remind <= sc.now:
        raise ToolProblem("invalid", f"{human(remind, sc.now)} has already passed.")
    status = a.status
    if a.snooze and not status:
        status = "snoozed"
    if status and status != cm["status"]:
        changes.insert(0, f"mark {status}")
    if a.title and a.title.strip() != cm["title"]:
        changes.append(f"rename to {a.title.strip()}")
    rests_on = (a.rests_on or "").strip()[:300] or None
    if rests_on and rests_on != cm.get("rests_on"):
        changes.append(f"now rests on: {rests_on}")
    if not changes:
        raise ToolProblem("invalid", "Nothing to change on that reminder.")
    # Moved by hand, it was worked out for the count as it stands today.
    scale_count = None
    if cm.get("scale_of") and remind is not None:
        scale_count = as_number(await sc.conn.fetchval(
            "select object_value from facts where subject_entity_id = $1 and predicate = $2 and valid_to is null",
            sc.business_entity_id, cm["scale_of"]))
    # What it rests on runs out as much later, or sooner, as the reminder itself was moved.
    uses = None
    old_at = cm["remind_at"] or cm["due_at"]
    if cm.get("uses") and remind is not None and old_at is not None:
        shift = remind - old_at
        uses = [{**u, "until": (datetime.fromisoformat(u["until"]) + shift).isoformat()} for u in cm["uses"]]
    return Plan("update_commitment", "low", f"{cm['title']}: " + "; ".join(changes), {
        "uses": uses,
        "commitment_id": str(cm["id"]), "status": status, "title": a.title.strip() if a.title else None,
        "due_at": due.isoformat() if due else None, "remind_at": remind.isoformat() if remind else None,
        "about_id": str(cm["about_entity_id"]) if cm["about_entity_id"] else None, "old_title": cm["title"],
        "rests_on": rests_on, "scale_count": str(scale_count) if scale_count is not None else None,
    })


@applier("update_commitment")
async def apply_update_commitment(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    remind = datetime.fromisoformat(d["remind_at"]) if d["remind_at"] else None
    due = datetime.fromisoformat(d["due_at"]) if d["due_at"] else None
    row = await sc.conn.fetchrow(
        "update commitments set status = coalesce($2, status), title = coalesce($3, title),"
        " due_at = coalesce($4, due_at), remind_at = coalesce($5, remind_at),"
        " snoozed_until = case when $2 = 'snoozed' then $5 else snoozed_until end,"
        " completed_event_id = case when $2 = 'done' then $6 else completed_event_id end,"
        " rests_on = coalesce($7, rests_on), scale_count = coalesce($8, scale_count), uses = coalesce($9::jsonb, uses)"
        " where id = $1 returning status, title, remind_at",
        d["commitment_id"], d["status"], d["title"], due, remind, sc.call_event_id, d.get("rests_on"),
        Decimal(d["scale_count"]) if d.get("scale_count") else None, d.get("uses"))
    if row["status"] in ("done", "cancelled"):
        await sc.conn.execute(
            "update scheduled_jobs set status = 'cancelled' where commitment_id = $1 and status = 'queued'",
            d["commitment_id"])
    elif remind:
        await queue_reminder(sc, d["commitment_id"], remind)
    if d["about_id"]:
        sc.touch(d["about_id"])
    return {"reminder": {"id": sid(d["commitment_id"]), "title": row["title"], "status": row["status"],
                         "when": human(row["remind_at"].astimezone(sc.now.tzinfo), sc.now) if row["remind_at"] else None}}


@tool(
    "update_commitment", model=UpdateCommitmentArgs, kind="write",
    description="""Change a reminder or task: mark it done, cancel it, snooze it to a later time, move
    it, or rename it. Find it by the id shown in the context or by a few words of its title. When you
    worked its time out again because a number changed, pass the new time in `when` and the new numbers
    in rests_on.""",
)
async def update_commitment(sc: SellerCtx, a: UpdateCommitmentArgs) -> dict[str, Any]:
    return await submit(sc, await plan_update_commitment(sc, a), a.confidence, a)


# ---------------------------------------------------------------------------
# set_calendar
# ---------------------------------------------------------------------------


class SetCalendarArgs(BaseModel):
    day: str = Field(description="The day, in the owner's own words or a date: tomorrow, repu, sunday, 2026-11-12.")
    until: str | None = Field(None, description="The last day, when it is a range of days.")
    status: Literal["closed", "limited", "open"] = Field(description="closed = no orders or work that day. "
                                                                   "limited = fewer orders. open = back to normal.")
    note: str | None = Field(None, description="Why, in a few words.")
    max_orders: int | None = Field(None, ge=0, description="For limited days: how many orders at most.")
    confidence: float = conf()


@planner("set_calendar", SetCalendarArgs)
async def plan_set_calendar(sc: SellerCtx, a: SetCalendarArgs) -> Plan:
    try:
        first = parse_when(a.day, sc.now)[0].date()
        last = parse_when(a.until, sc.now)[0].date() if a.until else first
    except WhenError as e:
        raise ToolProblem("invalid", str(e)) from e
    if last < first:
        raise ToolProblem("invalid", "The last day is before the first day.")
    if (last - first).days > 62:
        raise ToolProblem("invalid", "That is more than two months. Give a shorter range.")
    days = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
    notes: list[str] = []
    if a.status != "open":
        tz = sc.seller["timezone"]
        due = await sc.conn.fetch(
            "select o.order_no, c.name from orders o left join entities c on c.id = o.customer_entity_id"
            " where o.status not in ('delivered', 'cancelled') and (o.due_at at time zone $3)::date between $1 and $2"
            " order by o.due_at limit 8", first, last, tz)
        if due:
            listed = ", ".join(f"#{r['order_no']} {r['name'] or ''}".strip() for r in due)
            notes.append(f"{len(due)} open order(s) are due in that time: {listed}.")
    start = datetime.combine(first, datetime.min.time(), sc.now.tzinfo)
    span = human(start, sc.now, with_time=False)
    if last != first:
        span += " to " + human(datetime.combine(last, datetime.min.time(), sc.now.tzinfo), sc.now, with_time=False)
    summary = f"Mark {span} as {a.status}" + (f" ({a.note})" if a.note else "")
    return Plan("set_calendar", "low", summary, {
        "days": days, "status": a.status, "note": a.note,
        "capacity": {"orders": a.max_orders} if a.max_orders is not None else None, "span": span,
    }, notes=notes)


@applier("set_calendar")
async def apply_set_calendar(sc: SellerCtx, d: dict[str, Any]) -> dict[str, Any]:
    from datetime import date

    for day in d["days"]:
        await sc.conn.execute(
            "insert into calendar_days (seller_id, day, status, note, capacity, source_event_id)"
            " values ($1, $2, $3, $4, $5, $6) on conflict (seller_id, day) do update set"
            " status = excluded.status, note = excluded.note, capacity = excluded.capacity,"
            " source_event_id = excluded.source_event_id",
            sc.seller_id, date.fromisoformat(day), d["status"], d["note"], d["capacity"], sc.call_event_id)
    return {"calendar": {"days": d["span"], "status": d["status"], "count": len(d["days"])}}


@tool(
    "set_calendar", model=SetCalendarArgs, kind="write",
    description="""Mark a day or a range of days as closed (not taking orders or not working), limited,
    or open again. Use it when the owner says they will not take orders or will be away. Production
    planning and due dates respect it.""",
)
async def set_calendar(sc: SellerCtx, a: SetCalendarArgs) -> dict[str, Any]:
    return await submit(sc, await plan_set_calendar(sc, a), a.confidence, a)
