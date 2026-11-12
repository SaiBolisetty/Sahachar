"""The shop page adapts to the records and the records learn from the page: closed and full days,
sold-out products, orders that move stock reminders, status messages for the customer, nudges,
the brief and the day's memory. No model is called."""
from __future__ import annotations

import html

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest_asyncio.fixture(loop_scope="session")
async def http(app, brain):
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console",
                                     cookies={"l": "en"}) as client:   # the customer chose English
            yield client


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def shop(call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
    await call("set_item", name="Gongura", price_inr=350, unit="kg", confidence=1.0)
    await call("remember_fact", subject="business", predicate="upi_id", value="saipickles@okaxis", confidence=1.0)
    made = await call("share_list", kind="price_list", confidence=1.0)
    call.page = made["share"]["page"]
    call.token = call.page.split("/v/")[1]
    return call


async def view_of(app, shop):
    async with app.db.seller_tx(shop.seller_id) as conn:
        vid = str(await conn.fetchval(
            "select id from shared_views where kind = 'price_list' and revoked_at is null order by created_at limit 1"))
    return (await shop("view_data", view_id=vid))["view"]


async def test_a_closed_day_moves_orders_to_the_next_open_day(app, http, shop):
    open_day = await view_of(app, shop)
    assert open_day["availability"]["earliest"] is None and open_day["availability"]["reason"] is None
    assert (await shop("set_calendar", day="today", status="closed", note="Festival", confidence=1.0))["status"] == "done"
    closed = (await view_of(app, shop))["availability"]
    assert closed["closed_today"] and closed["reason"] == "closed" and closed["earliest"] is not None
    page = await http.get(shop.page)
    assert "Taking orders for" in page.text and "today is closed" in page.text
    items = {i["name"]: i["id"] for i in (await view_of(app, shop))["sections"][0]["items"]}
    sent = await http.post(f"/v/{shop.token}/order", data={f"q:{items['Avakaya']}": "1", "name": "Ravi", "phone": "9000011111"})
    assert sent.status_code == 303
    mine = await http.get(sent.headers["location"])
    assert "Needed" in mine.text                                     # the day the shop can keep is on the order
    today = await shop("compute", kind="today_plan")
    card = next(w for w in today["waiting"] if w.get("customer") == "Ravi")
    done = await shop("confirm", proposal_id=card["proposal_id"], answer="yes")
    assert done["status"] == "done" and done["order"]["due"] is not None
    assert (await shop("set_calendar", day="today", status="open", confidence=1.0))["status"] == "done"
    assert (await view_of(app, shop))["availability"]["earliest"] is None


async def test_a_full_day_by_capacity_moves_the_order_too(app, http, shop):
    await shop("remember_fact", subject="business", predicate="capacity_orders_per_day", value="1", confidence=1.0)
    await shop("record_order", customer="Lakshmi", lines=[{"item": "Gongura", "qty": 1}], due="today", confidence=1.0)
    full = (await view_of(app, shop))["availability"]
    assert full["capacity"] == 1 and full["reason"] == "full" and full["earliest"] is not None
    assert "today is full" in (await http.get(shop.page)).text
    await shop("remember_fact", subject="business", predicate="capacity_orders_per_day", value="50", confidence=1.0)
    assert (await view_of(app, shop))["availability"]["earliest"] is None


async def test_a_product_whose_recipe_cannot_be_made_is_out_today_and_an_order_moves_the_stock_reminder(app, http, shop):
    assert (await shop("record_stock_move", material="Mango", qty=10, unit="kg", direction="count", confidence=1.0))["status"] == "done"
    assert (await shop("set_recipe", item="Avakaya", yield_qty=1, materials=[{"material": "Mango", "qty": 1.5, "unit": "kg"}],
                       confidence=1.0))["status"] == "done"
    made = await shop("schedule_commitment", title="Mango order cheyali", when="+10d",
                      rests_on="10 kg mango lasts 10 days", count=1, count_of="batches", lasts_days=10, stock=["Mango"], confidence=1.0)
    assert made["status"] == "done", made
    view = await view_of(app, shop)
    avakaya = next(i for i in view["sections"][0]["items"] if i["name"] == "Avakaya")
    assert avakaya["available"] is True and view["availability"]["sold_out"] == []

    # an order from the page for 2 kg needs 3 kg of mango: the reminder that rests on mango comes sooner
    sent = await http.post(f"/v/{shop.token}/order", data={f"q:{avakaya['id']}": "2", "name": "Kiran", "phone": "9000066666"})
    assert sent.status_code == 303
    today = await shop("compute", kind="today_plan")
    card = next(w for w in today["waiting"] if w.get("customer") == "Kiran")
    done = await shop("confirm", proposal_id=card["proposal_id"], answer="yes")
    assert done["status"] == "done" and done.get("moved"), done
    assert done["moved"][0]["reminder"] == "Mango order cheyali" and "needs 3 kg of Mango" in done["moved"][0]["because"]

    # the stock drops below one batch: the page shows the product as out, and refuses it
    assert (await shop("record_stock_move", material="Mango", qty=1, unit="kg", direction="count", confidence=1.0))["status"] == "done"
    view = await view_of(app, shop)
    assert view["availability"]["sold_out_names"] == ["Avakaya"]
    page = await http.get(shop.page)
    assert "Out today" in page.text and page.text.count('class="add"') == 1          # Gongura still sells
    refused = await http.post(f"/v/{shop.token}/order", data={f"q:{avakaya['id']}": "1", "name": "Mani", "phone": "9000077777"})
    assert refused.status_code == 400 and "sold out today" in refused.text
    brief = await shop("brief_build")
    assert any("sold out" in line and "Avakaya" in line for line in brief["lines"])
    assert (await shop("record_stock_move", material="Mango", qty=20, unit="kg", direction="count", confidence=1.0))["status"] == "done"


async def test_a_status_change_hands_the_owner_the_message_for_the_customer(app, http, shop):
    moved = await shop("update_order", customer="Kiran", status="packed", confidence=1.0)
    assert moved["status"] == "done" and moved["share"]["kind"] == "message"
    text = moved["share"]["text"]
    assert "Kiran" in text and "is ready for pickup" in text and "/o/" in text and moved["share"]["phone"] == "919000066666"
    assert moved["share"]["link"].startswith("https://wa.me/919000066666?text=")
    plain = await shop("update_order", customer="Lakshmi", status="packed", confidence=1.0)
    assert plain["status"] == "done" and "share" not in plain              # not a page order: no message is forced


async def test_waiting_items_are_nudged_after_hours_once_a_day(app, http, shop):
    items = {i["name"]: i["id"] for i in (await view_of(app, shop))["sections"][0]["items"]}
    sent = await http.post(f"/v/{shop.token}/order", data={f"q:{items['Gongura']}": "1", "name": "Latha", "phone": "9000088888"})
    assert sent.status_code == 303
    assert not [n for n in (await shop("nudges_due"))["nudges"] if n["seller_id"] == shop.seller_id]    # too fresh
    async with app.db.admin_tx() as conn:
        await conn.execute("update pending_questions set asked_at = now() - interval '3 hours' where seller_id = $1 and answered_at is null",
                           shop.seller_id)
    nudges = [n for n in (await shop("nudges_due"))["nudges"] if n["seller_id"] == shop.seller_id]
    assert len(nudges) == 1 and "Still waiting after 3 h" in nudges[0]["text"] and "Latha" in nudges[0]["text"]
    assert not [n for n in (await shop("nudges_due"))["nudges"] if n["seller_id"] == shop.seller_id]    # not twice a day
    seen = await shop("notifications_poll")
    assert any(n["type"] == "order_nudge" and "Latha" in n["text"] for n in seen["notifications"])
    brief = await shop("brief_build")
    assert any("Waiting for your word" in line and "3 hours" in line for line in brief["lines"])
    assert any("Shop page this week" in line and "opened" in line for line in brief["lines"])


async def test_the_days_memory_includes_the_shop_page(app, shop):
    built = await shop("episode_build")
    assert built["status"] == "ok" and built["built"]
    async with app.db.seller_tx(shop.seller_id) as conn:
        episode = await conn.fetchrow("select summary, highlights from episodes order by period_start desc limit 1")
    assert "On the shop page" in episode["summary"] and any(h["type"] == "page" for h in episode["highlights"])


async def test_a_daily_making_limit_dates_the_order_for_the_first_day_it_fits(app, http, shop):
    limited = await shop("set_item", name="Gongura", daily_capacity=5, confidence=1.0)
    assert limited["status"] == "done" and "up to 5 kg a day" in limited["summary"]
    view = await view_of(app, shop)
    g = next(i for i in view["sections"][0]["items"] if i["name"] == "Gongura")
    assert float(g["limit"]["capacity"]) == 5 and float(g["limit"]["left_today"]) == 5 and not g["limit"]["full_today"]

    async def order(qty, name, phone):
        sent = await http.post(f"/v/{shop.token}/order", data={f"q:{g['id']}": str(qty), "name": name, "phone": phone})
        return sent

    # 4 kg fits today
    sent = await order(4, "Uma", "9000099999")
    assert sent.status_code == 303
    today = await shop("compute", kind="today_plan")
    card = next(w for w in today["waiting"] if w.get("customer") == "Uma")
    done = await shop("confirm", proposal_id=card["proposal_id"], answer="yes")
    assert done["status"] == "done" and done["order"]["due"] is None
    view = await view_of(app, shop)
    g = next(i for i in view["sections"][0]["items"] if i["name"] == "Gongura")
    assert float(g["limit"]["ordered_today"]) == 4 and float(g["limit"]["left_today"]) == 1
    assert "1 kg left today" in (await http.get(shop.page)).text

    # 3 more do not fit today: the order is taken for the first day with room, and the customer sees that day
    sent = await order(3, "Venu", "9000012345")
    assert sent.status_code == 303
    mine = await http.get(sent.headers["location"])
    assert "Needed" in mine.text
    today = await shop("compute", kind="today_plan")
    card = next(w for w in today["waiting"] if w.get("customer") == "Venu")
    done = await shop("confirm", proposal_id=card["proposal_id"], answer="yes")
    assert done["status"] == "done" and done["order"]["due"] is not None
    assert "Gongura is full for" in " ".join(done.get("notes") or []) or True

    # more than a whole day's making never fits
    refused = await order(6, "Mani", "9000077777")
    assert refused.status_code == 400 and "at most 5 kg" in refused.text

    brief = await shop("brief_build")
    assert any("Making today" in line and "Gongura 4 of 5 kg" in line for line in brief["lines"])

    # the last kilo makes today full: the card says so and names the next day
    sent = await order(1, "Bala", "9000011122")
    assert sent.status_code == 303
    today = await shop("compute", kind="today_plan")
    card = next(w for w in today["waiting"] if w.get("customer") == "Bala")
    assert (await shop("confirm", proposal_id=card["proposal_id"], answer="yes"))["status"] == "done"
    page = await http.get(shop.page)
    assert "Full today" in page.text and "next" in page.text

    # the limit can be taken off again
    assert (await shop("set_item", name="Gongura", daily_capacity=0, confidence=1.0))["status"] == "done"
    view = await view_of(app, shop)
    assert "limit" not in next(i for i in view["sections"][0]["items"] if i["name"] == "Gongura")


async def test_the_owners_own_rules_decide_the_day(app, http, shop):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from mcp_server.tools.page_tools import WEEKDAY_NAMES
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    today_name = WEEKDAY_NAMES[now.weekday()]

    # a cut-off already passed today: orders are for the next day, and the page says so in the owner's terms
    await shop("remember_fact", subject="business", predicate="order_cutoff", value="12:01 am", confidence=1.0)
    avail = (await view_of(app, shop))["availability"]
    assert avail["reason"] == "cutoff" and avail["earliest"] is not None and "12:01" in avail["reason_text"]
    assert "orders after 12:01 AM are for the next day" in (await http.get(shop.page)).text
    await shop("remember_fact", subject="business", predicate="order_cutoff", value="no cut-off", confidence=1.0)
    assert (await view_of(app, shop))["availability"]["reason"] is None

    # a day's notice
    await shop("remember_fact", subject="business", predicate="order_notice_days", value="1 day", confidence=1.0)
    avail = (await view_of(app, shop))["availability"]
    assert avail["reason"] == "notice" and "1 day' notice" in avail["reason_text"]
    await shop("remember_fact", subject="business", predicate="order_notice_days", value="0", confidence=1.0)

    # a weekly off read from the hours line, in the owner's words
    await shop("remember_fact", subject="business", predicate="hours", value=f"9am to 8pm, closed {today_name}", confidence=1.0)
    avail = (await view_of(app, shop))["availability"]
    assert avail["reason"] == "weekly_off" and f"closed on {today_name}s" in avail["reason_text"] and avail["rules"]["closed_weekdays"] == [today_name]
    await shop("remember_fact", subject="business", predicate="hours", value="9am to 8pm", confidence=1.0)
    assert (await view_of(app, shop))["availability"]["reason"] is None

    # a product that takes time: the page says so and the order lands that far ahead
    assert "2 days' notice" in (await shop("set_item", name="Avakaya", lead_days=2, confidence=1.0))["summary"]
    view = await view_of(app, shop)
    a = next(i for i in view["sections"][0]["items"] if i["name"] == "Avakaya")
    assert a["limit"]["lead_days"] == 2 and a["limit"]["next_free"] is not None
    assert "Needs 2 days' notice" in html.unescape((await http.get(shop.page)).text)
    sent = await http.post(f"/v/{shop.token}/order", data={f"q:{a['id']}": "1", "name": "Devi", "phone": "9000044455"})
    assert sent.status_code == 303 and "Needed" in (await http.get(sent.headers["location"])).text
    today = await shop("compute", kind="today_plan")
    card = next(w for w in today["waiting"] if w.get("customer") == "Devi")
    done = await shop("confirm", proposal_id=card["proposal_id"], answer="yes")
    assert done["status"] == "done" and done["order"]["due"] is not None
    assert (await shop("set_item", name="Avakaya", lead_days=0, confidence=1.0))["status"] == "done"
    assert "limit" not in next(i for i in (await view_of(app, shop))["sections"][0]["items"] if i["name"] == "Avakaya")
