"""One purchase bill often arrives as a payment and as its stock lines. The money goes into
the books once, whichever way round the assistant proposes them."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def paid_out(call) -> float:
    return float((await call("compute", kind="sales_summary"))["money_paid_out_inr"])


async def test_payment_first_then_its_stock_lines(call):
    turn = (await call("turn_begin", text="Traders ki 2100 kattanu: mango 10 kg 1200, oil 5 L 900"))["turn_id"]
    assert (await call("record_money", _turn=turn, direction="out", amount_inr=2100, counterparty="Sri Lakshmi Traders",
                       counterparty_kind="shop", category="purchase", confidence=1.0))["status"] == "done"
    mango = await call("record_stock_move", _turn=turn, material="Mango", qty=10, unit="kg", direction="in",
                       cost_inr=1200, supplier="Sri Lakshmi Traders", confidence=1.0)
    oil = await call("record_stock_move", _turn=turn, material="Mustard oil", qty=5, unit="l", direction="in",
                     cost_inr=900, supplier="Sri Lakshmi Traders", confidence=1.0)
    assert mango["status"] == oil["status"] == "done"
    assert "not a second expense" in mango["summary"]
    assert await paid_out(call) == 2100                       # not 4200
    assert mango["stock"]["on_hand"] == "10 kg"               # the stock itself is recorded all the same


async def test_stock_lines_first_then_the_same_total_is_refused(call):
    before = await paid_out(call)
    turn = (await call("turn_begin", text="sugar 20 kg 800 ki, salt 10 kg 200 ki konnanu, mottham 1000"))["turn_id"]
    for material, qty, cost in (("Sugar", 20, 800), ("Salt", 10, 200)):
        res = await call("record_stock_move", _turn=turn, material=material, qty=qty, unit="kg", direction="in",
                         cost_inr=cost, confidence=1.0)
        assert res["status"] == "done" and f"paid ₹{cost}" in res["summary"]
    again = await call("record_money", _turn=turn, direction="out", amount_inr=1000, category="purchase", confidence=1.0)
    assert again["status"] == "invalid" and "count the same money twice" in again["problems"][0]
    assert await paid_out(call) == before + 1000


async def test_a_larger_total_is_asked_about(call):
    turn = (await call("turn_begin", text="jars 50 ki 500, auto 100, mottham 600 ichanu"))["turn_id"]
    assert (await call("record_stock_move", _turn=turn, material="Jars", qty=50, unit="pc", direction="in",
                       cost_inr=500, confidence=1.0))["status"] == "done"
    total = await call("record_money", _turn=turn, direction="out", amount_inr=600, category="purchase", confidence=1.0)
    assert total["status"] == "needs_confirmation" and "count that part twice" in " ".join(total["why"])


async def test_separate_messages_are_separate_money(call):
    before = await paid_out(call)
    first = (await call("turn_begin", text="rent 3000 kattanu"))["turn_id"]
    assert (await call("record_money", _turn=first, direction="out", amount_inr=3000, category="rent", confidence=1.0))["status"] == "done"
    second = (await call("turn_begin", text="chilli 5 kg 750 ki konnanu"))["turn_id"]
    res = await call("record_stock_move", _turn=second, material="Chilli", qty=5, unit="kg", direction="in", cost_inr=750, confidence=1.0)
    assert res["status"] == "done" and "paid ₹750" in res["summary"]
    assert await paid_out(call) == before + 3750
