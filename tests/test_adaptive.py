"""A business that is not pickles, starting from nothing: a tailor mentions two people in
passing. Nobody should float in the graph, a reminder about someone new should just work,
and what was saved should be visible straight away."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


def triples(graph: dict) -> set[tuple[str, str, str]]:
    names = {n["id"]: n["name"] for n in graph["nodes"]}
    return {(names[e["from_entity_id"]], e["relation"], names[e["to_entity_id"]]) for e in graph["edges"]}


async def test_reminder_about_someone_new_saves_them(call):
    res = await call("schedule_commitment", kind="deliver", title="Sai ki pant pampali", when="repu", about="Sai")
    assert res["status"] == "done", res
    assert res["reminder"]["about"] == "Sai" and "Sai is new to me" in " ".join(res["notes"])
    graph = await call("inspect_graph")
    assert ("Sai", "known_to", "Sai Pickles") in triples(graph)   # not a loose dot
    assert [c["title"] for c in graph["commitments"]] == ["Sai ki pant pampali"]


async def test_a_role_links_the_person_properly(call):
    res = await call("schedule_commitment", kind="reminder", title="Jaswanth daggara chokka kolthalu teskovali",
                     when="repu", about="Jaswanth", about_kind="customer")
    assert res["status"] == "done"
    helper = await call("remember_entity", kind="helper", name="Ravi")
    assert helper["status"] == "done"
    links = triples(await call("inspect_graph"))
    assert ("Jaswanth", "customer_of", "Sai Pickles") in links
    assert ("Ravi", "works_for", "Sai Pickles") in links


async def test_learning_the_role_replaces_the_plain_link(call):
    assert (await call("set_item", name="Pant stitching", price_inr=450))["status"] == "done"
    assert (await call("record_order", customer="Sai", lines=[{"item": "Pant stitching", "qty": 1}]))["status"] == "done"
    links = triples(await call("inspect_graph"))
    assert ("Sai", "customer_of", "Sai Pickles") in links
    assert ("Sai", "known_to", "Sai Pickles") not in links


async def test_a_new_person_reached_through_a_link_is_tied_in_too(call):
    await call("link", source="Padma", source_kind="person", relation="mother_of", target="Jaswanth")
    links = triples(await call("inspect_graph"))
    assert ("Padma", "mother_of", "Jaswanth") in links and ("Padma", "known_to", "Sai Pickles") in links


async def test_tomorrows_reminders_are_visible_today(call):
    plan = await call("compute", kind="today_plan")
    assert plan["reminders_and_tasks"] == []                      # nothing is due today
    coming = {(c["title"], c["about"]) for c in plan["coming_up"]}
    assert coming == {("Sai ki pant pampali", "Sai"), ("Jaswanth daggara chokka kolthalu teskovali", "Jaswanth")}
    assert all(c["when"].startswith("tomorrow") for c in plan["coming_up"])


async def test_an_undated_task_shows_up_under_today(call):
    assert (await call("schedule_commitment", kind="todo", title="machine service cheyinchali"))["status"] == "done"
    plan = await call("compute", kind="today_plan")
    assert [t["title"] for t in plan["reminders_and_tasks"]] == ["machine service cheyinchali"]


async def test_history_carries_the_tool_chips(call):
    turn = (await call("turn_begin", text="Kiran ki repu call cheyali"))["turn_id"]
    await call("schedule_commitment", _turn=turn, kind="call", title="Kiran ki call cheyali", when="repu", about="Kiran")
    await call("turn_end", turn_id=turn, reply="Sare, repu gurthu chestanu.")
    latest = (await call("inspect_turns", limit=1))["turns"][0]
    assert latest["tools"] == [{"tool": "schedule_commitment", "status": "done"}]


async def test_context_says_when_the_business_itself_is_unknown(call):
    begin = await call("turn_begin", text="naadi ye business")
    assert "ABOUT THE BUSINESS: nothing is saved yet" in begin["context"]
    await call("remember_fact", subject="business", predicate="business_type", value="tailoring")
    again = await call("turn_begin", text="naadi ye business")
    assert "business_type=tailoring" in again["context"] and "nothing is saved yet" not in again["context"]


async def test_upkeep_links_people_saved_before_this_rule(app, brain, seller, call):
    async with app.db.seller_tx(seller) as conn:
        await conn.execute("insert into entities (seller_id, kind, name) values ($1, 'person', 'Old Loose Person')", seller)
    assert ("Old Loose Person", "known_to", "Sai Pickles") not in triples(await call("inspect_graph"))
    tick = await brain.call("maintenance_tick", {})
    assert tick["people_linked"] >= 1
    assert ("Old Loose Person", "known_to", "Sai Pickles") in triples(await call("inspect_graph"))


async def test_sums_go_through_the_calculator(call):
    res = await call("calculate", expression="2.5 * 180 + 450", what="cloth plus stitching")
    assert res["status"] == "ok" and res["value"] == 900 and res["value_inr"] == "₹900"
    assert res["says"] == "cloth plus stitching: 2.5 * 180 + 450 = 900"
    assert (await call("calculate", expression="1,200 * 2"))["status"] == "invalid"
    assert (await call("calculate", expression="__import__('os').getcwd()"))["status"] == "invalid"


async def test_a_role_learned_through_a_reminder_replaces_the_plain_link(call):
    # Padma was added in passing, with a plain link. A reminder now says she is a customer.
    assert ("Padma", "known_to", "Sai Pickles") in triples(await call("inspect_graph"))
    res = await call("schedule_commitment", kind="reminder", title="Padma ki blouse ivvali", when="ellundi",
                     about="Padma", about_kind="customer")
    assert res["status"] == "done", res
    links = triples(await call("inspect_graph"))
    assert ("Padma", "customer_of", "Sai Pickles") in links and ("Padma", "known_to", "Sai Pickles") not in links


async def test_a_real_link_to_the_business_replaces_the_plain_one(call):
    assert (await call("remember_entity", kind="person", name="Rani"))["status"] == "done"
    assert ("Rani", "known_to", "Sai Pickles") in triples(await call("inspect_graph"))
    assert (await call("link", source="Rani", relation="works_for", target="business"))["status"] == "done"
    links = triples(await call("inspect_graph"))
    assert ("Rani", "works_for", "Sai Pickles") in links and ("Rani", "known_to", "Sai Pickles") not in links


async def test_nobody_floats_whatever_the_owner_calls_them(call):
    for kind, name in (("student", "Rahul"), ("shop", "Sri Lakshmi Traders"), ("place", "Ameerpet")):
        assert (await call("remember_entity", kind=kind, name=name))["status"] == "done"
    graph = await call("inspect_graph")
    linked = {a for a, relation, b in triples(graph) if relation == "known_to"}
    assert {"Rahul", "Sri Lakshmi Traders", "Ameerpet"} <= linked
