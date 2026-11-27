"""Editing in the back office: a product, a customer, an order, a reminder and a money entry can each be
changed or taken back from their own screen, by id, through the same checks as a sentence. Only what
the owner changed is sent; the old name of a renamed thing stays findable."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")
IST = ZoneInfo("Asia/Kolkata")


@pytest_asyncio.fixture(loop_scope="session")
async def http(app, brain):
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as client:
            yield client


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def shop(call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg")
    await call("set_item", name="Gongura", price_inr=300, unit="kg")
    await call("remember_entity", kind="customer", name="Lakshmi", phone="98123 45678")
    await call("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}, {"item": "Gongura", "qty": 1}],
               due="tomorrow")
    await call("schedule_commitment", kind="call", title="Ramesh ki call cheyali", when="tomorrow 10am")
    await call("record_money", direction="in", amount_inr=300, counterparty="Lakshmi", method="upi")
    return call


async def screen(http, shop, name: str, **params) -> dict:
    response = await http.get(f"/api/office/{name}", params={"seller_id": shop.seller_id, **params})
    assert response.status_code == 200, response.text
    return response.json()


async def act(http, shop, **body) -> dict:
    """One tap; when the checks want the owner's yes first, the owner says yes."""
    response = await http.post("/api/office/act", json={"seller_id": shop.seller_id, **body})
    assert response.status_code == 200, response.text
    result = response.json()
    if result["confirmations"]:
        asked = result["confirmations"][0]
        answer = await http.post("/api/office/act", json={"seller_id": shop.seller_id, "action": "answer",
                                                          "proposal": asked["proposal_id"], "answer": "yes"})
        assert answer.status_code == 200, answer.text
        result = answer.json()
    return result


def product(data: dict, name: str) -> dict:
    return next(p for p in data["products"] if p["name"] == name)


async def test_a_product_is_edited_from_its_form(http, shop):
    data = await screen(http, shop, "products")
    avakaya = product(data, "Avakaya")
    before = set(data["_display"]["details"][avakaya["id"]]["also_called"])        # its names in other languages

    done = await act(http, shop, action="product_edit", ref=avakaya["id"], item="Avakaya", name="Avakaya 1kg",
                     unit="jar", aliases=["Sai special"], daily_capacity=10, lead_days=2, hsn="2001", gst_rate=12,
                     amount_inr=450)
    assert done["ok"], done
    data = await screen(http, shop, "products")
    edited = product(data, "Avakaya 1kg")
    assert edited["id"] == avakaya["id"] and edited["unit"] == "jar" and float(edited["price_inr"]) == 450
    details = data["_display"]["details"][edited["id"]]
    assert set(details["also_called"]) == before | {"Avakaya", "Sai special"}    # the old name still finds it
    assert float(details["daily_capacity"]) == 10 and details["lead_days"] == 2
    assert details["hsn"] == "2001" and float(details["gst_rate"]) == 12

    # Other names taken off, the limits taken off, and the price left alone when it is not sent.
    done = await act(http, shop, action="product_edit", ref=edited["id"], name="Avakaya 1kg",
                     forget_aliases=["Sai special"], daily_capacity=0, lead_days=0)
    assert done["ok"], done
    data = await screen(http, shop, "products")
    details = data["_display"]["details"][edited["id"]]
    assert set(details["also_called"]) == before | {"Avakaya"} and details["daily_capacity"] is None and details["lead_days"] is None
    assert product(data, "Avakaya 1kg")["unit"] == "jar" and float(product(data, "Avakaya 1kg")["price_inr"]) == 450

    assert (await act(http, shop, action="product_edit", ref=edited["id"], name="Avakaya 1kg", active=False))["ok"]
    assert product(await screen(http, shop, "products"), "Avakaya 1kg")["active"] is False
    assert (await act(http, shop, action="product_edit", ref=edited["id"], name="Avakaya 1kg", active=True))["ok"]
    assert product(await screen(http, shop, "products"), "Avakaya 1kg")["active"] is True


async def test_a_product_edit_needs_its_id_and_name(http, shop):
    response = await http.post("/api/office/act", json={"seller_id": shop.seller_id, "action": "product_edit", "name": "X"})
    assert response.status_code == 422
    unknown = await http.post("/api/office/act", json={"seller_id": shop.seller_id, "action": "product_edit",
                                                       "ref": "00000000", "name": "X"})
    assert unknown.status_code == 200 and not unknown.json()["ok"]


async def test_a_customer_is_renamed_and_their_old_name_kept(http, shop):
    lakshmi = next(p for p in (await screen(http, shop, "people"))["people"] if p["name"] == "Lakshmi")
    done = await act(http, shop, action="person_edit", ref=lakshmi["id"], person="Lakshmi", name="Lakshmi Devi",
                     phone="9988776655", aliases=["Lacchi"])
    assert done["ok"], done
    after = next(p for p in (await screen(http, shop, "people"))["people"] if p["id"] == lakshmi["id"])
    assert after["name"] == "Lakshmi Devi" and after["phone"].endswith("9988776655")
    node = (await http.get(f"/api/node/{lakshmi['id']}", params={"seller_id": shop.seller_id})).json()["node"]
    assert {"Lakshmi", "Lacchi"} <= set(node["aliases"])
    assert (await act(http, shop, action="person_edit", ref=lakshmi["id"], name="Lakshmi Devi", forget_aliases=["Lacchi"]))["ok"]
    node = (await http.get(f"/api/node/{lakshmi['id']}", params={"seller_id": shop.seller_id})).json()["node"]
    assert "Lacchi" not in node["aliases"] and "Lakshmi" in node["aliases"]


