"""confirm and request_capability."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from ..learning import learn_from_confirmation, learn_from_rejection
from ..policy import APPLIERS, PLANNERS
from ..registry import SellerCtx, ToolProblem, tool
from ..util import clean_id, jsonable, looks_like_id, sid


class ConfirmArgs(BaseModel):
    proposal_id: str = Field(description="The id of the waiting question, as shown in the context or returned "
                                         "with needs_confirmation.")
    answer: Literal["yes", "no", "edit"] = Field(description="yes = the owner agreed. no = the owner declined. "
                                                             "edit = the owner corrected something; put the corrected fields in edits.")
    edits: dict[str, Any] = Field(default_factory=dict, description="For answer=edit: the arguments of the original "
                                                                    "tool call that change, with their new values.")


@tool(
    "confirm", model=ConfirmArgs, kind="write",
    description="""Finish something that came back as needs_confirmation, once the OWNER has answered.
    Never call it in the same turn the question was raised: the owner must reply first. yes saves it as
    proposed, no drops it, edit saves it with the owner's corrections.""",
)
async def confirm(sc: SellerCtx, a: ConfirmArgs) -> dict[str, Any]:
    c = sc.conn
    ref = a.proposal_id.strip()
    if not looks_like_id(ref):
        raise ToolProblem("not_found", f"'{ref}' is not a question id.")
    proposal = await c.fetchrow(
        "select p.id, p.tool_name, p.args, p.validation, p.decision, p.outcome, p.event_id,"
        " (select t.parent_event_id from events t where t.id = p.event_id) as turn_id"
        " from proposals p where p.id::text like $1 and p.decision = 'ask'", clean_id(ref)[:8] + "%")
    if proposal is None:
        raise ToolProblem("not_found", "There is no waiting question with that id.")
    if proposal["outcome"] is not None:
        raise ToolProblem("invalid", f"That question was already answered ({proposal['outcome']}).")
    if sc.turn_id is not None and proposal["turn_id"] == sc.turn_id:
        # The model may not answer its own question. The owner has to reply first.
        raise ToolProblem(
            "invalid", "The owner has not answered yet. Ask them the question and wait for their reply.")

    tool_name = proposal["tool_name"]
    stored = proposal["validation"] or {}
    utterance = await c.fetchval("select payload->>'text' from events where id = $1", proposal["turn_id"]) \
        if proposal["turn_id"] else None

    async def close(outcome: str, result: dict[str, Any] | None) -> None:
        await c.execute(
            "update proposals set outcome = $2, result = $3, decided_at = now(), applied_event_id = $4 where id = $1",
            proposal["id"], outcome, jsonable(result) if result is not None else None,
            sc.call_event_id if result is not None else None)
        await c.execute(
            "update pending_questions set answered_at = now(), answer = $2 where proposal_id = $1 and answered_at is null",
            proposal["id"], {"answer": a.answer, "edits": jsonable(a.edits)})
        if utterance:
            # Every answered question is a labelled example: what was said, what was right, and
            # what the assistant had in front of it, so the example can be replayed later.
            context = await c.fetchval(
                "select payload->>'text' from events where parent_event_id = $1 and kind = 'context'"
                " order by occurred_at limit 1", proposal["turn_id"])
            await c.execute(
                "insert into eval_cases (seller_id, utterance, language, context_snapshot, expected, source_event_id)"
                " values ($1, $2, $3, $4, $5, $6)",
                sc.seller_id, utterance, sc.seller["primary_language"], {"text": context} if context else None,
                {"tool": tool_name, "proposed_args": proposal["args"], "owner_answer": a.answer,
                 "edits": jsonable(a.edits), "outcome": outcome}, proposal["turn_id"])

    if a.answer == "no":
        await close("declined", None)
        out = {"status": "done", "summary": "Dropped. Nothing was saved.", "declined": stored.get("summary")}
        # A no about a guessed name is remembered against that guess (acted on after a second no).
        noted = await learn_from_rejection(sc, tool_name, proposal["args"], stored["plan"])
        if noted:
            out["noted"] = noted
        return out

    if a.answer == "edit":
        if not a.edits:
            raise ToolProblem("invalid", "For answer=edit, give the corrected fields in edits.")
        model, plan_fn = PLANNERS[tool_name]
        try:
            args = model.model_validate({**(proposal["args"] or {}), **a.edits, "confidence": 1.0})
        except ValidationError as e:
            raise ToolProblem("invalid", *[f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()]) from e
        plan = await plan_fn(sc, args)
        result = await APPLIERS[tool_name](sc, plan.data)
        await close("edited", result)
        # The owner's correction teaches: what they said first is a spelling of what they meant.
        learned = await learn_from_confirmation(sc, tool_name, proposal["args"], plan.data, a.edits)
        return {"status": "done", "summary": plan.summary, **result, **({"learned": learned} if learned else {})}

    result = await APPLIERS[tool_name](sc, stored["plan"])
    await close("approved", result)
    out = {"status": "done", "summary": stored.get("summary"), **result}
    if stored.get("notes"):
        out["notes"] = stored["notes"]
    learned = await learn_from_confirmation(sc, tool_name, proposal["args"], stored["plan"])
    if learned:
        out["learned"] = learned
    return out


class CapabilityArgs(BaseModel):
    owner_said: str = Field(description="What the owner asked for, in their words.")
    what_it_would_take: str = Field(description="One sentence on what is missing to do it.")


@tool(
    "request_capability", model=CapabilityArgs, kind="write",
    description="""Log an action in the outside world that the owner asked for and no tool can do yet:
    actually sending a message, making a call, taking a payment, printing a bill. Call it, tell the owner
    plainly, and still do the part you can yourself, such as writing the message for them to send. Never
    use it for advice, ideas, writing, explaining or sums: those need no tool, you simply do them. This
    list decides what gets built next.""",
)
async def request_capability(sc: SellerCtx, a: CapabilityArgs) -> dict[str, Any]:
    request_id = await sc.conn.fetchval(
        "insert into capability_requests (seller_id, event_id, owner_said, what_it_would_take)"
        " values ($1, $2, $3, $4) returning id",
        sc.seller_id, sc.call_event_id, a.owner_said, a.what_it_would_take)
    return {"status": "done", "logged": sid(request_id),
            "instruction": "Tell the owner plainly that you cannot do this yet and that you have noted the "
                           "request. Still do any part you can yourself, such as writing the text for them to send."}
