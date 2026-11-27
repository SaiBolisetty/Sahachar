"""Act or ask.

Every write tool is split in two:
  planner  - resolves references, validates, computes. Writes nothing. Returns a Plan.
  applier  - performs a Plan. The only code that writes business rows.

`submit` sits between them. It decides from the risk, the model's confidence, the reasons
the planner found, and the owner's own preferences whether to apply now or to store the
plan and ask. `confirm` later applies a stored plan. No client can skip this, because the
decision is made here, inside the tool.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Awaitable, Callable, Literal

from pydantic import BaseModel

from .registry import SellerCtx
from .util import inr, jsonable, number_key, qty_str, sid, spoken_numbers

Risk = Literal["low", "money", "destructive"]


@dataclass
class Plan:
    tool: str
    risk: Risk
    summary: str                      # one line a person can say yes or no to
    data: dict[str, Any]              # resolved, JSON-serialisable input for the applier
    ask_reasons: list[str] = field(default_factory=list)   # each one forces a question
    notes: list[str] = field(default_factory=list)         # assumptions worth saying aloud
    on_record: list[Any] = field(default_factory=list)     # amounts this plan repeats from saved records


Applier = Callable[[SellerCtx, dict[str, Any]], Awaitable[dict[str, Any]]]
Planner = Callable[[SellerCtx, Any], Awaitable[Plan]]

APPLIERS: dict[str, Applier] = {}
PLANNERS: dict[str, tuple[type[BaseModel], Planner]] = {}

FAMILY = {
    "record_order": "orders", "update_order": "orders",
    "record_money": "money", "correct_money": "money", "record_stock_move": "stock",
    "set_item": "catalogue", "set_recipe": "catalogue",
    "schedule_commitment": "reminders", "update_commitment": "reminders", "set_calendar": "calendar",
    "remember_entity": "memory", "remember_fact": "memory", "link": "memory",
    "remember_vocabulary": "memory", "forget": "memory", "share_list": "sharing", "stop_sharing": "sharing",
}

OPTION_LABELS = {
    "te": ("Avunu, save chey", "Marchali", "Vaddu"),
    "hi": ("Haan, save karo", "Badalna hai", "Nahi"),
    "en": ("Yes, save it", "Change it", "No"),
}


def options_for(language: str | None) -> list[dict[str, str]]:
    yes, edit, no = OPTION_LABELS.get((language or "en")[:2], OPTION_LABELS["en"])
    return [{"id": "yes", "label": yes}, {"id": "edit", "label": edit}, {"id": "no", "label": no}]


def applier(tool_name: str) -> Callable[[Applier], Applier]:
    def decorator(fn: Applier) -> Applier:
        APPLIERS[tool_name] = fn
        return fn

    return decorator


def planner(tool_name: str, model: type[BaseModel]) -> Callable[[Planner], Planner]:
    def decorator(fn: Planner) -> Planner:
        PLANNERS[tool_name] = (model, fn)
        return fn

    return decorator


async def owner_policy(sc: SellerCtx) -> dict[str, str]:
    """The owner's own rule, stored as a fact about the business:
    confirmation_policy = "ask" | "auto" | {"orders": "auto", "money": "ask", ...}"""
    value = await sc.conn.fetchval(
        "select object_value from facts where subject_entity_id = $1 and predicate = 'confirmation_policy'"
        " and valid_to is null order by valid_from desc limit 1",
        sc.business_entity_id,
    )
    if isinstance(value, str):
        return {"all": value.lower()}
    if isinstance(value, dict):
        return {str(k).lower(): str(v).lower() for k, v in value.items()}
    return {}


async def decide(sc: SellerCtx, plan: Plan, confidence: float) -> tuple[str, list[str]]:
    reasons = list(plan.ask_reasons)
    if plan.risk == "destructive":
        reasons.append("this removes something and cannot be undone")
        return "ask", reasons
    policy = await owner_policy(sc)
    preference = policy.get(FAMILY.get(plan.tool, "memory")) or policy.get("all")
    settings = sc.app.settings
    threshold = settings.auto_money_confidence if plan.risk == "money" else settings.auto_low_confidence
    # A language the recogniser or the model gets wrong more often can be made to ask a little sooner.
    language = (sc.seller.get("primary_language") or "en")[:2]
    threshold = min(1.0, threshold + settings.language_confidence_margin.get(language, 0.0))
    if preference == "ask":
        reasons.append("you asked me to always check these with you")
    elif confidence < threshold and preference != "auto":
        reasons.append("I am not fully sure I understood")
    return ("ask", reasons) if reasons else ("auto", [])


# A price, a special price for one order, a discount and a delivery charge can only come from
# the owner. Other amounts (a payment, say) may also repeat a figure that is in their records.
OWNER_ONLY = frozenset({"price_inr", "unit_price_inr", "discount_inr", "delivery_inr"})


def money_fields(value: Any, key: str = "") -> list[tuple[str, str]]:
    """(field, amount) for every rupee argument of a call, however deep it sits."""
    if isinstance(value, dict):
        return [found for k, v in value.items() for found in money_fields(v, k)]
    if isinstance(value, list):
        return [found for v in value for found in money_fields(v, key)]
    if not key.endswith("_inr") or isinstance(value, bool) or value is None:
        return []
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return []
    return [(key, number_key(amount))] if amount > 0 else []


async def figures(sc: SellerCtx) -> tuple[set[str], set[str]]:
    """(given, shown) for this turn. Given: figures in the owner's words in this conversation, or
    worked out by a tool in this turn. Shown: figures in the records the assistant had in front of it."""
    if sc.turn_id is None:
        return set(), set()
    c = sc.conn
    words = [await c.fetchval("select payload->>'text' from events where id = $1", sc.turn_id)]
    words += [r["text"] for r in await c.fetch(
        "select text from thread_turns where thread_key = $1 and expires_at > now()"
        " order by created_at desc limit 10", sc.thread_key)]
    worked_out = await c.fetch(
        "select r.payload->'result' as result from events r join events call on call.id = r.parent_event_id"
        " where call.parent_event_id = $1 and call.kind = 'tool_call' and r.kind = 'tool_result'"
        " and call.payload->>'tool' <> 'look_up'", sc.turn_id)
    given = set().union(*(spoken_numbers(w) for w in words)) | spoken_numbers(
        json.dumps([r["result"] for r in worked_out], ensure_ascii=False, default=str))
    context = await c.fetchval(
        "select payload->>'text' from events where parent_event_id = $1 and kind = 'context'"
        " order by occurred_at limit 1", sc.turn_id) or ""
    # The clock and the date in the context's first line are not figures the records showed:
    # at 12:50 a "₹50" must not pass as seen. Times anywhere else (reminders) are dropped too.
    context = "\n".join(line for line in context.split("\n") if not line.startswith("NOW:"))
    context = re.sub(r"\b\d{1,2}:\d{2}\b", " ", context)
    shown = spoken_numbers(context)
    return given, shown


async def unsaid_amounts(sc: SellerCtx, args_json: dict[str, Any], on_record: list[Any]) -> list[str]:
    """Rupee amounts in this call that the owner never gave: not in what they said in this
    conversation, not worked out by a tool in this turn, and (for a payment) not in the records
    the assistant was shown. The assistant may not invent an amount and save it. Checked only
    inside a conversation turn, the one place where the owner's own words are known."""
    if sc.turn_id is None:
        return []
    repeated = {number_key(x) for x in on_record}
    fields = [(k, v) for k, v in money_fields(args_json) if v not in repeated]
    if not fields:
        return []
    given, shown = await figures(sc)
    unsaid: list[str] = []
    for name, amount in fields:
        if amount in given or amount in unsaid or (name not in OWNER_ONLY and amount in shown):
            continue
        unsaid.append(amount)
    return unsaid


