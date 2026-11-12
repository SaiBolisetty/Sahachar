"""The customer's pages speak the customer's language: the owner's first, one tap to switch, and the
choice kept on the phone. They show what a buyer looks for (the FSSAI number, how long the shop has
been at it), and they remember the last order on the customer's own phone, so the next is one tap."""
from __future__ import annotations

import html

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from tests.conftest import Caller, make_seller, purge_seller
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def client(app, brain, **kw) -> httpx.AsyncClient:
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
    return web, httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console", **kw)


@pytest_asyncio.fixture(loop_scope="session")
async def shop(app, brain):
    seller = await make_seller(brain, business="Padma Pickles", language="te")
    call = Caller(brain, seller)
    await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
    await call("set_item", name="Magaya", price_inr=450, unit="kg", confidence=1.0)
    await call("remember_fact", subject="business", predicate="upi_id", value="padma@okaxis", confidence=1.0)
    await call("remember_fact", subject="business", predicate="fssai", value="2012 4051 0012 34", confidence=1.0)
    await call("remember_fact", subject="business", predicate="since", value="2019 nunchi", confidence=1.0)
    made = await call("share_list", kind="price_list", confidence=1.0)
    call.page = made["share"]["page"]
    call.token = call.page.split("/v/")[1]
    async with app.db.seller_tx(seller) as conn:
        call.view_id = str(await conn.fetchval("select id from shared_views where kind = 'price_list' order by created_at limit 1"))
    view = (await call("view_data", view_id=call.view_id))["view"]
    call.items = {i["name"]: i["id"] for i in view["sections"][0]["items"]}
    yield call
    await purge_seller(app, seller)


async def test_the_shop_page_speaks_the_owners_language_first(app, brain, shop):
    web, http = await client(app, brain)
    async with web.router.lifespan_context(web), http:
        page = await http.get(shop.page)
        text = html.unescape(page.text)
        assert page.status_code == 200 and '<html lang="te">' in page.text
        assert "ధరల జాబితా" in text and "ఆర్డర్ పంపు" in text and "చేర్చు" in text      # price list, place order, add
        assert 'data-one="వస్తువు"' in page.text and 'data-sending="పంపుతున్నాం…"' in page.text   # the cart's own words
        assert "Place order" not in text and "Price list" not in text
        # the switch, with each language named in its own script
        assert '?l=hi"' in page.text and "हिन्दी" in text and "English" in text


async def test_a_language_picked_once_is_kept_on_the_phone(app, brain, shop):
    web, http = await client(app, brain)
    async with web.router.lifespan_context(web), http:
        picked = await http.get(shop.page, params={"l": "hi"})
        assert '<html lang="hi">' in picked.text and "ऑर्डर भेजें" in html.unescape(picked.text)
        assert picked.cookies.get("l") == "hi"
        again = await http.get(shop.page)                                   # no ?l= this time
        assert '<html lang="hi">' in again.text


async def test_the_trust_line_shows_the_licence_and_the_year(app, brain, shop):
    web, http = await client(app, brain, cookies={"l": "en"})
    async with web.router.lifespan_context(web), http:
        text = html.unescape((await http.get(shop.page)).text)
        assert "FSSAI 20124051001234" in text and "Since 2019" in text
    assert (await shop("remember_fact", subject="business", predicate="fssai", value="12345", confidence=1.0))["status"] == "done"
    web, http = await client(app, brain, cookies={"l": "en"})
    async with web.router.lifespan_context(web), http:
        assert "FSSAI" not in html.unescape((await http.get(shop.page)).text)    # not fourteen digits: not shown
    await shop("remember_fact", subject="business", predicate="fssai", value="20124051001234", confidence=1.0)


