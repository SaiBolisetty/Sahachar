"""Corrections. A wrong money entry can be fixed or removed and the books follow, the wrong
entry stays in the history, an advance is set against the next order, and the last thing
saved can be taken back."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
import pytest_asyncio

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def owes(call, name: str) -> float:
    return float((await call("compute", kind="pending", person=name))["pending_inr"])


async def money(call, **filters) -> dict:
    return await call("compute", kind="payments", **filters)


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def shop(call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg")
    await call("set_item", name="Gongura", price_inr=350, unit="kg")
    await call("remember_entity", kind="customer", name="Lakshmi")
    await call("remember_entity", kind="customer", name="Sunitha")
    await call("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}])      # #1, 800
    await call("record_order", customer="Sunitha", lines=[{"item": "Gongura", "qty": 2}])      # #2, 700
    return call


async def test_a_wrong_amount_is_corrected_and_the_balance_follows(shop):
    await shop("record_money", direction="in", amount_inr=500, counterparty="Lakshmi")
    assert await owes(shop, "Lakshmi") == 300
    fixed = await shop("correct_money", counterparty="Lakshmi", was_inr=500, amount_inr=300)
    assert fixed["status"] == "done", fixed
    assert fixed["summary"].startswith("Correct the entry of ₹500 received from Lakshmi") and "amount ₹500 to ₹300" in fixed["summary"]
    assert await owes(shop, "Lakshmi") == 500
    listed = await money(shop, person="Lakshmi")
    assert [float(e["amount_inr"]) for e in listed["entries"]] == [300] and float(listed["received_inr"]) == 300
    detail = await shop("inspect_graph")
    assert detail["layers"]["ledger_rows"] == 2                    # the wrong entry is still there, as history


async def test_money_saved_the_wrong_way_round_is_turned(shop):
    unnamed = await shop("record_money", direction="in", amount_inr=850, category="advance")
    assert unnamed["status"] == "needs_confirmation"            # money in from nobody is asked about first
    await shop("record_money", direction="in", amount_inr=850, category="sales")                # a bill, misread
    entry = (await money(shop))["entries"][0]["id"]
    fixed = await shop("correct_money", entry=entry, direction="out", category="electricity")
    assert fixed["status"] == "done" and "money received to money paid out" in fixed["summary"]
    today = await shop("compute", kind="sales_summary")
    assert float(today["money_received_inr"]) == 300 and float(today["paid_out_by_category"]["electricity"]) == 850


async def test_a_payment_saved_against_the_wrong_person_is_moved(shop):
    await shop("record_money", direction="in", amount_inr=200, counterparty="Lakshmi")
    assert (await owes(shop, "Lakshmi"), await owes(shop, "Sunitha")) == (300, 700)
    moved = await shop("correct_money", counterparty="Lakshmi", was_inr=200, counterparty_to="Sunitha")
    assert moved["status"] == "done" and "Lakshmi to Sunitha" in moved["summary"]
    assert (await owes(shop, "Lakshmi"), await owes(shop, "Sunitha")) == (500, 500)


async def test_an_entry_that_should_not_exist_is_removed(shop):
    await shop("record_money", direction="in", amount_inr=100, counterparty="Lakshmi")
    gone = await shop("correct_money", remove=True)                 # nothing named: the last one in this conversation
    assert gone["status"] == "done" and gone["removed"] and "₹100 received from Lakshmi" in gone["summary"]
    assert await owes(shop, "Lakshmi") == 500
    again = await shop("correct_money", counterparty="Lakshmi", was_inr=100, remove=True)
    assert again["status"] == "not_found"                           # it no longer counts, so it cannot be found


async def test_what_it_refuses_and_what_it_checks_first(shop):
    assert (await shop("correct_money", counterparty="Lakshmi", was_inr=300))["status"] == "invalid"   # nothing to change
    assert (await shop("correct_money", entry="not an id", remove=True))["status"] == "invalid"
    old = f"{datetime.now() - timedelta(days=5):%Y-%m-%d}"
    await shop("record_money", direction="out", amount_inr=120, category="transport", occurred=old)
    asked = await shop("correct_money", was_inr=120, amount_inr=150)
    assert asked["status"] == "needs_confirmation" and "more than two days old" in " ".join(asked["why"])
    turn = (await shop("turn_begin", text="aa transport kharchu tappu"))["turn_id"]
    guessed = await shop("correct_money", _turn=turn, was_inr=120, amount_inr=175)
    assert "did not give me the figure ₹175" in " ".join(guessed["why"])        # the new amount must be the owner's


async def test_an_advance_is_set_against_the_next_order(shop):
    await shop("remember_entity", kind="customer", name="Radha")
    paid = await shop("record_money", direction="in", amount_inr=1000, counterparty="Radha")
    assert paid["status"] == "needs_confirmation"                       # she owes nothing, so it is an advance: asked
    assert (await shop("confirm", proposal_id=paid["proposal_id"], answer="yes"))["status"] == "done"
    first = await shop("record_order", customer="Radha", lines=[{"item": "Gongura", "qty": 2}])       # 700
    assert float(first["order"]["advance_used_inr"]) == 700 and float(first["order"]["balance_inr"]) == 0
    assert "set against this order" in first["notes"][0] and await owes(shop, "Radha") == 0
    second = await shop("record_order", customer="Radha", lines=[{"item": "Avakaya", "qty": 1}])      # 400, 300 left
    assert float(second["order"]["advance_used_inr"]) == 300 and await owes(shop, "Radha") == 100
    third = await shop("record_order", customer="Radha", lines=[{"item": "Avakaya", "qty": 1}])       # nothing left
    assert "advance_used_inr" not in third["order"] and await owes(shop, "Radha") == 500
    assert float((await money(shop, person="Radha"))["received_inr"]) == 1000      # split, never duplicated


async def test_undo_takes_back_the_last_thing_saved_and_then_the_one_before(shop):
    assert await owes(shop, "Sunitha") == 500
    await shop("record_order", customer="Sunitha", lines=[{"item": "Avakaya", "qty": 1}])              # 400
    await shop("record_money", direction="in", amount_inr=250, counterparty="Sunitha")
    assert await owes(shop, "Sunitha") == 650
    one = await shop("undo_last")
    assert one["status"] == "done" and one["summary"].startswith("Undo: Received ₹250 from Sunitha")
    assert await owes(shop, "Sunitha") == 900                           # the payment no longer counts
    two = await shop("undo_last")
    assert two["status"] == "done" and "order" in two["summary"].lower()
    assert await owes(shop, "Sunitha") == 500                           # and the order is cancelled


async def test_undoing_a_correction_brings_the_original_back(shop):
    await shop("record_money", direction="in", amount_inr=150, counterparty="Sunitha")
    await shop("correct_money", counterparty="Sunitha", was_inr=150, amount_inr=100)
    assert await owes(shop, "Sunitha") == 400
    assert (await shop("undo_last"))["status"] == "done"
    assert await owes(shop, "Sunitha") == 350                           # 150 counts again, 100 does not


async def test_undo_for_a_reminder_a_price_a_new_product_and_a_fact(shop):
    await shop("schedule_commitment", kind="call", title="Ramesh ki call cheyali", when="repu")
    assert (await shop("undo_last"))["status"] == "done"
    assert "Ramesh ki call cheyali" not in [c["title"] for c in (await shop("inspect_graph"))["commitments"]]

    await shop("set_item", name="Avakaya", price_inr=450)
    assert (await shop("undo_last"))["status"] == "done"
    await shop("set_item", name="Tomato pickle", price_inr=300, unit="kg")
    assert (await shop("undo_last"))["status"] == "done"
    priced = await shop("compute", kind="order_total", lines=[{"item": "Avakaya", "qty": 1}])
    assert float(priced["total_inr"]) == 400                            # the old price is back
    gone = await shop("record_order", customer="Lakshmi", lines=[{"item": "Tomato pickle", "qty": 1}], confidence=1.0)
    assert gone["status"] == "needs_confirmation" and "no longer sold" in " ".join(gone["why"])

    await shop("remember_fact", subject="Lakshmi", predicate="prefers", value="less spice")
    await shop("remember_fact", subject="Lakshmi", predicate="prefers", value="extra spice")
    assert (await shop("undo_last"))["status"] == "done"
    detail = await shop("inspect_node", id=next(n["id"] for n in (await shop("inspect_graph"))["nodes"] if n["name"] == "Lakshmi"))
    assert [f["object_value"] for f in detail["facts"] if f["valid_to"] is None and f["predicate"] == "prefers"] == ["less spice"]


async def test_what_undo_will_not_do_in_one_step(shop, brain, app):
    await shop("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 1}])
    await shop("update_order", customer="Sunitha", status="packed", confidence=1.0)
    stuck = await shop("undo_last")
    assert stuck["status"] == "invalid" and "not undone in one step" in stuck["problems"][0]
    from tests.conftest import Caller, make_seller, purge_seller
    fresh = await make_seller(brain)
    try:
        assert (await Caller(brain, fresh)("undo_last"))["status"] == "not_found"
    finally:
        await purge_seller(app, fresh)
