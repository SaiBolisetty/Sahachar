"""Demo mode: with DEMO_MODE on, the front address opens a made-up business with no sign-in and no
keys, so the app can be started and looked at by someone who has neither. Off, nothing changes."""
from __future__ import annotations

import dataclasses

import httpx
import pytest

from channels.web import demo
from channels.web.app import create_app
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def remove_demo(app) -> None:
    async with app.db.admin_tx() as conn:
        await conn.execute("select set_config('app.allow_purge', 'on', true)")
        await conn.execute("delete from sellers where phone = $1", demo.PHONE)


async def test_the_front_address_opens_the_demo_business(app, brain, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    await remove_demo(app)
    # No keys at all, as on the machine of someone who has only downloaded the code.
    keyless = dataclasses.replace(app.settings, vertex_credentials=None, deepseek_api_key=None, sarvam_api_key=None)
    web = create_app(keyless, brain, genai_client=None, run_worker=False, mode="owner")
    try:
        async with web.router.lifespan_context(web):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://demo") as visitor:
                first = await visitor.get("/")
                assert first.status_code == 303 and first.headers["location"] == "/demo"
                opened = await visitor.get("/demo")
                assert opened.status_code == 303 and opened.headers["location"] == "/"
                page = await visitor.get("/")
                assert page.status_code == 200 and "<title>Sahachar" in page.text      # the app itself, signed in
                me = (await visitor.get("/api/me")).json()
                assert me["seller"]["business_name"] == "Padma Pickles" and me["consented"] is True
                seller = me["seller"]["id"]
                # With no model key the assistant says so, and the turn is still a proper turn.
                said = await visitor.post("/api/turn", json={"seller_id": seller, "text": "Ravi entha ivvali?"})
                assert said.status_code == 200, said.text
                assert "not set up" in said.json()["reply"]
            # A second visitor, later: the same business, not a second one.
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://demo") as again:
                assert (await again.get("/demo")).status_code == 303
                # Live voice is off in tests: asking for it lands on the main screen, and nothing else is a target.
                for to in ("live", "https://elsewhere.example", "/admin"):
                    assert (await again.get("/demo", params={"to": to})).headers["location"] == "/"
                assert (await again.get("/api/me")).json()["seller"]["id"] == seller
        async with app.db.seller_tx(seller) as conn:
            assert await conn.fetchval("select count(*) from orders") == 2
            assert float(await conn.fetchval("select coalesce(sum(amount_inr), 0) from ledger_live where direction = 'in'")) == 500
        async with app.db.admin_tx() as conn:
            assert await conn.fetchval("select count(*) from sellers where phone = $1", demo.PHONE) == 1
    finally:
        await remove_demo(app)


async def test_without_the_switch_there_is_no_demo(app, brain, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "0")
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False, mode="owner")
    assert "/demo" not in {getattr(r, "path", "") for r in web.routes}
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://owner") as visitor:
            front = await visitor.get("/")
            assert front.status_code == 200 and "/demo" not in front.headers.get("location", "")
            assert (await visitor.get("/demo")).status_code == 404      # there is no such page


@pytest.mark.asyncio(loop_scope="session")
async def test_the_switch_reads_plain_words():
    assert demo.switched_on({"DEMO_MODE": "1"}) and demo.switched_on({"DEMO_MODE": "on"})
    assert not demo.switched_on({}) and not demo.switched_on({"DEMO_MODE": "0"})