async def heard_by_voice(sc: SellerCtx) -> bool:
    """Whether this turn was spoken: a recogniser turned it into words, and words can be misheard."""
    if sc.turn_id is None:
        return False
    return bool(await sc.conn.fetchval(
        "select jsonb_typeof(payload->'stt') = 'object' from events where id = $1", sc.turn_id))


# Why a question is being asked, as a code the owner's app can say in the owner's language.
REASON_CODES = (("photo", "from a photo"), ("unsaid", "did not give me the figure"), ("voice", "heard this by voice"),
                ("unsure", "not fully sure"), ("always", "always check"), ("destructive", "cannot be undone"),
                ("new", "not someone I know yet"), ("advance", "saved as an advance"))


def why_codes(reasons: list[str]) -> list[str]:
    out = []
    for reason in reasons:
        code = next((c for c, words in REASON_CODES if words in reason), "other")
        if code not in out:
            out.append(code)
    return out


def readback(sc: SellerCtx, plan: Plan) -> list[dict[str, str]]:
    """The few values a misheard word would change, in the plain form the owner checks them in:
    who, how much, what, when. Labels are keys; the owner's app words them."""
    from .timeparse import human
    from datetime import datetime

    d, out = plan.data, []

    def add(key: str, value: Any, big: bool = False) -> None:
        if value not in (None, "", [], "None"):
            out.append({"k": key, "v": str(value), **({"big": "1"} if big else {})})

    def when(value: Any) -> str | None:
        try:
            return human(datetime.fromisoformat(str(value)), sc.now, with_time=False) if value else None
        except ValueError:
            return None

    if plan.tool == "record_money":
        add("who", d.get("party_name"))
        add("money_in" if d.get("direction") == "in" else "money_out", inr(d["amount"]), big=True)
        add("how", d.get("method"))
        if d.get("category") and d.get("direction") == "out":
            add("for", d["category"])
    elif plan.tool == "record_order":
        add("who", d.get("customer_name"))
        add("items", ", ".join(f"{x['name']} {qty_str(x['qty'])} {x.get('unit') or ''}".strip() for x in d.get("lines") or []))
        add("total", inr(d["total"]), big=True)
        add("when", when(d.get("due_at")))
    elif plan.tool == "set_item":
        add("product", d.get("name"))
        if d.get("price") is not None:
            add("price", f"{inr(d['price'])} / {d.get('unit') or 'pc'}", big=True)
    elif plan.tool == "remember_entity":
        add("name", d.get("name"), big=True)
        add("phone", d.get("phone"))
    elif plan.tool == "schedule_commitment":
        add("what", d.get("title"))
        add("when", when(d.get("remind_at") or d.get("due_at")), big=True)
    elif plan.tool == "correct_money":
        add("who", d.get("party_name"))
        if d.get("amount") is not None:
            add("money_in" if d.get("direction") == "in" else "money_out", inr(d["amount"]), big=True)
    return out[:4]


