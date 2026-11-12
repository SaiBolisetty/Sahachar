"""How was it: once an order is ready the customer's page asks; the word reaches only the owner, on Today."""
from __future__ import annotations

import html

import httpx
import pytest

from channels.web.app import create_app
from tests.conftest import Caller, make_seller, purge_seller
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_a_customer_says_how_it_was_and_only_the_owner_sees_it(app, brain):
    seller = await make_seller(brain, business="Padma Pickles", language="te")
    shop = Caller(brain, seller)
    try:
        await shop("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
        page = (await shop("share_list", kind="price_list", confidence=1.0))["share"]["page"]
        token = page.split("/v/")[1]
        web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
        async with web.router.lifespan_context(web):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as http:
                item = (await http.get(page)).text.split('name="q:')[1][:36]
                sent = await http.post(f"/v/{token}/order", data={f"q:{item}": "1", "name": "Lakshmi", "phone": "9848012345", "l": "te"})
                mine = sent.headers["location"]
                assert "ఎలా ఉంది?" not in html.unescape((await http.get(mine)).text)        # not before it is ready
                early = await http.post(f"{mine}/feedback", data={"good": "1", "l": "te"})
                assert early.status_code == 400

                card = next(c for c in (await shop("compute", kind="today_plan"))["waiting"] if c.get("customer") == "Lakshmi")
                done = await shop("confirm", proposal_id=card["proposal_id"], answer="yes")
                await shop("update_order", order=done["order"]["number"], status="packed", confidence=1.0)
                ready = html.unescape((await http.get(mine)).text)
                assert "ఎలా ఉంది?" in ready and "ఇది Padma Pickles కు మాత్రమే కనిపిస్తుంది" in ready

                said = await http.post(f"{mine}/feedback", data={"good": "0", "text": "kaaram ekkuva", "l": "te"})
                assert said.status_code == 303
                after = html.unescape((await http.get(mine)).text)
                assert "మీ మాట Padma Pickles కు చేరింది" in after and "kaaram ekkuva" not in after   # not shown back publicly

        plan = await shop("compute", kind="today_plan")
        [f] = plan["feedback"]
        assert f["customer"] == "Lakshmi" and f["good"] is False and f["text"] == "kaaram ekkuva"
    finally:
        await purge_seller(app, seller)
