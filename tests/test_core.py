"""The core, end to end, through the MCP layer: a pickle business from its first product to
a reminder about the Sai who owes money. Tests in this module share one seller and build on
each other, in order, the way a real week does."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.conftest import Caller, make_seller, purge_seller

IST = ZoneInfo("Asia/Kolkata")
pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_new_business_starts_with_one_node(call):
    graph = await call("inspect_graph")
    assert [n["kind"] for n in graph["nodes"]] == ["business"]
    assert graph["layers"]["edges"] == 0


async def test_products_and_price_history(call):
    added = await call("set_item", name="Mango pickle 500g", price_inr=350, aliases=["pedda dabba mango", "avakaya 500"])
    assert added["status"] == "done" and added["created"] is True
    small = await call("set_item", name="Mango pickle 250g", price_inr=200, aliases=["chinna dabba mango"])
    assert small["status"] == "done"
    changed = await call("set_item", name="Mango pickle 500g", price_inr=380)
    assert changed["status"] == "done" and changed["created"] is False and changed["price_changed"] is True
    assert "₹350 to ₹380" in changed["summary"]
    no_price = await call("set_item", name="Gongura pickle 500g")
    assert no_price["status"] == "invalid" and "price" in no_price["problems"][0].lower()


async def test_order_total_is_computed_not_supplied(call):
    order = await call("record_order", customer="Sunitha", lines=[{"item": "pedda dabba mango", "qty": 2}], due="sunday")
    assert order["status"] == "done", order
    assert order["order"]["number"] == "#1" and order["order"]["total_inr"] == 760
    assert "new customer" in order["notes"][0]
    second = await call("record_order", customer="Sai Kumar", delivery_inr=60,
                        lines=[{"item": "Mango pickle 500g", "qty": 3}])
    assert second["order"]["number"] == "#2" and second["order"]["total_inr"] == 1200


async def test_unknown_product_is_refused_with_the_catalogue(call):
    res = await call("record_order", customer="Sunitha", lines=[{"item": "lemon pickle", "qty": 1}])
    assert res["status"] == "not_found"
    assert "Mango pickle 500g" in res["problems"][0]


async def test_special_price_and_large_quantity_ask_first(call):
    res = await call("record_order", customer="Sunitha", lines=[{"item": "Mango pickle 500g", "qty": 60, "unit_price_inr": 300}])
    assert res["status"] == "needs_confirmation"
    why = " ".join(res["why"])
    assert "instead of the usual ₹380" in why and "large quantity" in why
    declined = await call("confirm", proposal_id=res["proposal_id"], answer="no")
    assert declined["status"] == "done"
    orders = await call("compute", kind="orders", person="Sunitha")
    assert orders["count"] == 1  # nothing was saved


async def test_two_sais_and_the_payment(call):
    assert (await call("remember_entity", kind="customer", name="Sai Priya"))["status"] == "done"
    # "Sai" is two people. A payment is money, so even the sensible guess is checked with the owner.
    begin = await call("turn_begin", text="sai 500 pampinchadu")
    turn = begin["turn_id"]
    names = {m["name"] for m in begin["mentions"]}
    assert {"Sai Kumar", "Sai Priya"} <= names
    paid = await call("record_money", _turn=turn, direction="in", amount_inr=500, counterparty="Sai", method="upi")
    assert paid["status"] == "needs_confirmation"
    assert "Sai Kumar, the only one with money pending" in " ".join(paid["why"])
    # The model cannot answer its own question inside the same turn.
    own = await call("confirm", _turn=turn, proposal_id=paid["proposal_id"], answer="yes")
    assert own["status"] == "invalid" and "not answered yet" in own["problems"][0]
    # The owner taps yes (no turn: a direct action), and only then is it saved.
    ok = await call("confirm", proposal_id=paid["proposal_id"], answer="yes")
    assert ok["status"] == "done" and ok["still_pending_inr"] == 700
    again = await call("confirm", proposal_id=paid["proposal_id"], answer="yes")
    assert again["status"] == "invalid"


async def test_ambiguity_without_a_tiebreak_asks_which(call):
    res = await call("record_order", customer="Sai", lines=[{"item": "Mango pickle 250g", "qty": 1}])
    assert res["status"] == "ambiguous"
    assert {c["name"] for c in res["candidates"]} == {"Sai Kumar", "Sai Priya"}
    assert any(c["pending"] == "₹700" for c in res["candidates"])


async def test_repu_sai_ki_dabbulu_gurthu_chey(call, app, seller):
    res = await call("schedule_commitment", kind="collect", title="Sai nunchi dabbulu teesukovali", when="repu", about="Sai")
    assert res["status"] == "done", res
    reminder = res["reminder"]
    assert reminder["about"] == "Sai Kumar"
    assert "₹700" in reminder["details"] and "#2" in reminder["details"]  # looked up, never stated by the owner
    assert reminder["when"].startswith("tomorrow") and reminder["when"].endswith("9:00 AM")
    assert "only one with money pending" in res["notes"][0]
    async with app.db.seller_tx(seller) as conn:
        job = await conn.fetchrow("select run_at, status, job_type from scheduled_jobs order by created_at desc limit 1")
    tomorrow = (datetime.now(IST) + timedelta(days=1)).date()
    assert job["status"] == "queued" and job["job_type"] == "send_reminder"
    assert job["run_at"].astimezone(IST) == datetime.combine(tomorrow, datetime.min.time(), IST).replace(hour=9)


async def test_nenu_repu_orders_teskonu(call):
    closed = await call("set_calendar", day="repu", status="closed", note="owner said no orders")
    assert closed["status"] == "done" and closed["calendar"]["status"] == "closed"
    order = await call("record_order", customer="Sunitha", lines=[{"item": "Mango pickle 250g", "qty": 1}], due="tomorrow")
    assert order["status"] == "needs_confirmation"
    assert "marked closed" in " ".join(order["why"])
    edited = await call("confirm", proposal_id=order["proposal_id"], answer="edit", edits={"due": "ellundi"})
    assert edited["status"] == "done" and edited["order"]["number"] == "#3"


async def test_production_plan_and_materials(call):
    recipe = await call("set_recipe", item="Mango pickle 500g", yield_qty=1,
                        materials=[{"material": "Raw mango", "qty": 0.6, "unit": "kg"}, {"material": "Oil", "qty": 0.1, "unit": "litre"}])
    assert recipe["status"] == "done"
    stock = await call("record_stock_move", material="Raw mango", qty=2, unit="kg", direction="in", cost_inr=120, supplier="Ramesh")
    assert stock["status"] == "done" and stock["stock"]["on_hand"] == "2 kg"
    plan = await call("compute", kind="week_plan", date_from="today", date_to="+10d")
    made = {p["product"]: p["to_make"] for p in plan["products"]}
    assert made["Mango pickle 500g"] == "5 pc" and made["Mango pickle 250g"] == "1 pc"
    need = await call("compute", kind="material_needed", date_from="today", date_to="+10d")
    mango = next(m for m in need["materials"] if m["material"] == "Raw mango")
    assert mango == {"material": "Raw mango", "needed": "3 kg", "in_stock": "2 kg", "to_buy": "1 kg"}
    assert need["no_recipe_yet"] == ["Mango pickle 250g"]


async def test_pending_and_today(call):
    pending = await call("compute", kind="pending")
    by = {p["name"]: p["pending_inr"] for p in pending["by_person"]}
    assert by == {"Sunitha": 960, "Sai Kumar": 700} and pending["total_pending_inr"] == 1660
    one = await call("compute", kind="pending", person="Sunitha")
    assert one["pending_inr"] == 960 and len(one["orders"]) == 2
    today = await call("compute", kind="today_plan")
    assert today["pending_money_inr"] == 1660 and today["calendar"] == "open"
    priced = await call("compute", kind="order_total", lines=[{"item": "chinna dabba mango", "qty": 3}], delivery_inr=40)
    assert priced["total_inr"] == 640


async def test_order_moves_through_stages_and_payment_closes_the_reminder(call):
    packed = await call("update_order", order="#2", status="packed")
    assert packed["status"] == "done" and packed["order"]["status"] == "packed"
    not_a_status = await call("update_order", order="#2", status="paid")
    assert not_a_status["status"] == "invalid" and "record_money" in not_a_status["problems"][0]
    more = await call("update_order", customer="Sai Kumar", set_quantities=[{"item": "Mango pickle 500g", "qty": 4}])
    assert more["status"] == "done" and more["order"]["total_inr"] == 1580 and more["order"]["balance_inr"] == 1080
    paid = await call("record_money", direction="in", amount_inr=1080, counterparty="Sai Kumar", method="cash", confidence=0.95)
    assert paid["status"] == "done" and paid["still_pending_inr"] == 0
    assert paid["reminders_closed"] == 1  # the "collect from Sai" reminder is finished by the payment
    cancel = await call("update_order", order="#3", status="cancelled")
    assert cancel["status"] == "needs_confirmation"  # destructive: always asks


async def test_graph_grows_from_ordinary_talk(call):
    lives = await call("link", source="Sunitha", relation="lives in", target="Kukatpally", target_kind="place")
    assert lives["status"] == "done" and lives["created"] is True
    await call("link", source="Lakshmi", source_kind="person", relation="sister_of", target="Sunitha")
    await call("remember_fact", subject="Sunitha", predicate="Prefers spice", value="low")
    await call("remember_fact", subject="business", predicate="delivery_rule", value="no COD outside Telangana")
    changed = await call("remember_fact", subject="Sunitha", predicate="prefers_spice", value="medium")
    assert changed["replaced_older_value"] is True
    await call("remember_vocabulary", phrase="pedda dabba", means="500g jar")

    graph = await call("inspect_graph")
    kinds = sorted({n["kind"] for n in graph["nodes"]})
    assert kinds == ["business", "item", "material", "person", "place"]
    names = {n["id"]: n["name"] for n in graph["nodes"]}
    triples = {(names[e["from_entity_id"]], e["relation"], names[e["to_entity_id"]]) for e in graph["edges"]}
    assert ("Sunitha", "lives_in", "Kukatpally") in triples
    assert ("Lakshmi", "sister_of", "Sunitha") in triples
    assert ("Sunitha", "buys", "Mango pickle 500g") in triples          # from the order
    assert ("Sunitha", "customer_of", "Sai Pickles") in triples         # from the order
    assert ("Sai Pickles", "sells", "Mango pickle 500g") in triples     # from set_item
    assert ("Ramesh", "supplies", "Raw mango") in triples               # from the purchase
    assert ("Mango pickle 500g", "made_from", "Raw mango") in triples   # from the recipe
    assert graph["layers"]["facts"] == 2 and graph["layers"]["facts_superseded"] == 1
    assert graph["layers"]["vocabulary"] == 1


async def test_recall_and_context_across_scripts(call):
    found = await call("recall", query="Sunitha")
    assert found["found"] >= 1
    memory = found["memory"]
    assert "prefers_spice=medium" in memory and "lives_in -> Kukatpally" in memory and "PENDING ₹960" in memory
    # Telugu script in, Latin-script node out.
    begin = await call("turn_begin", text="రేపు సునీతకి రెండు పెద్ద డబ్బాలు పంపాలి")
    assert "Sunitha" in {m["name"] for m in begin["mentions"]}
    context = begin["context"]
    assert "Mango pickle 500g" in context and "delivery_rule" in context and '"pedda dabba" = ' in context
    assert "closed" in context  # tomorrow's calendar mark
    assert begin["stats"]["open_orders"] == 3  # 1, 2 (packed) and 3


async def test_turn_is_traceable_step_by_step(call):
    begin = await call("turn_begin", text="Sunitha ki inkoka chinna dabba")
    turn = begin["turn_id"]
    order = await call("record_order", _turn=turn, customer="Sunitha", lines=[{"item": "chinna dabba mango", "qty": 1}], confidence=0.95)
    assert order["status"] == "done"
    end = await call("turn_end", turn_id=turn, reply="Sare, order #4 save chesanu.", model="test", tokens_in=1200, tokens_out=40, ms=900)
    assert end["status"] == "ok" and end["cost_inr"] > 0
    trace = await call("inspect_turn", turn_id=turn)
    assert trace["text"] == "Sunitha ki inkoka chinna dabba" and trace["reply"]["text"].startswith("Sare")
    step = trace["steps"][0]
    assert step["tool"] == "record_order" and step["status"] == "done"
    assert step["proposal"]["decision"] == "auto" and step["proposal"]["risk"] == "money"
    assert {t["name"] for t in step["touched"]} >= {"Sunitha", "Mango pickle 250g"}
    turns = await call("inspect_turns", limit=5)
    assert turns["turns"][0]["id"] == turn and turns["turns"][0]["tool_calls"] == 1
    # The reply and the owner's words are now in the short conversation buffer.
    nxt = await call("turn_begin", text="adi ellundi ki kavali")
    assert "owner: Sunitha ki inkoka chinna dabba" in nxt["context"]


async def test_owner_can_ask_to_always_be_asked(call):
    await call("remember_fact", subject="business", predicate="confirmation_policy", value="ask")
    res = await call("set_calendar", day="sunday", status="closed", confidence=1.0)
    assert res["status"] == "needs_confirmation" and "always check" in " ".join(res["why"])
    await call("confirm", proposal_id=res["proposal_id"], answer="no")
    back = await call("remember_fact", subject="business", predicate="confirmation_policy", value="default")
    assert back["status"] == "needs_confirmation"  # the rule applies to changing the rule, too
    assert (await call("confirm", proposal_id=back["proposal_id"], answer="yes"))["status"] == "done"


async def test_forget_always_asks_and_erase_keeps_the_books(call):
    res = await call("forget", what="node", subject="Lakshmi", erase=True, confidence=1.0)
    assert res["status"] == "needs_confirmation"
    assert (await call("confirm", proposal_id=res["proposal_id"], answer="yes"))["status"] == "done"
    graph = await call("inspect_graph")
    assert "Lakshmi" not in {n["name"] for n in graph["nodes"]}
    assert graph["layers"]["orders"] == 4  # orders are business records and stay


async def test_reminder_is_delivered_with_the_live_amount(call, app, brain, seller):
    made = await call("schedule_commitment", kind="collect", title="Sunitha dabbulu", when="+1h", about="Sunitha")
    assert made["status"] == "done"
    async with app.db.admin_tx() as conn:
        await conn.execute(
            "update scheduled_jobs set run_at = now() - interval '1 minute' where seller_id = $1 and status = 'queued'"
            " and commitment_id = (select id from commitments where seller_id = $1 and title = 'Sunitha dabbulu')", seller)
    claimed = await brain.call("jobs_claim_due", {"limit": 50})
    mine = [j for j in claimed["jobs"] if j["seller_id"] == seller]
    assert len(mine) == 1
    sent = await call("reminder_deliver", job_id=mine[0]["id"])
    assert sent["sent"] is True
    assert sent["text"].startswith("Gurthu chestunnanu: Sunitha dabbulu") and "₹1,160" in sent["text"]
    inbox = await call("notifications_poll")
    assert inbox["notifications"][-1]["text"] == sent["text"]
    assert [b["id"] for b in inbox["notifications"][-1]["buttons"]] == ["done", "snooze"]


async def test_capability_request_and_episode(call):
    logged = await call("request_capability", owner_said="Sunitha ki WhatsApp lo bill pampu",
                        what_it_would_take="a tool that sends messages to customers")
    assert logged["status"] == "done"
    episode = await call("episode_build")
    assert episode["built"] is True and episode["turns"] >= 3
    graph = await call("inspect_graph")
    assert graph["layers"]["episodes"] == 1 and graph["layers"]["capability_requests"] == 1
    assert graph["layers"]["eval_cases"] >= 1  # an answered question with a known utterance is a labelled example


async def test_sellers_are_isolated(app, brain, call):
    other = await make_seller(brain, name="Lakshmi", business="Lakshmi Sweets")
    try:
        theirs = Caller(brain, other)
        assert (await theirs("recall", query="Sunitha"))["found"] == 0
        assert (await theirs("compute", kind="pending"))["people"] == 0
        assert (await theirs("inspect_graph"))["layers"]["nodes"] == 1
        refused = await theirs("record_order", customer="Sunitha", lines=[{"item": "Mango pickle 500g", "qty": 1}])
        assert refused["status"] == "not_found"  # the other business has no such product
    finally:
        await purge_seller(app, other)
