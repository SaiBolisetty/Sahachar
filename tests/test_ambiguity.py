"""The model sees the whole context, so it can turn the owner's "Sai" into "Sai Kumar" by
itself. For anything involving money that is the model choosing for the owner. The core
compares what was actually said in the turn with who the model named."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_setup(call):
    assert (await call("set_item", name="Mango pickle 500g", price_inr=380))["status"] == "done"
    assert (await call("record_order", customer="Sai Kumar", lines=[{"item": "Mango pickle 500g", "qty": 3}]))["status"] == "done"
    assert (await call("remember_entity", kind="person", name="Sai Priya"))["status"] == "done"


async def test_only_one_owes_so_the_fact_breaks_the_tie(call):
    turn = (await call("turn_begin", text="repu sai ki dabbulu gurthu chey, sai 100 ichadu"))["turn_id"]
    # The model pre-resolved the name. One Sai owes, one does not: fine, but said aloud.
    res = await call("schedule_commitment", _turn=turn, kind="collect", title="Sai dabbulu", when="repu", about="Sai Kumar")
    assert res["status"] == "done"
    assert "only one with money pending, not Sai Priya" in " ".join(res["notes"])
    paid = await call("record_money", _turn=turn, direction="in", amount_inr=100, counterparty="Sai Kumar", confidence=0.95)
    assert paid["status"] == "done" and "not Sai Priya" in " ".join(paid["notes"])


async def test_both_owe_so_the_model_may_not_choose(call):
    assert (await call("record_order", customer="Sai Priya", lines=[{"item": "Mango pickle 500g", "qty": 1}]))["status"] == "done"
    turn = (await call("turn_begin", text="sai 500 pampinchadu"))["turn_id"]
    res = await call("record_money", _turn=turn, direction="in", amount_inr=500, counterparty="Sai Kumar", confidence=0.99)
    assert res["status"] == "needs_confirmation"
    assert "could also mean Sai Priya" in " ".join(res["why"])
    # An order is always asked about: there is no fact that could break the tie.
    order = await call("record_order", _turn=turn, customer="Sai Kumar", lines=[{"item": "Mango pickle 500g", "qty": 1}], confidence=0.99)
    assert order["status"] == "needs_confirmation" and "could also mean Sai Priya" in " ".join(order["why"])


async def test_a_full_name_from_the_owner_is_not_ambiguous(call):
    turn = (await call("turn_begin", text="Sai Kumar 500 pampinchadu"))["turn_id"]
    res = await call("record_money", _turn=turn, direction="in", amount_inr=500, counterparty="Sai Kumar", confidence=0.95)
    assert res["status"] == "done" and "notes" not in res


async def test_outside_a_turn_the_caller_is_trusted_to_have_asked(call):
    # A third-party MCP client has no utterance for the core to compare against.
    res = await call("record_money", direction="in", amount_inr=100, counterparty="Sai Kumar", confidence=0.95)
    assert res["status"] == "done"


async def test_an_alias_that_repeats_the_name_is_dropped(call):
    res = await call("remember_entity", kind="person", name="Sunitha", aliases=["Sunitha", "sunitha", "సునీత"])
    assert res["status"] == "done" and res["summary"] == "Remember new person Sunitha (also called సునీత)"
