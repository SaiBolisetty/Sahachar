"""Today answers a morning's three questions: what came in, what to make, who to collect from; each card
can be spoken, the brief is listened to, and money that comes in by a tap is said aloud."""
from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio

from tests.conftest import Caller, make_seller, purge_seller

pytestmark = pytest.mark.asyncio(loop_scope="session")
STATIC = Path(__file__).resolve().parent.parent / "channels" / "web" / "static"


@pytest_asyncio.fixture(loop_scope="session")
async def shop(app, brain):
    seller = await make_seller(brain)
    call = Caller(brain, seller)
    await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
    for name in ("Ravi", "Lakshmi"):
        await call("remember_entity", kind="customer", name=name, confidence=1.0)
    await call("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 3}], confidence=1.0)
    await call("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 1}], due="today", confidence=1.0)
    yield call
    await purge_seller(app, seller)


async def test_today_says_what_came_in_and_who_owes_the_most(shop):
    await shop("record_money", direction="in", amount_inr=400, counterparty="Ravi", confidence=1.0)
    plan = await shop("compute", kind="today_plan")
    assert float(plan["came_in_inr"]) == 400 and plan["came_in_count"] == 1
    assert plan["came_in"][0]["name"] == "Ravi"
    top = plan["to_collect"][0]
    assert top["name"] == "Ravi" and float(top["pending_inr"]) == 800 and top["days"] == 0     # 1,200 ordered, 400 paid
    assert {p["name"] for p in plan["to_collect"]} == {"Ravi", "Lakshmi"}
    assert plan["stock_short"] == [] and plan["quiet_regulars"] == []          # no recipes, no history: nothing invented


async def test_the_today_screen_is_three_cards_each_spoken():
    js = (STATIC / "office.js").read_text(encoding="utf-8")
    assert "function todayCards" in js and 'card("in", "money"' in js and 'card("make", "making"' in js
    assert 'action: "remind_payment", person: top.name' in js                  # To collect: one tap to WhatsApp
    assert 'api("/api/brief"' in js and "speak(said.text, { force: true })" in js   # the brief is listened to
    assert 'say: heard(q.amount_inr, q.customer)' in js                          # Received is said aloud
    assert "if (say && !result.confirmations?.length) speak(say)" in js         # only once it is done
