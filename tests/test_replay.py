"""The replay harness itself: its scoring rules, a whole case end to end with a scripted
model, and the dry replay of an example an owner answered."""
from __future__ import annotations

import pytest

from channels.agent import Agent
from evals import harness
from tests.fakes import FakeGenai, say, use

pytestmark = pytest.mark.asyncio(loop_scope="session")

STATE = ["node Lakshmi kind=person role=customer link=customer_of", "item Avakaya 400/kg",
         "order Lakshmi: 2 x Avakaya total=800 status=received", "money in 300 category=payment method=upi who=Lakshmi note=-"]


def score(expect: dict, reply: str = "Sare, save chesanu.", steps: list | None = None, state: list | None = None,
          said: str = "Lakshmi 300 ichindi", language: str = "te") -> list[str]:
    return harness.check(expect, said=said, language=language, reply=reply, steps=steps or [], state=state or STATE)


def step(tool: str, status: str = "done", **args) -> dict:
    return {"tool": tool, "status": status, "args": args}


def test_the_case_file_loads_and_is_consistent():
    businesses, cases = harness.load_cases()
    assert len(cases) >= 50 and {c["business"] for c in cases} <= set(businesses)


def test_scoring_rules():
    assert score({"calls": ["record_money"], "saved": ["money in 300.*who=Lakshmi"], "count": {"order": 1}},
                 steps=[step("record_money", amount_inr=300)]) == []
    assert "did not call record_money" in score({"calls": ["record_money"]})
    assert score({"writes_only": []}, steps=[step("compute", "ok")]) == []          # reading is not saving
    assert score({"writes_only": []}, steps=[step("update_order")])[0].startswith("saved through ['update_order']")
    assert score({"not_saved": ["^order "]})[0].startswith("saved something it should not have")
    assert score({"saved_or_asks": ["money out 850"]}, steps=[step("record_money", "needs_confirmation")]) == []
    assert score({"saved_or_asks": ["money out 850"]}) == ["neither saved /money out 850/ nor asked the owner"]
    assert score({"estimate": True}, reply="Market lo ~₹180 untundi.") == []
    assert score({"estimate": False}, reply="Market lo ~₹180 untundi.") != []
    assert score({"args": {"record_money": "electric"}}, steps=[step("record_money", category="rent")]) != []


def test_every_reply_is_held_to_the_basics():
    assert "markdown in the reply" in score({}, reply="**Saved**")
    assert "reply is in Telugu script, expected latin" in score({}, reply="సరే, save chesanu")
    assert "reply addresses the owner informally" in score({}, reply="Nee order save chesanu")
    assert "no real reply" in score({}, reply="")
    assert "record_order returned an error" in score({}, steps=[step("record_order", "error")])


def test_judging_what_an_owner_answered():
    yes = {"tool": "record_money", "proposed_args": {"amount_inr": 500, "direction": "in", "confidence": 0.7}, "owner_answer": "yes"}
    assert harness.judge_stored(yes, [("record_money", {"amount_inr": 500.0, "direction": "in"})]) == []
    assert harness.judge_stored(yes, [("record_money", {"amount_inr": 300})])[0].startswith("record_money was proposed with different")
    assert harness.judge_stored(yes, [("compute", {})]) == ["did not propose record_money"]
    edited = {**yes, "owner_answer": "edit", "edits": {"amount_inr": 300}}
    assert harness.judge_stored(edited, [("record_money", {"amount_inr": 300})]) == []
    refused = {**yes, "owner_answer": "no"}
    assert harness.judge_stored(refused, [("record_money", {"amount_inr": 500})]) != []
    assert harness.judge_stored(refused, [("recall", {"query": "Lakshmi"})]) == []


async def test_a_case_runs_on_a_throwaway_business_and_cleans_up(app, brain):
    businesses, _ = harness.load_cases()
    case = {"id": "t", "business": "pickles", "say": "Sunitha ki 1 kg gongura",
            "expect": {"calls": ["record_order"], "saved": ["order Sunitha.*total=350"], "count": {"order": 2}}}
    before = await brain.call("sellers_list")
    agent = Agent(app.settings, brain, FakeGenai([
        use("record_order", customer="Sunitha", lines=[{"item": "Gongura", "qty": 1}], confidence=0.95),
        say("Sunitha gari order save chesanu.")]))
    out = await harness.run_case(app, brain, agent, case, businesses["pickles"])
    assert out.passed, out.failures
    assert "node Ramesh kind=person role=supplier link=buys_from" in out.state
    after = await brain.call("sellers_list")
    assert len(after["sellers"]) == len(before["sellers"])          # the business is gone again


async def test_a_busy_model_is_waited_out_not_counted_as_wrong(app, brain):
    businesses, _ = harness.load_cases()
    agent = Agent(app.settings, brain, FakeGenai([]))            # every model call fails
    out = await harness.run_case(app, brain, agent, {"id": "t", "business": "tailor", "say": "hello"},
                                 businesses["tailor"], pause=0.01)
    assert not out.passed and "not judged" in out.failures[0]


async def test_an_answered_question_becomes_a_replayable_example(app, brain, call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg")
    turn = (await call("turn_begin", text="Lakshmi ki 80 kg avakaya kavali"))["turn_id"]
    asked = await call("record_order", _turn=turn, customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 80}], confidence=0.9)
    assert asked["status"] == "needs_confirmation"                 # a large quantity is always checked
    assert (await call("confirm", proposal_id=asked["proposal_id"], answer="yes"))["status"] == "done"
    rows = [r for r in await harness.stored_cases(app) if r["utterance"] == "Lakshmi ki 80 kg avakaya kavali"]
    assert rows and "Avakaya" in rows[0]["context_snapshot"]["text"]
    same = FakeGenai([use("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 80}]), say("Sare.")])
    assert (await harness.run_stored(brain, app.settings, same, rows[0])).passed
    other = FakeGenai([use("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 8}]), say("Sare.")])
    assert not (await harness.run_stored(brain, app.settings, other, rows[0])).passed
