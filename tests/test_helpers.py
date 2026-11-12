"""Family and helpers: their own PIN on their own phone, reading open, changes only within the powers the owner
chose, everything under their name, and removal ends their session at once. Test PINs for throwaway businesses."""
from __future__ import annotations

import httpx
import pytest

from channels.web.app import create_app
from tests.conftest import purge_seller
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")
OWNER_PIN, HELPER_PIN = "482915", "731406"


async def test_a_helper_does_what_the_owner_allowed_and_nothing_else(app, brain):
    made = await brain.call("seller_create", {"phone": "+919000077701", "display_name": "Padma", "business_name": "Helper Test Pickles",
                                              "language": "te"})
    seller = made["seller_id"]
    call = lambda tool, **a: brain.call(tool, a, seller_id=seller)   # noqa: E731
    try:
        await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
        await call("remember_entity", kind="customer", name="Ravi", confidence=1.0)
        order = (await call("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 1}], confidence=1.0))["order"]["number"]
        web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False, mode="owner")
        async with web.router.lifespan_context(web):
            t = httpx.ASGITransport(app=web)
            async with httpx.AsyncClient(transport=t, base_url="http://owner") as owner, \
                    httpx.AsyncClient(transport=t, base_url="http://owner") as kumar:
                invite = (await brain.call("owner_invite", {"seller_id": seller}))["invite"]
                assert (await owner.post("/api/join", json={"invite": invite, "pin": OWNER_PIN})).status_code == 200
                assert (await owner.post("/api/consent", json={"language": "te"})).status_code == 200

                sent = await owner.post("/api/helpers", json={"name": "Kumar", "phone": "98480 55511", "powers": ["orders"]})
                assert sent.status_code == 200 and "/join/" in sent.json()["link"]
                token = sent.json()["link"].split("/join/")[1]
                assert (await kumar.post("/api/join", json={"invite": token, "pin": HELPER_PIN})).status_code == 200
                me = (await kumar.get("/api/me")).json()
                assert me["helper"]["name"] == "Kumar" and me["helper"]["powers"] == ["orders"]
                assert (await owner.get("/api/me")).json()["helper"] is None          # the owner is still the owner

                # Orders: allowed, and recorded under his name.
                moved = (await kumar.post("/api/office/act", json={"action": "order_status", "order": order, "status": "packed"})).json()
                assert moved["ok"] and moved["text"].startswith("(") is True
                async with app.db.seller_tx(seller) as conn:
                    said = await conn.fetchval("select payload->>'text' from events where kind = 'message_in'"
                                               " order by occurred_at desc limit 1")
                assert said.startswith("[Kumar, helper]")
                # Money and prices: not his to change.
                money = (await kumar.post("/api/office/act", json={"action": "payment", "person": "Ravi", "amount_inr": 400})).json()
                assert not money["ok"] and "Kumar cannot" in money["reply"]
                price = (await kumar.post("/api/office/act", json={"action": "price", "item": "Avakaya", "amount_inr": 450})).json()
                assert not price["ok"]
                # The helpers screen is the owner's.
                assert (await kumar.post("/api/helpers", json={"name": "X", "phone": "9848000000"})).status_code == 403

                # His own number and PIN sign him in on another phone.
                async with httpx.AsyncClient(transport=t, base_url="http://owner") as again:
                    assert (await again.post("/api/login", json={"phone": "9848055511", "pin": HELPER_PIN})).status_code == 200
                    assert (await again.get("/api/me")).json()["helper"]["name"] == "Kumar"

                # Removed: signed out at once, everywhere.
                helper_id = (await owner.get("/api/helpers")).json()["helpers"][0]["id"]
                assert (await owner.post("/api/helpers", json={"helper": helper_id, "remove": True})).status_code == 200
                assert (await kumar.get("/api/me")).status_code == 401
    finally:
        await purge_seller(app, seller)
