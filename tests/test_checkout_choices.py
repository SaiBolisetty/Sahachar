"""The checkout asks when, from the times the owner gave, and how the customer will pay: UPI when ready, cash
when they collect, or on their khata where the owner allows it. The owner sees both; the order page follows."""
from __future__ import annotations

import html

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from tests.conftest import Caller, make_seller, purge_seller
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def shop_for(app, brain, khata: bool):
    seller = await make_seller(brain, business="Padma Pickles", language="te")
    call = Caller(brain, seller)
    await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
    await call("remember_fact", subject="business", predicate="upi_id", value="padma@okaxis", confidence=1.0)
    await call("remember_fact", subject="business", predicate="slots", value="morning 8 to 10, evening 4 to 6", confidence=1.0)
    if khata:
        await call("remember_fact", subject="business", predicate="khata_on_page", value="yes, regulars can", confidence=1.0)
    made = await call("share_list", kind="price_list", confidence=1.0)
    call.page = made["share"]["page"]
    call.token = call.page.split("/v/")[1]
    async with app.db.seller_tx(seller) as conn:
        view_id = str(await conn.fetchval("select id from shared_views where kind = 'price_list' order by created_at limit 1"))
    call.item = (await call("view_data", view_id=view_id))["view"]["sections"][0]["items"][0]["id"]
    return call


@pytest_asyncio.fixture(loop_scope="session")
async def http(app, brain):
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as client:
            yield client


async def test_the_checkout_offers_the_shops_times_and_the_khata(app, brain, http):
    shop = await shop_for(app, brain, khata=True)
    try:
        text = html.unescape((await http.get(shop.page)).text)
        assert "ఎప్పుడు?" in text and 'value="morning 8 to 10"' in text and 'value="evening 4 to 6"' in text
        assert "ఎలా చెల్లిస్తారు?" in text and "నా ఖాతాలో రాయండి" in text and "సిద్ధమయ్యాక UPI" in text

        sent = await http.post(f"/v/{shop.token}/order", data={f"q:{shop.item}": "1", "name": "Lakshmi", "phone": "9848012345",
                                                              "slot": "evening 4 to 6", "pay": "khata", "l": "te"})
        assert sent.status_code == 303
        card = next(c for c in (await shop("compute", kind="today_plan"))["waiting"] if c.get("customer") == "Lakshmi")
        assert card["slot"] == "evening 4 to 6" and card["pay"] == "khata"
        assert (await shop("confirm", proposal_id=card["proposal_id"], answer="yes"))["status"] == "done"
        mine = html.unescape((await http.get(sent.headers["location"])).text)
        assert "మీ ఖాతాలో" in mine and "evening 4 to 6" in mine and "UPI లో ₹400 చెల్లించు" not in mine   # no UPI ask

        wrong = await http.post(f"/v/{shop.token}/order", data={f"q:{shop.item}": "1", "name": "Ravi", "phone": "9848099999",
                                                               "slot": "midnight", "l": "te"})
        assert wrong.status_code == 400 and "ఆ సమయం షాప్ ఇవ్వదు" in html.unescape(wrong.text)
    finally:
        await purge_seller(app, shop.seller_id)


async def test_without_the_owners_word_there_is_no_khata(app, brain, http):
    shop = await shop_for(app, brain, khata=False)
    try:
        text = html.unescape((await http.get(shop.page)).text)
        assert "నా ఖాతాలో రాయండి" not in text and "తీసుకునేటప్పుడు నగదు" in text
        sent = await http.post(f"/v/{shop.token}/order", data={f"q:{shop.item}": "1", "name": "Sunita", "phone": "9848077777",
                                                              "pay": "khata", "l": "te"})                    # made up by hand
        assert sent.status_code == 303
        card = next(c for c in (await shop("compute", kind="today_plan"))["waiting"] if c.get("customer") == "Sunita")
        assert card["pay"] == "upi"
    finally:
        await purge_seller(app, shop.seller_id)
