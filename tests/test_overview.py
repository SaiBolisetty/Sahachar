"""The operator sees every business's state and figures, and the words learned for one, never an owner's words;
the owner's app has no such page."""
from __future__ import annotations

import httpx
import pytest

from channels.web.app import create_app
from tests.conftest import Caller, make_seller, purge_seller
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_the_console_lists_businesses_and_the_owner_app_does_not(app, brain):
    seller = await make_seller(brain, business="Overview Pickles (test)")
    shop = Caller(brain, seller)
    try:
        await shop("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
        await shop("remember_entity", kind="customer", name="Ravi", confidence=1.0)
        await shop("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 2}], confidence=1.0)
        console = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
        async with console.router.lifespan_context(console):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=console), base_url="http://console") as http:
                listed = (await http.get("/api/businesses")).json()["businesses"]
                mine = next(b for b in listed if b["id"] == seller)
                assert mine["orders_month"] == 1 and float(mine["value_month"]) == 800 and mine["test"] is True
                assert mine["state"] == "not invited" and "text" not in mine
                assert (await http.get("/businesses")).status_code == 200
                words = (await http.get("/api/learned-words", params={"seller_id": seller})).json()
                assert words["status"] == "ok" and isinstance(words["words"], list)
        owner = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False, mode="owner")
        async with owner.router.lifespan_context(owner):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=owner), base_url="http://owner") as http:
                assert (await http.get("/api/businesses")).status_code in (401, 403, 404)
                assert (await http.get("/businesses")).status_code in (302, 303, 307, 401, 403, 404)
    finally:
        await purge_seller(app, seller)
