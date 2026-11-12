"""The books as files: an Excel workbook and a CSV, kept for a week, downloaded through a signed
link. Every row is from the records. No model is called."""
from __future__ import annotations

import io
import zipfile

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from mcp_server.xlsx import workbook
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")


def test_the_workbook_writer_makes_a_real_xlsx():
    data = workbook([("Sales", [["Order", "Total"], ["#1", 800.0], ["#2", 350]]), ("GST by rate", [["Rate", "Tax"], ["5%", 38.1]])])
    z = zipfile.ZipFile(io.BytesIO(data))
    names = z.namelist()
    assert "[Content_Types].xml" in names and "xl/worksheets/sheet1.xml" in names and "xl/worksheets/sheet2.xml" in names
    sheet = z.read("xl/worksheets/sheet1.xml").decode()
    assert "<v>800.0</v>" in sheet and "<v>350</v>" in sheet and "<t xml:space=\"preserve\">Order</t>" in sheet
    book = z.read("xl/workbook.xml").decode()
    assert 'name="Sales"' in book and 'name="GST by rate"' in book


@pytest_asyncio.fixture(loop_scope="session")
async def http(app, brain):
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as client:
            yield client


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def shop(call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
    await call("remember_entity", kind="customer", name="Lakshmi", phone="98123 45678", confidence=1.0)
    await call("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}], confidence=1.0)
    await call("record_money", direction="in", amount_inr=300, counterparty="Lakshmi", order="1", method="upi", confidence=1.0)
    await call("record_money", direction="out", amount_inr=1200, counterparty="Ramesh", category="raw_material", confidence=1.0)
    return call


async def test_sales_and_money_come_out_as_excel_and_csv(app, http, shop):
    made = await shop("export_books", kind="sales")
    assert made["status"] == "ok" and made["export"]["rows"] == {"sales": 1}
    files = {f["kind"]: f for f in made["export"]["files"]}
    assert set(files) == {"excel", "csv"} and files["csv"]["name"].endswith(".csv") and files["excel"]["link"].startswith("/f/")
    csv = await http.get(files["csv"]["link"])
    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    assert 'attachment; filename="' in csv.headers["content-disposition"] and ".csv" in csv.headers["content-disposition"]
    text = csv.content.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("Order,Date,Customer,Phone,Items,Subtotal") and "#1" in text and "Lakshmi" in text and ",800" in text
    xlsx = await http.get(files["excel"]["link"])
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    assert xlsx.headers["content-type"].startswith("application/vnd.openxmlformats")

    money = await shop("export_books", kind="money", date_from="1 November", date_to="today")
    assert money["export"]["rows"] == {"money": 2}
    text = (await http.get(next(f["link"] for f in money["export"]["files"] if f["kind"] == "csv"))).content.decode("utf-8-sig")
    assert "In,300" in text.replace(" ", "") or "In,300.0" in text.replace(" ", "")
    assert "Out,1200" in text.replace(" ", "") or "Out,1200.0" in text.replace(" ", "")
    assert "raw material" in text and "UPI" in text


async def test_the_whole_books_are_one_workbook_and_the_gst_register_follows_invoices(app, http, shop):
    await shop("remember_fact", subject="business", predicate="gstin", value="36ABCDE1234F1Z5", confidence=1.0)
    await shop("remember_fact", subject="business", predicate="gst_rate", value="5", confidence=1.0)
    await shop("make_bill", order="1")
    everything = await shop("export_books")
    assert everything["export"]["kind"] == "all" and everything["export"]["rows"] == {"sales": 1, "money": 2, "gst": 1}
    assert [f["kind"] for f in everything["export"]["files"]] == ["excel"]
    data = (await http.get(everything["export"]["files"][0]["link"])).content
    z = zipfile.ZipFile(io.BytesIO(data))
    book = z.read("xl/workbook.xml").decode()
    assert 'name="Sales"' in book and 'name="Money"' in book and 'name="GST register"' in book and 'name="GST by rate"' in book
    register = z.read("xl/worksheets/sheet3.xml").decode()
    assert "INV/26-27/0001" in register and "<v>761.9</v>" in register and "<v>19.05</v>" in register
    by_rate = z.read("xl/worksheets/sheet4.xml").decode()
    assert "5%" in by_rate


async def test_an_empty_period_says_so_and_an_old_export_is_gone(app, http, shop):
    empty = await shop("export_books", kind="sales", date_from="2020-01-01", date_to="2020-01-31")
    assert empty["status"] == "invalid" and "nothing in the records" in empty["problems"][0]
    made = await shop("export_books", kind="sales")
    link = made["export"]["files"][0]["link"]
    async with app.db.admin_tx() as conn:
        await conn.execute("update files set expires_at = now() - interval '1 day' where kind = 'export' and seller_id = $1", shop.seller_id)
    assert (await http.get(link)).status_code == 404
    await shop("export_books", kind="sales")                              # a new export clears the old files
    async with app.db.seller_tx(shop.seller_id) as conn:
        assert await conn.fetchval("select count(*) from files where kind = 'export' and expires_at < now()") == 0
