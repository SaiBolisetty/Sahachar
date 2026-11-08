"""Things said in passing. A second look proposes them; code keeps only what the owner's own
words support, never overwrites, never invents a person, and never asks a question."""
from __future__ import annotations

import json

import pytest

from channels.agent import Agent
from tests.fakes import FakeGenai, say

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def notice(call, text: str, *facts: dict, source: str | None = None) -> dict:
    turn = (await call("turn_begin", text=text, source=source))["turn_id"]
    return await call("notice_facts", _turn=turn, facts=list(facts))


async def facts_of(call, name: str) -> dict[str, str]:
    graph = await call("inspect_graph")
    node = next(n for n in graph["nodes"] if n["name"] == name or (name == "business" and n["kind"] == "business"))
    detail = await call("inspect_node", id=node["id"])
    return {f["predicate"]: str(f["object_value"]) for f in detail["facts"] if f["valid_to"] is None}


async def test_a_fact_in_the_owners_own_words_is_kept(call):
    res = await notice(call, "main roz lagbhag 40 plate khana banata hoon",
                       {"subject": "business", "predicate": "daily plates", "value": "lagbhag 40 plate"})
    assert res["kept"] == [{"about": "business", "predicate": "daily_plates", "value": "lagbhag 40 plate"}]
    assert res["summary"] == "Also noted: business daily plates = lagbhag 40 plate"
    assert (await facts_of(call, "business"))["daily_plates"] == "lagbhag 40 plate"


async def test_a_figure_the_owner_did_not_say_is_dropped(call):
    res = await notice(call, "shop morning open chestanu, night close chestanu",
                       {"subject": "business", "predicate": "opens_at", "value": "9 am"})
    assert res["kept"] == [] and "not in the owner's message" in res["dropped"][0]["why"]


async def test_what_is_already_saved_is_never_changed(call):
    res = await notice(call, "ippudu roju 60 plates chestunna",
                       {"subject": "business", "predicate": "daily_plates", "value": "60 plates"})
    assert res["kept"] == [] and res["dropped"][0]["why"] == "already known"
    assert (await facts_of(call, "business"))["daily_plates"] == "lagbhag 40 plate"      # a change goes through the owner


async def test_only_people_the_owner_mentioned_and_the_assistant_knows(call):
    await call("remember_entity", kind="person", name="Ravi")
    res = await notice(
        call, "maa helper Ravi ki nelaki 8000 jeetham",
        {"subject": "Ravi", "role": "helper", "predicate": "monthly_salary", "value": "8000"},
        {"subject": "Suresh", "predicate": "monthly_salary", "value": "8000"},           # not in the message
        {"subject": "jeetham", "predicate": "amount", "value": "8000"})                  # a word, not anyone known
    assert {"about": "Ravi", "role": "helper"} in res["kept"]
    assert {"about": "Ravi", "predicate": "monthly_salary", "value": "8000"} in res["kept"]
    assert [d["about"] for d in res["dropped"]] == ["Suresh", "jeetham"]
    graph = await call("inspect_graph")
    names = {n["id"]: n["name"] for n in graph["nodes"]}
    assert ("Ravi", "works_for") in {(names[e["from_entity_id"]], e["relation"]) for e in graph["edges"]}
    assert "Suresh" not in names.values() and "jeetham" not in names.values()            # nobody was created


async def test_a_role_already_given_is_left_alone(call):
    await call("remember_entity", kind="customer", name="Lakshmi")
    res = await notice(call, "Lakshmi maa supplier kuda", {"subject": "Lakshmi", "role": "supplier"})
    assert res["kept"] == []


async def test_an_id_must_be_exactly_as_written_and_a_photo_is_never_noted(call):
    wrong = await notice(call, "na UPI id sai@okaxis",
                         {"subject": "business", "predicate": "upi_id", "value": "sai@oksbi"})
    assert wrong["kept"] == [] and "exactly as the owner wrote" in wrong["dropped"][0]["why"]
    photo = await notice(call, "[PHOTO the owner sent, as read for you]\nShop opens at 7",
                         {"subject": "business", "predicate": "opens_at", "value": "7"}, source="photo")
    assert photo["kept"] == [] and photo["dropped"][0]["why"] == "read from a photo"


async def test_the_reply_goes_out_first_and_what_was_noted_follows(app, brain, seller):
    proposed = json.dumps({"facts": [{"subject": "business", "predicate": "closed_on", "value": "Sunday"}]})
    agent = Agent(app.settings, brain, FakeGenai([say("Sare, gurthu pettukunta.")], plain=[proposed]))
    events: list[dict] = []

    async def on_event(event: dict) -> None:
        events.append(event)

    result = await agent.run_turn(seller, "memu Sunday roju shop close chestam", channel="test", on_event=on_event)
    assert events[-1]["type"] == "result" and "noticed" not in events[-1]["result"]       # the reply did not wait
    assert result["noticed"] == [{"about": "business", "predicate": "closed_on", "value": "Sunday"}]
    asked = agent.genai.models.plain_calls[0]
    assert "memu Sunday roju shop close chestam" in asked["contents"]
    assert asked["config"].response_mime_type == "application/json"
    trace = await brain.call("inspect_turn", {"turn_id": result["turn_id"]}, seller_id=seller)
    assert "notice_facts" in str(trace)                                                    # visible in "what happened inside"


async def test_with_nobody_listening_it_happens_behind_the_reply(app, brain, seller):
    proposed = json.dumps({"facts": [{"subject": "business", "predicate": "opens_at", "value": "7 gantalaki"}]})
    agent = Agent(app.settings, brain, FakeGenai([say("Sare.")], plain=[proposed]))
    result = await agent.run_turn(seller, "roju udayam 7 gantalaki shop open chestanu", channel="test")
    assert "noticed" not in result
    await agent.settle()
    graph = await brain.call("inspect_graph", {}, seller_id=seller)
    business = next(n for n in graph["nodes"] if n["kind"] == "business")
    detail = await brain.call("inspect_node", {"id": business["id"]}, seller_id=seller)
    assert "7 gantalaki" in str(detail["facts"])


async def test_a_few_words_or_a_broken_answer_get_no_second_look(app, brain, seller):
    agent = Agent(app.settings, brain, FakeGenai([say("Namaste.")], plain=["should never be used"]))
    await agent.run_turn(seller, "hello namaste", channel="test")
    await agent.settle()
    assert agent.genai.models.plain_calls == []

    async def on_event(event: dict) -> None:
        pass

    broken = Agent(app.settings, brain, FakeGenai([say("Sare.")], plain=["this is not json"]))
    result = await broken.run_turn(seller, "memu roju 40 plates chestam ani cheppanu", channel="test", on_event=on_event)
    assert result["noticed"] == [] and result["reply"] == "Sare."
