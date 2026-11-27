"""Live voice: what a spoken conversation needs from the core that a typed one does not.

live_begin        the context a live session opens with, and whether this month's budget allows one
live_usage        what a spoken turn cost, added to the month (a live model has its own prices)
hold_for_owner    something a helper asked for and may not do alone: kept as a question for the owner

A live session has no message yet when it connects, so it cannot ask turn_begin for its context.
Every spoken exchange inside the session is still a turn of its own: turn_begin with the words
that were heard, the tools, turn_end with what was said.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, ValidationError

from ..memory import add_usage, build_context
from ..policy import APPLIERS
from ..registry import REGISTRY, SellerCtx, tool
from .ops_tools import _budget


class Nothing(BaseModel):
    pass


@tool("live_begin", model=Nothing, scope="ops", kind="control", log=False,
      description="Channel use: the context for opening a live voice session, before the owner has said anything.")
async def live_begin(sc: SellerCtx, a: Nothing) -> dict[str, Any]:
    settings = sc.app.settings
    usage = await add_usage(sc.conn, sc.seller_id, budget_inr=settings.budget_inr)
    context = await build_context(sc, "")
    return {"status": "ok", "context": context["text"], "questions": context["questions"],
            "writes_like": context["writes_like"], "budget": _budget(usage, settings.budget_inr),
            "language": sc.seller["primary_language"],
            "business": sc.seller["business_name"] or sc.seller["display_name"]}


class LiveUsage(BaseModel):
    tokens_in: int = Field(0, ge=0)
    tokens_out: int = Field(0, ge=0)
    cost_inr: float = Field(0, ge=0, le=500, description="Worked out by the channel from the live model's own rates.")


@tool("live_usage", model=LiveUsage, scope="ops", kind="control", log=False,
      description="Channel use: add what one spoken turn used to this month's total. turn_end prices tokens at "
                  "the chat model's rates, which are not a live model's, so a live turn reports its cost here.")
async def live_usage(sc: SellerCtx, a: LiveUsage) -> dict[str, Any]:
    settings = sc.app.settings
    usage = await add_usage(sc.conn, sc.seller_id, budget_inr=settings.budget_inr, tokens_in=a.tokens_in,
                            tokens_out=a.tokens_out, cost_inr=a.cost_inr)
    return {"status": "ok", "budget": _budget(usage, settings.budget_inr)}


class HoldArgs(BaseModel):
    tool: str = Field(description="The business tool the helper's words called for.")
    args: dict[str, Any] = Field(default_factory=dict)
    asked_by: str = Field(min_length=1, max_length=80, description="The helper's name, as the owner knows them.")


class _Saved(Exception):
    """The call saved something. Here that must never stand, so everything it did is undone."""


@tool("hold_for_owner", model=HoldArgs, scope="ops", kind="control",
      description="Channel use: a helper asked for a change they may not make alone. Plan it exactly as the tool "
                  "would, save nothing, and leave it as a question that only the owner can answer.")
async def hold_for_owner(sc: SellerCtx, a: HoldArgs) -> dict[str, Any]:
    refused = {"status": "not_allowed", "problems": [f"{a.asked_by} cannot do this. Ask the owner."]}
    spec = REGISTRY.get(a.tool)
    # Only tools whose every change goes through a plan can be held. Anything else stays refused.
    if spec is None or spec.scope != "business" or a.tool not in APPLIERS or a.tool == "confirm":
        return refused
    try:
        args = spec.model(**a.args)
    except ValidationError as e:
        return {"status": "invalid", "problems": [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()][:4]}
    hooks = len(sc.after_commit)
    sc.must_ask = f"{a.asked_by} asked for this and may not do it alone, so it needs your yes"
    try:
        async with sc.conn.transaction():
            result = await spec.handler(sc, args)
            if result.get("status") != "needs_confirmation" and result.get("status") not in (
                    "invalid", "ambiguous", "not_found", "error"):
                raise _Saved()
    except _Saved:
        del sc.after_commit[hooks:]
        return refused
    finally:
        sc.must_ask = None
    if result.get("status") != "needs_confirmation":
        return result           # a name it could not place, a missing figure: the helper can say it again
    question = f"{a.asked_by}: {result['question']}"
    await sc.conn.execute(
        "update pending_questions set question = $1 where seller_id = $2 and proposal_id::text like $3 || '%'",
        question, sc.seller_id, result["proposal_id"])
    return {"status": "waiting_for_owner", "proposal_id": result["proposal_id"], "question": question,
            "readback": result.get("readback", []), "summary": f"Sent to the owner: {result['question']}",
            "instruction": "Nothing was saved. It is waiting for the owner's yes, on the owner's own phone. "
                           "Tell the person speaking exactly that, and stop."}