async def test_a_person_is_added_by_hand(http, shop):
    done = await act(http, shop, action="person_add", name="Ramesh Traders", role="supplier", phone="9876501234", aliases=["Ramesh"])
    assert done["ok"], done
    added = next(p for p in (await screen(http, shop, "people"))["people"] if p["name"] == "Ramesh Traders")
    assert added["phone"].endswith("9876501234") and added["role"] == "supplier"
    customer = await act(http, shop, action="person_add", name="Kavya")
    assert customer["ok"] and any(p["name"] == "Kavya" and p["role"] == "customer"
                                  for p in (await screen(http, shop, "people"))["people"])
    missing = await http.post("/api/office/act", json={"seller_id": shop.seller_id, "action": "person_add"})
    assert missing.status_code == 422


async def test_a_reminder_is_added_by_hand(http, shop):
    done = await act(http, shop, action="reminder_add", name="Collect from Sai", when="2030-01-15T09:30", person="Sai Kumar",
                     repeat="monthly")
    assert done["ok"], done
    rows = (await screen(http, shop, "reminders"))["reminders"]
    assert any(r["title"] == "Collect from Sai" for r in rows)
    missing = await http.post("/api/office/act", json={"seller_id": shop.seller_id, "action": "reminder_add", "name": "No time"})
    assert missing.status_code == 422


async def test_stock_is_recorded_by_hand(http, shop):
    bought = await act(http, shop, action="stock_move", stock="in", item="Raw mango", qty=14, unit="kg",
                       person="Ramesh Traders")
    assert bought["ok"], bought
    used = await act(http, shop, action="stock_move", stock="out", item="Raw mango", qty=6, unit="kg")
    assert used["ok"], used
    mango = next(m for m in (await screen(http, shop, "stock"))["materials"] if m["material"] == "Raw mango")
    assert str(mango["in_stock"]).startswith("8")
    counted = await act(http, shop, action="stock_move", stock="count", item="Raw mango", qty=7.5, unit="kg")
    assert counted["ok"], counted
    mango = next(m for m in (await screen(http, shop, "stock"))["materials"] if m["material"] == "Raw mango")
    assert str(mango["in_stock"]).startswith("7.5")


async def test_an_order_is_edited_and_cannot_be_emptied(http, shop):
    data = await screen(http, shop, "orders")
    order = data["orders"][0]["order"]
    edit = data["_display"]["edit"][order]
    lines = {x["name"]: x for x in edit["lines"]}
    assert set(lines) >= {"Gongura"} and all(x["item"] for x in edit["lines"])
    avakaya = next(x for x in edit["lines"] if x["name"] != "Gongura")
    due = (datetime.now(IST) + timedelta(days=3)).date().isoformat()
    done = await act(http, shop, action="order_edit", order=order, due=due, discount_inr=50, delivery_inr=40,
                     note="less spice", quantities=[{"item": avakaya["item"], "qty": 3}, {"item": lines["Gongura"]["item"], "qty": 0}])
    assert done["ok"], done
    data = await screen(http, shop, "orders")
    after = data["_display"]["edit"][order]
    assert [(x["qty"], x["name"]) for x in after["lines"]] == [("3", avakaya["name"])]
    assert after["due"] == due and float(after["discount_inr"]) == 50 and float(after["delivery_inr"]) == 40
    assert after["notes"] == "less spice"
    assert float(data["orders"][0]["total_inr"]) == 3 * 400 - 50 + 40        # the price it was taken at

    emptied = await http.post("/api/office/act", json={"seller_id": shop.seller_id, "action": "order_edit", "order": order,
                                                       "quantities": [{"item": avakaya["item"], "qty": 0}]})
    assert emptied.status_code == 200 and not emptied.json()["ok"]


async def test_a_reminder_is_moved_renamed_and_cancelled(http, shop):
    reminder = (await screen(http, shop, "reminders"))["reminders"][0]
    later = (datetime.now(IST) + timedelta(days=2)).replace(hour=17, minute=30)
    done = await act(http, shop, action="reminder_edit", ref=reminder["id"], item=reminder["title"],
                     name="Ramesh ki call", when=later.strftime("%Y-%m-%dT%H:%M"))    # as the phone's time picker sends it
    assert done["ok"], done
    after = next(r for r in (await screen(http, shop, "reminders"))["reminders"] if r["id"] == reminder["id"])
    assert after["title"] == "Ramesh ki call" and "5:30" in after["when"]
    assert (await act(http, shop, action="reminder_edit", ref=reminder["id"], status="cancelled"))["ok"]
    assert reminder["id"] not in [r["id"] for r in (await screen(http, shop, "reminders"))["reminders"]]
    wrong = await http.post("/api/office/act", json={"seller_id": shop.seller_id, "action": "reminder_edit",
                                                     "ref": reminder["id"], "status": "snoozed"})
    assert wrong.status_code == 422


async def test_a_money_entry_is_corrected_then_removed(http, shop):
    entry = next(x for x in (await screen(http, shop, "money"))["entries"] if float(x["amount_inr"]) == 300)
    done = await act(http, shop, action="money_fix", ref=entry["id"], amount_inr=350)
    assert done["ok"], done
    book = await screen(http, shop, "money")
    assert [float(x["amount_inr"]) for x in book["entries"]] == [350]
    fixed = book["entries"][0]
    assert (await act(http, shop, action="money_fix", ref=fixed["id"], remove=True, note="the 350"))["ok"]
    assert (await screen(http, shop, "money"))["entries"] == []
    missing = await http.post("/api/office/act", json={"seller_id": shop.seller_id, "action": "money_fix", "ref": fixed["id"]})
    assert missing.status_code == 422                                          # a fix needs the right amount