async def submit(sc: SellerCtx, plan: Plan, confidence: float, args: BaseModel) -> dict[str, Any]:
    """Apply the plan now, or store it and return a question for the owner."""
    args_json = jsonable(args.model_dump(exclude_none=True))
    if sc.turn_id is not None and await sc.conn.fetchval(
            "select payload->>'source' from events where id = $1", sc.turn_id) == "photo":
        # Reading a photo is not hearing the owner say it: handwriting is misread, and a photo
        # can carry text written by anyone. Nothing from one is saved without the owner's yes.
        plan.ask_reasons.append("I read this from a photo, so please check it before I save it")
    if sc.must_ask:
        # Someone who may not do this alone asked for it (a helper, by live voice). It waits for the owner.
        plan.ask_reasons.append(sc.must_ask)
    if plan.risk == "money" and await heard_by_voice(sc):
        # A recogniser can turn "four hundred" into "fourteen hundred" or Lakshmi into Laxman. Money
        # heard by voice is said back before it is saved, unless the owner asked not to be checked.
        policy = await owner_policy(sc)
        if (policy.get(FAMILY.get(plan.tool, "memory")) or policy.get("all")) != "auto":
            plan.ask_reasons.append("I heard this by voice, so I am reading it back before saving")
    unsaid = await unsaid_amounts(sc, args_json, plan.on_record)
    if unsaid:
        plan.ask_reasons.append(
            "you did not give me the figure " + ", ".join(inr(a) for a in unsaid) +
            " in this conversation, so I am checking it with you instead of assuming it")
    decision, reasons = await decide(sc, plan, confidence)
    stored = {"plan": plan.data, "summary": plan.summary, "ask_reasons": reasons, "notes": plan.notes}

    if decision == "auto":
        result = await APPLIERS[plan.tool](sc, plan.data)
        await sc.conn.execute(
            "insert into proposals (seller_id, event_id, tool_name, args, confidence, risk, validation,"
            " decision, outcome, result, decided_at, applied_event_id)"
            " values ($1, $2, $3, $4, $5, $6, $7, 'auto', 'executed', $8, now(), $2)",
            sc.seller_id, sc.call_event_id, plan.tool, args_json, confidence, plan.risk, jsonable(stored),
            jsonable(result),
        )
        out = {"status": "done", "summary": plan.summary, **result}
        if plan.notes:
            out["notes"] = plan.notes
        return out

    proposal_id = await sc.conn.fetchval(
        "insert into proposals (seller_id, event_id, tool_name, args, confidence, risk, validation, decision)"
        " values ($1, $2, $3, $4, $5, $6, $7, 'ask') returning id",
        sc.seller_id, sc.call_event_id, plan.tool, args_json, confidence, plan.risk, jsonable(stored),
    )
    question = plan.summary.rstrip(".") + ". Save it?"
    options = options_for(sc.seller["primary_language"])
    await sc.conn.execute(
        "insert into pending_questions (seller_id, proposal_id, thread_key, question, options, asked_event_id)"
        " values ($1, $2, $3, $4, $5, $6)",
        sc.seller_id, proposal_id, sc.thread_key, question, options, sc.call_event_id,
    )
    out = {
        "status": "needs_confirmation",
        "proposal_id": sid(proposal_id),
        "question": question,
        "why": reasons,
        "why_codes": why_codes(reasons),
        "readback": readback(sc, plan),
        "options": options,
        "instruction": (
            "Nothing was saved. Ask the owner this question in their own language, mention why, and stop. "
            "Call confirm only after the owner answers in a later message."
        ),
    }
    if plan.notes:
        out["notes"] = plan.notes
    return out
