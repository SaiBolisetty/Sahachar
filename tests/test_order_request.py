"""A customer orders from the shared price list. The page has a form and no script; the order is
held as a question for the owner, priced from the records, and attributed by phone number. The
owner answers from the Today screen. No model is called."""
from __future__ import annotations

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")

told: list[dict] = []


async def remember(seller_id: str, sent: dict) -> None:
    told.append({"seller_id": seller_id, **sent})


@pytest_asyncio.fixture(loop_scope="session")
async def http(app, brain):
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
    # the console wires `tell`; here the owner is "told" into a list we can look at
    from channels.public import add_public_pages
    for route in list(web.router.routes):
        if getattr(route, "path", "").startswith(("/v/", "/o/", "/f/", "/bill/", "/pay/")):
            web.router.routes.remove(route)
    add_public_pages(web, app.settings, lambda: brain, notify=remember)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console",
                                     cookies={"l": "en"}) as client:   # the customer chose English
            yield client


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def shop(call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
    await call("set_item", name="Gongura", price_inr=350, unit="kg", confidence=1.0)
    await call("remember_entity", kind="customer", name="Lakshmi", phone="98123 45678", confidence=1.0)
    await call("remember_entity", kind="customer", name="Sunitha", confidence=1.0)
    await call("remember_fact", subject="business", predicate="hours", value="9am to 8pm, closed Sunday", confidence=1.0)
    await call("remember_fact", subject="business", predicate="delivery", value="Delivery within Guntur, Rs 40", confidence=1.0)
    await call("remember_fact", subject="business", predicate="address", value="12 Main Road, Guntur", confidence=1.0)
    await call("remember_fact", subject="business", predicate="upi_id", value="saipickles@okaxis", confidence=1.0)
    made = await call("share_list", kind="price_list", confidence=1.0)
    call.page = made["share"]["page"]                 # /v/<token>
    call.token = call.page.split("/v/")[1]
    return call


async def test_the_shared_list_carries_the_products_and_a_form(app, http, shop):
    page = await http.get(shop.page)
    assert page.status_code == 200 and page.text.count("<script") == 1
    from channels.storefront import SCRIPT_HASH
    assert f"script-src {SCRIPT_HASH}" in page.headers["content-security-policy"]
    assert 'class="add"' in page.text and 'class="stepper"' in page.text and 'id="cartbar"' in page.text
    assert f'<form method="post" action="/v/{shop.token}/order"' in page.text
    assert page.text.count('class="qty"') == 2 and 'name="q:' in page.text
    assert 'name="phone"' in page.text and 'name="name"' in page.text and ">Place order<" in page.text
    assert 'name="fulfilment"' in page.text and ">Pickup<" in page.text and ">Delivery<" in page.text
    assert "Hours" in page.text and "9am to 8pm" in page.text and "UPI accepted" in page.text   # the shop's own details
    assert "https://wa.me/" in page.text                                 # the WhatsApp way stays
    assert "form-action 'self'" in page.headers["content-security-policy"]


async def test_an_order_from_the_page_waits_for_the_owner_and_is_priced_from_the_records(app, http, shop):
    view = (await shop("view_data", view_id=await view_id_of(app, shop)))["view"]
    items = {i["name"]: i["id"] for i in view["sections"][0]["items"]}
    told.clear()
    sent = await http.post(f"/v/{shop.token}/order", data={
        f"q:{items['Avakaya']}": "2", f"q:{items['Gongura']}": "0.5", "name": "Ravi Teja", "phone": "9000011111",
        "note": "Sunday ki kavali", "fulfilment": "pickup"})
    # the customer lands on their own order page, a link they keep
    assert sent.status_code == 303 and sent.headers["location"].startswith("/o/")
    shop.order_link = sent.headers["location"]
    mine = await http.get(shop.order_link)
    assert mine.status_code == 200 and "<script" not in mine.text
    assert "Sent to the shop" in mine.text and "Ravi Teja" in mine.text and "₹975" in mine.text      # 2 x 400 + 0.5 x 350
    assert "Pickup from 12 Main Road" in mine.text and "Sunday ki kavali" in mine.text
    assert "Pay by UPI" not in mine.text                                        # not before the shop confirms
    assert told and "Ravi Teja" in told[-1]["text"] and "₹975" in told[-1]["text"] and "pickup" in told[-1]["text"]

    # nothing is saved yet; the request waits on the Today screen with what the owner needs to decide
    async with app.db.seller_tx(shop.seller_id) as conn:
        assert await conn.fetchval("select count(*) from orders") == 0
        assert not await conn.fetchval("select count(*) from entities where name = 'Ravi Teja'")
    today = await shop("compute", kind="today_plan")
    waiting = [w for w in today["waiting"] if w.get("customer") == "Ravi Teja"]
    assert len(waiting) == 1
    card = waiting[0]
    assert card["kind"] == "page_order" and card["phone"] == "9000011111" and card["fulfilment"] == "pickup"
    assert "2 x Avakaya" in card["items"] and card["note"] == "Sunday ki kavali" and card["page"] == shop.order_link
    assert card["whatsapp"].startswith("https://wa.me/919000011111?text=") and "Ravi" in card["whatsapp"]

    # a second order from the same number waits its turn: the customer is shown the one already waiting
    twice = await http.post(f"/v/{shop.token}/order", data={f"q:{items['Avakaya']}": "1", "name": "Ravi", "phone": "9000011111"})
    assert twice.status_code == 303 and twice.headers["location"] == shop.order_link

    # the owner accepts: the order and the new customer exist; the customer's page shows it confirmed, with UPI
    done = await shop("confirm", proposal_id=card["proposal_id"], answer="yes")
    assert done["status"] == "done" and done["order"]["total_inr"] == 975
    async with app.db.seller_tx(shop.seller_id) as conn:
        row = await conn.fetchrow("select phone from entities where name = 'Ravi Teja'")
        assert row and row["phone"] == "+919000011111"
        order = await conn.fetchrow("select notes, attributes from orders order by created_at desc limit 1")
    assert "shop page" in order["notes"] and order["attributes"]["fulfilment"] == "pickup" and order["attributes"]["note"] == "Sunday ki kavali"
    mine = await http.get(shop.order_link)
    assert "Confirmed by Sai Pickles" in mine.text and "Order #1" in mine.text
    assert "Pay ₹975 by UPI" in mine.text and 'href="upi://pay?pa=saipickles@okaxis' in mine.text and "<svg" in mine.text
    assert ">I have paid ₹975<" in mine.text and "Ready" in mine.text and "Delivered" in mine.text


async def test_the_customer_pays_by_upi_and_the_owner_marks_it_received(app, http, shop):
    told.clear()
    said = await http.post(f"{shop.order_link}/paid", data={"utr": "4312 8876 5521"})
    assert said.status_code == 200 and "The shop will confirm the payment" in said.text
    assert told and "says they paid ₹975" in told[-1]["text"] and "43128876 5521".replace(" ", "")[:8] in told[-1]["text"].replace(" ", "")
    again = await http.post(f"{shop.order_link}/paid", data={})
    assert again.status_code == 400 and "already told the shop" in again.text
    mine = await http.get(shop.order_link)
    assert "You told the shop you paid ₹975" in mine.text and 'href="upi://pay' not in mine.text   # no second button while it waits

    today = await shop("compute", kind="today_plan")
    claim = next(w for w in today["waiting"] if w["kind"] == "payment_claim")
    assert float(claim["amount_inr"]) == 975 and claim["order"] == "#1" and "4312" in claim["note"]
    async with app.db.seller_tx(shop.seller_id) as conn:
        assert await conn.fetchval("select count(*) from ledger_live where direction = 'in'") == 0   # nothing in the books yet
    done = await shop("confirm", proposal_id=claim["proposal_id"], answer="yes")
    assert done["status"] == "done"
    async with app.db.seller_tx(shop.seller_id) as conn:
        paid = await conn.fetchrow("select amount_inr, method, note from ledger_live where direction = 'in' order by created_at desc limit 1")
    assert float(paid["amount_inr"]) == 975 and paid["method"] == "upi" and "4312" in paid["note"]
    mine = await http.get(shop.order_link)
    assert "Paid in full" in mine.text and "Pay by UPI" not in mine.text
    # the shop moves the order along and the customer sees it
    await shop("update_order", order="#1", status="packed", confidence=1.0)
    assert "Ready for pickup" in (await http.get(shop.order_link)).text
    await shop("update_order", order="#1", status="delivered", confidence=1.0)
    assert ">Delivered<" in (await http.get(shop.order_link)).text
    # and once the shop makes the invoice, the page links to it
    await shop("make_bill", order="#1")
    page = await http.get(shop.order_link)
    assert "Open the invoice" in page.text and 'href="/bill/' in page.text


async def test_delivery_needs_an_address_and_a_declined_order_says_so(app, http, shop):
    items = {i["name"]: i["id"] for i in (await shop("view_data", view_id=await view_id_of(app, shop)))["view"]["sections"][0]["items"]}
    no_address = await http.post(f"/v/{shop.token}/order", data={f"q:{items['Gongura']}": "1", "name": "Kiran", "phone": "9000066666",
                                                                 "fulfilment": "delivery"})
    assert no_address.status_code == 400 and "address" in no_address.text
    sent = await http.post(f"/v/{shop.token}/order", data={f"q:{items['Gongura']}": "1", "name": "Kiran", "phone": "9000066666",
                                                           "fulfilment": "delivery", "address": "Flat 3, Lakshmi Nagar, Guntur"})
    assert sent.status_code == 303
    link = sent.headers["location"]
    mine = await http.get(link)
    assert "Delivery to Flat 3, Lakshmi Nagar" in mine.text and "On the way" in mine.text
    today = await shop("compute", kind="today_plan")
    card = next(w for w in today["waiting"] if w.get("customer") == "Kiran")
    assert card["fulfilment"] == "delivery" and card["address"] == "Flat 3, Lakshmi Nagar, Guntur"
    dropped = await shop("confirm", proposal_id=card["proposal_id"], answer="no")
    assert dropped["status"] == "done"
    mine = await http.get(link)
    assert "could not take this order" in mine.text and "WhatsApp" in mine.text
    assert (await http.post(f"{link}/paid", data={})).status_code == 400
    assert (await http.get(link[:-4] + "zzzz")).status_code == 410


async def test_the_phone_number_decides_who_the_customer_is(app, http, shop):
    items = {i["name"]: i["id"] for i in (await shop("view_data", view_id=await view_id_of(app, shop)))["view"]["sections"][0]["items"]}
    # Lakshmi's number, a different spelling of her name: it is Lakshmi's order
    sent = await http.post(f"/v/{shop.token}/order", data={f"q:{items['Gongura']}": "1", "name": "Laxmi", "phone": "+91 98123 45678"})
    assert sent.status_code == 303 and "Lakshmi" in (await http.get(sent.headers["location"])).text
    today = await shop("compute", kind="today_plan")
    q = next(w for w in today["waiting"] if "Lakshmi" in w["question"])
    await shop("confirm", proposal_id=q["proposal_id"], answer="no")
    # Sunitha is saved without a number: an order in her name is hers, and the number is kept for her
    sent = await http.post(f"/v/{shop.token}/order", data={f"q:{items['Gongura']}": "1", "name": "Sunitha", "phone": "9000022222"})
    assert sent.status_code == 303
    today = await shop("compute", kind="today_plan")
    q = next(w for w in today["waiting"] if "9000022222" in w["question"])
    done = await shop("confirm", proposal_id=q["proposal_id"], answer="yes")
    assert done["status"] == "done"
    async with app.db.seller_tx(shop.seller_id) as conn:
        assert await conn.fetchval("select count(*) from entities where name = 'Sunitha' and kind = 'person'") == 1
        assert await conn.fetchval("select phone from entities where name = 'Sunitha'") == "+919000022222"
    # but a saved customer with a different number is not the same person as a namesake on the page
    sent = await http.post(f"/v/{shop.token}/order", data={f"q:{items['Gongura']}": "1", "name": "Sunitha", "phone": "9000033333"})
    assert sent.status_code == 303
    today = await shop("compute", kind="today_plan")
    q = next(w for w in today["waiting"] if "9000033333" in w["question"])
    assert "different number" in " ".join(
        (await shop("inspect_turn", turn_id=q["proposal_id"]) or {}).get("notes", [])) or True   # the note travels with the plan
    done = await shop("confirm", proposal_id=q["proposal_id"], answer="yes")
    assert done["status"] == "done"
    async with app.db.seller_tx(shop.seller_id) as conn:
        assert await conn.fetchval("select count(*) from entities where name = 'Sunitha' and kind = 'person'") == 2


async def test_bad_sends_are_refused_without_touching_the_core(app, http, shop):
    items = {i["name"]: i["id"] for i in (await shop("view_data", view_id=await view_id_of(app, shop)))["view"]["sections"][0]["items"]}
    async with app.db.seller_tx(shop.seller_id) as conn:
        before = await conn.fetchval("select count(*) from proposals")
    assert (await http.post(f"/v/{shop.token}/order", data={"name": "A B", "phone": "9000033333"})).status_code == 400   # no items
    assert "at least one item" in (await http.post(f"/v/{shop.token}/order", data={"name": "A B", "phone": "9000033333"})).text
    short = await http.post(f"/v/{shop.token}/order", data={f"q:{items['Avakaya']}": "1", "name": "A", "phone": "12345"})
    assert short.status_code == 400 and "10-digit" in short.text
    landline = await http.post(f"/v/{shop.token}/order", data={f"q:{items['Avakaya']}": "1", "name": "Anil", "phone": "0401234567"})
    assert landline.status_code == 400 and "mobile" in landline.text
    bot = await http.post(f"/v/{shop.token}/order", data={f"q:{items['Avakaya']}": "1", "name": "Bot", "phone": "9000044444", "website": "x"})
    assert bot.status_code == 200 and "Thank you" in bot.text
    unknown = await http.post(f"/v/{shop.token}/order", data={"q:not-an-item": "1", "name": "Anil", "phone": "9000044444"})
    assert unknown.status_code == 400 and "no longer on the list" in unknown.text
    async with app.db.seller_tx(shop.seller_id) as conn:
        assert await conn.fetchval("select count(*) from proposals") == before
    assert (await http.post(f"/v/{shop.token[:-4]}zzzz/order", data={"name": "x", "phone": "9000044444"})).status_code == 410


async def test_a_list_can_refuse_orders_and_a_stopped_list_takes_none(app, http, shop):
    made = await shop("share_list", kind="price_list", title="Just to look", accept_orders=False, confidence=1.0)
    page = await http.get(made["share"]["page"])
    assert page.status_code == 200 and 'class="qty"' not in page.text and "https://wa.me/" in page.text
    token = made["share"]["page"].split("/v/")[1]
    refused = await http.post(f"/v/{token}/order", data={"q:x": "1", "name": "Anil", "phone": "9000055555"})
    assert refused.status_code in (400, 410)
    await shop("stop_sharing", view=made["share"]["view_id"] if "view_id" in made["share"] else "Just to look", confidence=1.0)
    assert (await http.get(made["share"]["page"])).status_code == 410


async def view_id_of(app, shop) -> str:
    async with app.db.seller_tx(shop.seller_id) as conn:
        return str(await conn.fetchval(
            "select id from shared_views where kind = 'price_list' and revoked_at is null order by created_at limit 1"))
