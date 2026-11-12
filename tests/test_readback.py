"""Say it back before saving: money heard by voice is read back and asked, typed money is not, and
the owner can turn the check off. The question carries the values to show big, and why it asks."""
from __future__ import annotations

import pytest
import pytest_asyncio

from tests.conftest import Caller, make_seller, purge_seller

pytestmark = pytest.mark.asyncio(loop_scope="session")
HEARD = {"model": "saaras:v4", "language": "te", "ms": 900}


@pytest_asyncio.fixture(loop_scope="session")
async def shop(app, brain):
    seller = await make_seller(brain)
    call = Caller(brain, seller)
    await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=0.95)
    for name in ("Ravi", "Lakshmi"):                      # people already known: only the hearing is in doubt
        await call("remember_entity", kind="customer", name=name, confidence=0.95)
    await call("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 6}], confidence=0.95)   # he owes ₹2,400
    yield call
    await purge_seller(app, seller)


async def turn(call, text, voice: bool) -> str:
    begin = await call("turn_begin", text=text, stt=HEARD if voice else None)
    return begin["turn_id"]


async def test_typed_money_is_saved_at_once(shop):
    t = await turn(shop, "Ravi 1200 ichadu", voice=False)
    got = await shop("record_money", _turn=t, direction="in", amount_inr=1200, counterparty="Ravi", confidence=0.95)
    assert got["status"] == "done"


async def test_money_heard_by_voice_is_read_back_first(shop):
    t = await turn(shop, "Ravi 1200 ichadu", voice=True)
    got = await shop("record_money", _turn=t, direction="in", amount_inr=1200, counterparty="Ravi", confidence=0.95)
    assert got["status"] == "needs_confirmation"
    assert "voice" in got["why_codes"]
    back = {r["k"]: r for r in got["readback"]}
    assert back["who"]["v"] == "Ravi" and back["money_in"]["v"] == "₹1,200" and back["money_in"].get("big")
    # Nothing was saved until the owner says yes.
    yes = await shop("confirm", proposal_id=got["proposal_id"], answer="yes")
    assert yes["status"] == "done"


async def test_an_order_heard_by_voice_shows_who_what_and_the_total(shop):
    t = await turn(shop, "Lakshmi ki 2 kg avakaya", voice=True)
    got = await shop("record_order", _turn=t, customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}], confidence=0.95)
    assert got["status"] == "needs_confirmation"
    back = {r["k"]: r["v"] for r in got["readback"]}
    assert back["who"] == "Lakshmi" and "Avakaya 2 kg" in back["items"] and back["total"] == "₹800"
    await shop("confirm", proposal_id=got["proposal_id"], answer="no")


async def test_an_owner_who_said_stop_checking_is_not_asked(app, brain):
    seller = await make_seller(brain)
    call = Caller(brain, seller)
    try:
        await call("remember_entity", kind="customer", name="Ravi", confidence=0.95)
        await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=0.95)
        await call("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 3}], confidence=0.95)
        await call("remember_fact", subject="business", predicate="confirmation_policy", value="auto", confidence=0.95)
        t = await turn(call, "Ravi 1200 ichadu", voice=True)
        got = await call("record_money", _turn=t, direction="in", amount_inr=1200, counterparty="Ravi", confidence=0.95)
        assert got["status"] == "done"
    finally:
        await purge_seller(app, seller)


async def test_a_new_name_says_why_in_a_code_the_app_can_word(shop):
    t = await turn(shop, "Kiran 500 ichadu", voice=False)
    got = await shop("record_money", _turn=t, direction="in", amount_inr=500, counterparty="Kiran", confidence=0.95)
    assert got["status"] == "needs_confirmation" and got["why_codes"] == ["new"]
    await shop("confirm", proposal_id=got["proposal_id"], answer="no")


async def test_low_risk_writes_heard_by_voice_are_not_slowed_down(shop):
    t = await turn(shop, "Sunita ane customer undi", voice=True)
    got = await shop("remember_entity", _turn=t, kind="customer", name="Sunita", confidence=0.95)
    assert got["status"] == "done"


async def test_a_question_waiting_on_today_carries_the_same_read_back(shop):
    t = await turn(shop, "Ravi 1200 ichadu", voice=True)
    got = await shop("record_money", _turn=t, direction="in", amount_inr=1200, counterparty="Ravi", confidence=0.95)
    plan = await shop("compute", kind="today_plan")
    card = next(c for c in plan["waiting"] if c["proposal_id"].startswith(got["proposal_id"]))   # waiting_on_today
    assert card["kind"] == "question" and {r["k"] for r in card["readback"]} >= {"who", "money_in"}
    await shop("confirm", proposal_id=got["proposal_id"], answer="no")