async def test_the_last_order_is_one_tap_away(app, brain, shop):
    web, http = await client(app, brain)
    async with web.router.lifespan_context(web), http:
        sent = await http.post(f"/v/{shop.token}/order", data={
            f"q:{shop.items['Avakaya']}": "1", f"q:{shop.items['Magaya']}": "2", "name": "Lakshmi", "phone": "9848012345",
            "fulfilment": "pickup", "l": "te"})
        assert sent.status_code == 303
        order_page = sent.headers["location"]
        assert any(c.startswith("o") and len(c) == 17 for c in http.cookies.keys())   # kept on the phone, for /v/ only
        mine = await http.get(order_page)
        assert '<html lang="te">' in mine.text and "షాప్‌కు పంపారు" in html.unescape(mine.text)

        page = html.unescape((await http.get(shop.page)).text)
        assert "పోయినసారి లాగే" in page and "Avakaya 1 kg, Magaya 2 kg" in page and "₹1,300" in page
        assert 'value="Lakshmi"' in page and 'value="9848012345"' in page        # name and number filled in

        again = await http.get(shop.page, params={"again": "1"})
        assert 'data-open="1"' in again.text                                    # the checkout opens, filled
        assert f'name="q:{shop.items["Magaya"]}"' in again.text and 'value="2"' in again.text

        # once the owner confirms, the order page offers the same order again
        today = await shop("compute", kind="today_plan")
        card = next(c for c in today["waiting"] if c.get("customer") == "Lakshmi")
        assert (await shop("confirm", proposal_id=card["proposal_id"], answer="yes"))["status"] == "done"
        confirmed = html.unescape((await http.get(order_page)).text)
        assert "మళ్ళీ ఆర్డర్" in confirmed and f"/v/" in confirmed and "again=1" in confirmed
        assert "UPI లో ₹1,300 చెల్లించు" in confirmed


async def test_a_closed_day_is_worded_in_the_page_language(app, brain, shop):
    assert (await shop("set_calendar", day="today", status="closed", confidence=1.0))["status"] == "done"
    try:
        web, http = await client(app, brain)
        async with web.router.lifespan_context(web), http:
            text = html.unescape((await http.get(shop.page)).text)
            assert "కి ఆర్డర్లు తీసుకుంటున్నారు" in text and "ఈ రోజు సెలవు" in text
    finally:
        await shop("set_calendar", day="today", status="open", confidence=1.0)


async def test_a_hindi_owners_page_opens_in_hindi(app, brain):
    seller = await make_seller(brain, business="Annapurna Sweets", language="hi")
    call = Caller(brain, seller)
    try:
        await call("set_item", name="Laddu", price_inr=500, unit="kg", confidence=1.0)
        made = await call("share_list", kind="price_list", confidence=1.0)
        web, http = await client(app, brain)
        async with web.router.lifespan_context(web), http:
            page = await http.get(made["share"]["page"])
            assert '<html lang="hi">' in page.text and "रेट लिस्ट" in html.unescape(page.text)
    finally:
        await purge_seller(app, seller)


async def test_a_bill_and_a_pay_page_follow_the_language(app, brain, shop):
    await shop("remember_entity", kind="customer", name="Ravi", confidence=1.0)
    await shop("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 1}], confidence=1.0)
    bill = await shop("make_bill", customer="Ravi")
    web, http = await client(app, brain)
    async with web.router.lifespan_context(web), http:
        text = html.unescape((await http.get(bill["share"]["page"])).text)
        assert "బిల్లు" in text and "FSSAI 20124051001234" in text and "బాకీ చెల్లించండి" in text
        english = html.unescape((await http.get(bill["share"]["page"], params={"l": "en"})).text)
        assert "Pay the balance" in english


async def test_a_second_order_from_a_waiting_number_opens_the_waiting_one(app, brain, shop):
    web, http = await client(app, brain)
    async with web.router.lifespan_context(web), http:
        form = {f"q:{shop.items['Avakaya']}": "1", "name": "Sunita", "phone": "9700011122", "l": "te"}
        first = await http.post(f"/v/{shop.token}/order", data=form)
        again = await http.post(f"/v/{shop.token}/order", data=form)
        assert first.status_code == 303 and again.status_code == 303
        assert again.headers["location"] == first.headers["location"]          # the one already waiting
        today = await shop("compute", kind="today_plan")
        assert sum(1 for c in today["waiting"] if c.get("customer") == "Sunita") == 1
        card = next(c for c in today["waiting"] if c.get("customer") == "Sunita")
        await shop("confirm", proposal_id=card["proposal_id"], answer="no")


async def test_a_refusal_is_worded_in_the_page_language(app, brain, shop):
    web, http = await client(app, brain)
    async with web.router.lifespan_context(web), http:
        sent = await http.post(f"/v/{shop.token}/order", data={
            f"q:{shop.items['Avakaya']}": "1", "name": "Geeta", "phone": "9700011133", "fulfilment": "delivery", "l": "te"})
        text = html.unescape(sent.text)
        assert sent.status_code == 400 and "డెలివరీ చిరునామా ఇవ్వండి" in text and "Give the address" not in text
