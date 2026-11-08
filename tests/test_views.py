"""Shared views and the listings the back office is built on: what a link shows, that it is
drawn from the records each time, that the owner can stop it, and that it is one business's."""
from __future__ import annotations

import pytest
import pytest_asyncio

from mcp_server import sharing
from tests.conftest import Caller, make_seller, purge_seller

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def shop(call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg")
    await call("set_item", name="Gongura", price_inr=350, unit="kg")
    await call("remember_entity", kind="customer", name="Lakshmi", phone="98123 45678")
    await call("remember_entity", kind="supplier", name="Ramesh")
    await call("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}], due="tomorrow")
    await call("record_money", direction="in", amount_inr=300, counterparty="Lakshmi", order="1")
    await call("schedule_commitment", kind="call", title="Ramesh ki call cheyali")
    return call


async def view_id(app, call) -> str:
    """The id of the newest shared view of this business, as the public page would get it from the link."""
    async with app.db.seller_tx(call.seller_id) as conn:
        return str(await conn.fetchval("select id from shared_views order by created_at desc limit 1"))


async def test_the_back_office_listings(shop):
    products = (await shop("compute", kind="products"))["products"]
    assert [(p["name"], float(p["price_inr"]), p["unit"]) for p in products] == [("Avakaya", 400, "kg"), ("Gongura", 350, "kg")]
    assert products[0]["sold_last_30_days"] == "2 kg" and products[1]["sold_last_30_days"] is None
    people = (await shop("compute", kind="people"))["people"]
    assert [(p["name"], p["role"], float(p["pending_inr"]), p["orders"]) for p in people] == [
        ("Lakshmi", "customer", 500, 1), ("Ramesh", "supplier", 0, 0)]            # whoever owes comes first
    assert people[0]["phone"] and people[0]["last_order"]
    reminders = (await shop("compute", kind="reminders"))["reminders"]
    assert [r["title"] for r in reminders] == ["Ramesh ki call cheyali"] and reminders[0]["id"]


async def test_a_price_list_is_a_link_and_stays_current(app, shop):
    made = await shop("share_list", kind="price_list", note="Free delivery in Hyderabad")
    assert made["status"] == "done", made
    share = made["share"]
    assert share["kind"] == "list" and share["title"] == "Price list" and share["count"] == 2
    assert share["preview"] == ["Avakaya · ₹400 / kg", "Gongura · ₹350 / kg"]
    assert share["page"].startswith("/v/") and share["url"].endswith(share["page"])
    assert share["text"] == f"Sai Pickles: Price list\n{share['url']}" and share["link"].startswith("https://wa.me/?text=")
    claim = sharing.unsign(share["page"][3:], app.settings.share_secret)
    assert claim["k"] == "view" and claim["s"] == shop.seller_id                  # the link is signed and names the business

    shown = (await shop("view_data", view_id=claim["v"]))["view"]
    assert shown["title"] == "Price list" and shown["business"] == "Sai Pickles" and shown["note"] == "Free delivery in Hyderabad"
    assert shown["sections"][0]["rows"] == [["Avakaya", "₹400 / kg"], ["Gongura", "₹350 / kg"]]
    assert shown["order_phone"] and shown["updated"]
    await shop("set_item", name="Avakaya", price_inr=450)                        # the price changes...
    again = (await shop("view_data", view_id=claim["v"]))["view"]
    assert again["sections"][0]["rows"][0] == ["Avakaya", "₹450 / kg"]            # ...and the same link shows it


async def test_a_statement_for_one_customer(app, shop):
    made = await shop("share_list", kind="statement", person="Lakshmi")
    share = made["share"]
    assert share["title"] == "Statement: Lakshmi" and share["to"] == "Lakshmi"
    assert share["link"].startswith("https://wa.me/919812345678?text=")           # opens her chat
    shown = (await shop("view_data", view_id=await view_id(app, shop)))["view"]
    assert [s["heading"] for s in shown["sections"]] == ["Orders", "Payments"]
    assert shown["sections"][0]["rows"][0][1:] == ["#1", "2 x Avakaya", "₹800"]
    assert shown["summary"] == [["Ordered", "₹800"], ["Paid", "₹300"], ["Balance", "₹500"]]
    assert shown["order_phone"] is None and shown["subtitle"] == "Lakshmi"
    assert (await shop("share_list", kind="statement"))["status"] == "invalid"    # whose?


async def test_the_other_kinds_and_a_list_of_the_assistants_own(app, shop):
    orders = (await shop("share_list", kind="orders"))["share"]
    assert orders["count"] == 1 and "Lakshmi" in orders["preview"][0] and orders["summary"] == [["Orders", "1"], ["To collect", "₹500"]]
    dues = (await shop("share_list", kind="dues"))["share"]
    assert dues["preview"][0].startswith("Lakshmi · ₹500")
    make = (await shop("share_list", kind="to_make", date_from="today", date_to="tomorrow"))["share"]
    assert make["preview"] == ["Avakaya · 2 kg"]
    assert (await shop("share_list", kind="stock"))["status"] == "invalid"        # nothing in stock yet: nothing to share

    turn = (await shop("turn_begin", text="repati menu oka link ga ivvu"))["turn_id"]
    custom = await shop("share_list", _turn=turn, kind="custom", title="Repati menu",
                        lines=["Dal, annam, roti", "Aloo gobi", "Special thali ₹120"], days=2)
    share = custom["share"]
    assert custom["status"] == "done" and share["count"] == 3 and share["check"] == ["₹120"]     # flagged, not hidden
    assert "suggestion" in " ".join(custom["notes"])
    shown = (await shop("view_data", view_id=await view_id(app, shop)))["view"]
    assert shown["sections"][0]["rows"] == [["Dal, annam, roti"], ["Aloo gobi"], ["Special thali ₹120"]]
    assert (await shop("share_list", kind="custom", lines=[" "]))["status"] == "invalid"


async def test_the_owner_can_see_what_is_shared_and_stop_it(app, shop):
    links = (await shop("compute", kind="shared"))["links"]
    assert links[0]["title"] == "Repati menu" and links[0]["state"] == "working" and links[0]["page"].startswith("/v/")
    assert {link["title"] for link in links} >= {"Price list", "Statement: Lakshmi", "Orders"}
    menu = await view_id(app, shop)
    stopped = await shop("stop_sharing")                                           # nothing named: the last one
    assert stopped["status"] == "done" and stopped["stopped"] == "Repati menu"
    assert (await shop("view_data", view_id=menu))["status"] == "gone"
    assert (await shop("stop_sharing", view="price"))["stopped"] == "Price list"   # by its title
    states = {link["title"]: link["state"] for link in (await shop("compute", kind="shared"))["links"]}
    assert states["Repati menu"] == states["Price list"] == "stopped" and states["Orders"] == "working"
    assert (await shop("stop_sharing", view="no such list"))["status"] == "not_found"


async def test_undo_takes_a_link_back_and_another_business_cannot_open_it(app, brain, shop):
    await shop("share_list", kind="dues")
    mine = await view_id(app, shop)
    other = await make_seller(brain)
    try:
        assert (await Caller(brain, other)("view_data", view_id=mine))["status"] == "gone"      # not theirs to read
        assert (await shop("view_data", view_id=mine))["status"] == "ok"
        assert (await shop("undo_last"))["status"] == "done"
        assert (await shop("view_data", view_id=mine))["status"] == "gone"
    finally:
        await purge_seller(app, other)
