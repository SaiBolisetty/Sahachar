"""Invoices: numbered for everyone, a tax invoice once the business has a GSTIN, with the GST
shown inside the prices the customer pays. Every figure is from the records. No model is called."""
from __future__ import annotations

from decimal import Decimal

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from mcp_server import sharing
from mcp_server.gst import financial_year, inside, invoice_label, rate_of, valid_gstin
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")


def test_gst_arithmetic_is_inside_the_price():
    part = inside(Decimal("800"), Decimal("5"))
    assert part["taxable"] == Decimal("761.90") and part["cgst"] == part["sgst"] == Decimal("19.05") and part["tax"] == Decimal("38.10")
    inter = inside(Decimal("800"), Decimal("5"), interstate=True)
    assert inter["igst"] == Decimal("38.10") and inter["cgst"] == 0
    assert inside(Decimal("100"), Decimal("18"))["taxable"] == Decimal("84.75")
    assert rate_of("5%") == rate_of(5) == rate_of("0.05") == Decimal("5") and rate_of(7) is None and rate_of(None) is None
    assert valid_gstin("36abcde1234f1z5") == "36ABCDE1234F1Z5" and valid_gstin("ABC") is None
    from datetime import date
    assert financial_year(date(2026, 11, 9)) == "26-27" and financial_year(date(2027, 3, 31)) == "26-27" and financial_year(date(2027, 4, 1)) == "27-28"
    assert invoice_label(None, "26-27", 7) == "INV/26-27/0007" and invoice_label("SP/", "26-27", 12) == "SP/26-27/0012"


@pytest_asyncio.fixture(loop_scope="session")
async def http(app, brain):
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console",
                                     cookies={"l": "en"}) as client:   # the customer chose English
            yield client


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def shop(call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
    await call("set_item", name="Gongura", price_inr=350, unit="kg", confidence=1.0)
    await call("remember_entity", kind="customer", name="Lakshmi", phone="98123 45678", confidence=1.0)
    await call("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}], confidence=1.0)
    await call("record_money", direction="in", amount_inr=300, counterparty="Lakshmi", order="1", confidence=1.0)
    return call


async def test_without_a_gstin_the_bill_is_a_numbered_plain_invoice(app, shop):
    made = await shop("make_bill", order="1")
    assert made["status"] == "ok" and made["bill"]["invoice_no"] == "INV/26-27/0001" and made["bill"]["title"] == "Invoice"
    assert made["bill"]["tax"] is None and "Invoice INV/26-27/0001" in made["share"]["text"] and "Includes GST" not in made["share"]["text"]
    again = await shop("make_bill", order="1")
    assert again["bill"]["invoice_no"] == "INV/26-27/0001"                     # the number is given once
    await shop("record_order", customer="Lakshmi", lines=[{"item": "Gongura", "qty": 1}], confidence=1.0)
    assert (await shop("make_bill", order="2"))["bill"]["invoice_no"] == "INV/26-27/0002"


async def test_with_a_gstin_it_is_a_tax_invoice_with_the_gst_inside_the_price(app, http, shop):
    await shop("remember_fact", subject="business", predicate="gstin", value="36ABCDE1234F1Z5", confidence=1.0)
    await shop("remember_fact", subject="business", predicate="address", value="12 Main Road, Guntur", confidence=1.0)
    await shop("remember_fact", subject="business", predicate="gst_rate", value="12", confidence=1.0)
    await shop("set_item", name="Avakaya", hsn="2001", gst_rate=5, confidence=1.0)        # the product's own rate wins

    made = await shop("make_bill", order="1")
    bill = made["bill"]
    assert bill["title"] == "Tax Invoice" and bill["invoice_no"] == "INV/26-27/0001"
    totals = bill["tax"]["totals"]
    assert Decimal(str(totals["tax"])) == Decimal("38.10") and Decimal(str(totals["cgst"])) == Decimal("19.05")
    assert Decimal(str(totals["taxable"])) == Decimal("761.90") and bill["tax"]["lines"][0]["hsn"] == "2001"
    assert "GST inside the price ₹38.10" in made["says"] and "Includes GST ₹38.10" in made["share"]["text"]
    assert "GSTIN 36ABCDE1234F1Z5" in made["share"]["text"]

    page = await http.get(made["share"]["page"])
    assert page.status_code == 200 and "<script" not in page.text
    assert "Tax Invoice" in page.text and "36ABCDE1234F1Z5" in page.text and "12 Main Road" in page.text
    assert "2001" in page.text and "CGST" in page.text and "Prices include GST" in page.text and "Telangana" in page.text
    picture = await http.get(made["share"]["image"])
    assert picture.status_code == 200 and "INV/26-27/0001" in picture.text and "GSTIN" in picture.text

    # Gongura has no rate of its own: the business's usual 12% applies; the note says so when neither exists
    second = await shop("make_bill", order="2")
    assert Decimal(str(second["bill"]["tax"]["totals"]["tax"])) == Decimal("37.50")         # 350 inclusive at 12%
    inter = await shop("make_bill", order="2", interstate=True)
    assert Decimal(str(inter["bill"]["tax"]["totals"]["igst"])) == Decimal("37.50") and "IGST" in inter["share"]["text"]


async def test_a_customer_gstin_in_another_state_makes_it_igst_by_itself(app, shop):
    await shop("remember_entity", kind="customer", name="Chennai Stores", confidence=1.0)
    await shop("remember_fact", subject="Chennai Stores", predicate="gstin", value="33PQRST5678K1Z2", confidence=1.0)
    await shop("record_order", customer="Chennai Stores", lines=[{"item": "Avakaya", "qty": 10}], confidence=1.0)
    made = await shop("make_bill", customer="Chennai Stores")
    bill = made["bill"]
    assert bill["title"] == "Tax Invoice" and Decimal(str(bill["tax"]["totals"]["igst"])) > 0 and bill["tax"]["totals"]["cgst"] in (0, "0.00")
    async with app.db.seller_tx(shop.seller_id) as conn:
        snap = await conn.fetchval("select snapshot from invoices order by number desc limit 1")
    assert snap["customer_gstin"] == "33PQRST5678K1Z2" and snap["place_of_supply"] == "Tamil Nadu" and snap["interstate"] is True


async def test_bad_gst_inputs_are_refused(app, shop):
    bad = await shop("set_item", name="Gongura", gst_rate=7, confidence=1.0)
    assert bad["status"] == "invalid" and "GST rates are" in bad["problems"][0]
    bad = await shop("set_item", name="Gongura", hsn="12", confidence=1.0)
    assert bad["status"] == "invalid" and "HSN" in bad["problems"][0]
