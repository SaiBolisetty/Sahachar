"""The books: money out lands under a fixed head whatever word was used, a customer's payment
comes with a receipt ready to forward, "where did the money go" is summed by code, and the
calculator path on the Today screen writes the same ledger as a sentence would."""
from __future__ import annotations

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from mcp_server.tools.commerce_tools import expense_head
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest_asyncio.fixture(loop_scope="session")
async def http(app, brain):
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as client:
            yield client


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def shop(call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg")
    await call("remember_entity", kind="customer", name="Lakshmi", phone="98123 45678")
    await call("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}], due="today")
    return call


def test_any_word_for_an_expense_lands_under_one_head():
    assert expense_head("kiraya") == "rent" and expense_head("shop rent", None, "Owner Reddy") == "rent"
    assert expense_head("jeetham", "Ravi ki", None) == "salary" and expense_head(None, "cylinder", None) == "gas"
    assert expense_head("purchase", None, "Ramesh") == "raw_material" and expense_head(None, "kuragayalu", None) == "raw_material"
    assert expense_head("current bill") == "electricity" and expense_head("auto") == "transport"
    assert expense_head("something else") == "other" and expense_head(None, None, None) == "other"


async def test_money_out_is_booked_under_its_head_and_a_payment_in_brings_a_receipt(shop):
    rent = await shop("record_money", direction="out", amount_inr=8000, category="kiraya", counterparty="Owner Reddy",
                      counterparty_kind="person", confidence=1.0)
    assert rent["status"] == "done" and "(rent)" in rent["summary"] and "share" not in rent
    gas = await shop("record_money", direction="out", amount_inr=1100, note="gas cylinder", confidence=1.0)
    assert gas["status"] == "done" and "(gas)" in gas["summary"]

    paid = await shop("record_money", direction="in", amount_inr=500, counterparty="Lakshmi", method="upi", confidence=1.0)
    assert paid["status"] == "done" and float(paid["still_pending_inr"]) == 300
    receipt = paid["share"]
    assert receipt["kind"] == "receipt" and receipt["to"] == "Lakshmi" and receipt["phone"] == "919812345678"
    assert "Received ₹500 from Lakshmi by UPI" in receipt["text"] and "For order #1." in receipt["text"]
    assert "Balance pending: ₹300." in receipt["text"] and receipt["link"].startswith("https://wa.me/919812345678?text=")
    assert receipt["text"].startswith("Sai Pickles - receipt")

    rest = await shop("record_money", direction="in", amount_inr=300, counterparty="Lakshmi", method="cash", confidence=1.0)
    assert "Nothing pending. Thank you!" in rest["share"]["text"]


async def test_where_the_money_went_is_summed_by_code(shop):
    summed = await shop("compute", kind="money_summary")
    today = summed["today"]
    assert float(today["in_inr"]) == 800 and float(today["out_inr"]) == 9100 and float(today["left_inr"]) == -8300
    assert {k: float(v) for k, v in today["in_by_method"].items()} == {"upi": 500, "cash": 300}
    assert {k: float(v) for k, v in today["out_by_head"].items()} == {"rent": 8000, "gas": 1100}
    assert float(summed["this_month"]["in_inr"]) >= 800 and float(summed["customers_owe_inr"]) == 0
    assert "not yet money in" in summed["note"]


async def test_the_calculator_path_writes_the_same_ledger(http, shop):
    async def tap(**body):
        response = await http.post("/api/office/act", json={"seller_id": shop.seller_id, "action": "quick", **body})
        assert response.status_code == 200, response.text
        return response.json()

    sale = await tap(direction="in", amount_inr=450, method="cash")
    assert sale["ok"] and sale["text"] == "(Cash in ₹450 by cash)" and sale["steps"][0]["tool"] == "record_money"
    assert sale["shares"] == []                                                   # a counter sale has nobody to send a receipt to
    spent = await tap(direction="out", amount_inr=250, head="transport", person="Auto Srinu")
    assert spent["ok"] and "(Cash out ₹250 to Auto Srinu for transport)" == spent["text"]
    held = await tap(direction="in", amount_inr=200, method="upi", person="Lakshmi")
    assert not held["ok"] and "nothing pending" in " ".join(held["confirmations"][0]["why"])   # asks before saving an advance
    await shop("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 1}], due="today")
    paid = await tap(direction="in", amount_inr=200, method="upi", person="Lakshmi")
    assert paid["ok"] and paid["shares"][0]["kind"] == "receipt"                  # a known payer with an open order gets one

    summed = (await http.get("/api/office/money_summary", params={"seller_id": shop.seller_id})).json()
    assert float(summed["today"]["in_by_method"]["cash"]) == 750 and float(summed["today"]["out_by_head"]["transport"]) == 250
    book = (await http.get("/api/office/money", params={"seller_id": shop.seller_id})).json()
    assert {e["for"] for e in book["entries"]} >= {"sale", "transport", "payment", "rent", "gas"}
    no_amount = await http.post("/api/office/act", json={"seller_id": shop.seller_id, "action": "quick", "direction": "in"})
    assert no_amount.status_code == 422
