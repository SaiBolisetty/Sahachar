"""What to make today, by product; Made marks it on every open order, an order is ready only when all of it is
made, and each ready customer gets a message in their language for the owner to send."""
from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio

from tests.conftest import Caller, make_seller, purge_seller

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def shop(app, brain):
    seller = await make_seller(brain, language="te")
    call = Caller(brain, seller)
    for name, price in (("Avakaya", 400), ("Magaya", 450)):
        await call("set_item", name=name, price_inr=price, unit="kg", confidence=1.0)
    await call("remember_entity", kind="customer", name="Ravi", phone="9848011111", confidence=1.0)
    await call("remember_entity", kind="customer", name="Lakshmi", phone="9848022222", confidence=1.0)
    await call("remember_entity", kind="customer", name="Sunita", confidence=1.0)
    call.ravi = (await call("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 3}, {"item": "Magaya", "qty": 1}],
                            due="today", confidence=1.0))["order"]["number"]
    call.lakshmi = (await call("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}], due="today",
                               confidence=1.0))["order"]["number"]
    await call("record_order", customer="Sunita", lines=[{"item": "Magaya", "qty": 1}], due="tomorrow", confidence=1.0)
    yield call
    await purge_seller(app, seller)


async def test_the_board_groups_todays_orders_by_product(shop):
    b = await shop("making_board")
    by = {p["name"]: p for p in b["products"]}
    assert by["Avakaya"]["qty"] == "5 kg" and len(by["Avakaya"]["orders"]) == 2 and not by["Avakaya"]["made"]
    assert by["Magaya"]["qty"] == "1 kg" and [o["customer"] for o in by["Magaya"]["orders"]] == ["Ravi"]
    assert [p["name"] for p in b["tomorrow"]] == ["Magaya"]                    # Sunita's is tomorrow's work


async def test_made_finishes_only_orders_whose_every_product_is_made(shop):
    done = await shop("mark_made", product="avakaya", confidence=1.0)
    assert done["status"] == "done" and done["ready"] == [shop.lakshmi]        # Ravi still needs Magaya
    [msg] = done["shares"]
    assert msg["to"] == "Lakshmi" and msg["phone"].endswith("9848022222")
    assert "సిద్ధం" in msg["text"] and shop.lakshmi in msg["text"]             # the owner's language: Telugu
    orders = {o["order"]: o["status"] for o in (await shop("compute", kind="orders", status="all"))["orders"]}
    assert orders[shop.lakshmi] == "packed" and orders[shop.ravi] == "in_production"

    b = await shop("making_board")
    by = {p["name"]: p for p in b["products"]}
    assert by["Avakaya"]["made"] and all(o["made"] for o in by["Avakaya"]["orders"] if o["customer"] == "Ravi")

    again = await shop("mark_made", product="Avakaya", confidence=1.0)
    assert again["status"] == "not_found"                                       # nothing left to mark

    last = await shop("mark_made", product="Magaya", confidence=1.0)
    assert last["ready"] == [shop.ravi] and last["shares"][0]["to"] == "Ravi"


async def test_the_owner_app_has_a_making_view_and_a_made_tap():
    static = Path(__file__).resolve().parent.parent / "channels" / "web" / "static"
    js = (static / "office.js").read_text(encoding="utf-8")
    assert "async function making()" in js and 'act({ action: "made", item: p.name }' in js
    assert "result.shares?.length > 1" in js                                     # several customers told at once
    assert '"making": ("making_board", {})' in (static.parent / "app.py").read_text(encoding="utf-8")
