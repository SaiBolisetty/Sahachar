"""An amount is saved only if the owner gave it. The assistant may propose a figure the owner
never said, but then code asks the owner instead of saving it."""
from __future__ import annotations

import pytest

from mcp_server.util import spoken_numbers

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def begin(call, text: str) -> str:
    return (await call("turn_begin", text=text))["turn_id"]


def test_figures_are_read_however_they_are_written():
    assert spoken_numbers("Lakshmi 1,200 ichindi") == {"1200"}
    assert "1200" in spoken_numbers("१२०० दिए") and "450" in spoken_numbers("౪౫౦ రూపాయలు")
    assert "2500" in spoken_numbers("2.5k") and "500" in spoken_numbers("5 vandalu")
    assert "2500" in spoken_numbers("2 vela 500") and "120000" in spoken_numbers("1.2 lakh")
    assert spoken_numbers("2.5 kg avakaya") == {"2.5"}          # a weight is not 2500
    assert spoken_numbers("rate 450.00") == {"450"}


async def test_a_price_the_owner_never_said_is_asked_about_not_saved(call):
    await call("set_item", name="Gongura", price_inr=350, unit="kg")        # setup, outside any conversation
    turn = await begin(call, "Sunitha ki 2 kg tomato pickle kavali")
    res = await call("set_item", _turn=turn, name="Tomato pickle", price_inr=350, unit="kg", confidence=0.99)
    # 350 is Gongura's price. It being somewhere in the records does not make it this product's price.
    assert res["status"] == "needs_confirmation", res
    assert "did not give me the figure ₹350" in " ".join(res["why"])
    graph = await call("inspect_graph")
    assert "Tomato pickle" not in [n["name"] for n in graph["nodes"]]


async def test_a_price_the_owner_said_is_saved(call):
    turn = await begin(call, "lemon pickle kg 300 ki ammutanu")
    res = await call("set_item", _turn=turn, name="Lemon pickle", price_inr=300, unit="kg", confidence=0.95)
    assert res["status"] == "done", res


async def test_a_price_said_in_words_counts(call):
    turn = await begin(call, "garlic pickle kg ki 5 vandalu")
    res = await call("set_item", _turn=turn, name="Garlic pickle", price_inr=500, unit="kg", confidence=0.95)
    assert res["status"] == "done", res


async def test_an_order_may_repeat_the_saved_price(call):
    turn = await begin(call, "Sunitha ki 1 kg gongura")
    res = await call("record_order", _turn=turn, customer="Sunitha",
                     lines=[{"item": "Gongura", "qty": 1, "unit_price_inr": 350}], confidence=0.95)
    assert res["status"] == "done", res


async def test_a_special_price_must_come_from_the_owner(call):
    turn = await begin(call, "Sunitha ki inko 1 kg gongura")
    res = await call("record_order", _turn=turn, customer="Sunitha",
                     lines=[{"item": "Gongura", "qty": 1, "unit_price_inr": 320}], confidence=0.95)
    assert res["status"] == "needs_confirmation"
    assert "₹320" in " ".join(res["why"])


async def test_a_payment_may_repeat_a_figure_from_the_records(call):
    # Sunitha owes 350 for the order above. "She paid the balance" names no figure, but the
    # assistant was shown one, so this is not an invention.
    turn = await begin(call, "Sunitha balance ichesindi")
    res = await call("record_money", _turn=turn, direction="in", amount_inr=350, counterparty="Sunitha", confidence=0.95)
    assert res["status"] == "done", res


async def test_a_payment_out_of_thin_air_is_asked_about(call):
    turn = await begin(call, "Sunitha dabbulu ichindi")
    res = await call("record_money", _turn=turn, direction="in", amount_inr=975, counterparty="Sunitha", confidence=0.99)
    assert res["status"] == "needs_confirmation" and "₹975" in " ".join(res["why"])


async def test_a_figure_worked_out_by_a_tool_in_the_same_turn_counts(call):
    turn = await begin(call, "Sunitha ki 2 kg gongura, 10 percent discount ivvu")
    worked = await call("calculate", _turn=turn, expression="2 * 350 * 10 / 100", what="discount")
    assert worked["value"] in ("70", 70, "70.00")
    res = await call("record_order", _turn=turn, customer="Sunitha", lines=[{"item": "Gongura", "qty": 2}],
                     discount_inr=70, confidence=0.95)
    assert res["status"] == "done", res


async def test_outside_a_conversation_there_is_nothing_to_check_against(call):
    # Another assistant connected over MCP has no turn. Its own conversation is its business.
    res = await call("set_item", name="Chilli pickle", price_inr=280, unit="kg", confidence=0.95)
    assert res["status"] == "done", res
