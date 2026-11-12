"""The back office: each screen reads the records, a tap is a turn checked like any other, and
a shared list opens for whoever has the link until the owner stops it. Also that the pages and
scripts of the app agree with each other, since nothing else would notice a missing id or word."""
from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")
STATIC = Path(__file__).resolve().parent.parent / "channels" / "web" / "static"


@pytest_asyncio.fixture(loop_scope="session")
async def http(app, brain):
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as client:
            yield client


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def shop(call):
    await call("set_item", name="Avakaya", price_inr=400, unit="kg")
    await call("remember_entity", kind="customer", name="Lakshmi", phone="98123 45678")
    await call("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}], due="today")
    await call("schedule_commitment", kind="call", title="Ramesh ki call cheyali")      # no time: it is for today
    return call


async def screen(http: httpx.AsyncClient, shop, name: str, **params) -> dict:
    response = await http.get(f"/api/office/{name}", params={"seller_id": shop.seller_id, **params})
    assert response.status_code == 200, response.text
    return response.json()


async def act(http: httpx.AsyncClient, shop, **body) -> dict:
    response = await http.post("/api/office/act", json={"seller_id": shop.seller_id, **body})
    assert response.status_code == 200, response.text
    return response.json()


async def test_each_screen_reads_the_records(http, shop):
    today = await screen(http, shop, "today")
    assert [o["order"] for o in today["orders_due"]] == ["#1"] and float(today["pending_money_inr"]) == 800
    task = today["reminders_and_tasks"][0]
    assert task["title"] == "Ramesh ki call cheyali" and task["id"]            # the id is what Done and Tomorrow act on
    assert [o["customer"] for o in (await screen(http, shop, "orders"))["orders"]] == ["Lakshmi"]
    assert (await screen(http, shop, "orders", status="delivered"))["orders"] == []
    assert (await screen(http, shop, "dues"))["by_person"][0]["name"] == "Lakshmi"
    assert (await screen(http, shop, "people"))["people"][0]["name"] == "Lakshmi"
    assert (await screen(http, shop, "products"))["products"][0]["name"] == "Avakaya"
    assert (await screen(http, shop, "reminders"))["reminders"][0]["id"] == task["id"]
    assert (await screen(http, shop, "money"))["entries"] == [] and (await screen(http, shop, "stock"))["materials"] == []
    assert (await screen(http, shop, "shared"))["links"] == []
    assert (await http.get("/api/office/payroll", params={"seller_id": shop.seller_id})).status_code == 404


async def test_a_tap_is_a_turn_that_is_logged_and_checked(http, shop):
    made = await act(http, shop, action="product", item="Bobbatlu", amount_inr=30, unit="pc")
    assert made["ok"] and made["reply"].startswith("✓") and made["text"] == "(New product Bobbatlu: ₹30 per pc)"
    assert {p["name"]: float(p["price_inr"]) for p in (await screen(http, shop, "products"))["products"]} == {
        "Avakaya": 400, "Bobbatlu": 30}
    assert (await act(http, shop, action="price", item="Bobbatlu", amount_inr=35))["ok"]
    assert (await act(http, shop, action="order_status", order="#1", status="packed"))["ok"]
    paid = await act(http, shop, action="order_paid", order="#1", amount_inr=300, method="upi")
    assert paid["ok"], paid
    order = (await screen(http, shop, "orders"))["orders"][0]
    assert order["status"] == "packed" and float(order["balance_inr"]) == 500
    book = await screen(http, shop, "money")
    assert float(book["received_inr"]) == 300 and book["entries"][0]["order"] == "#1"
    turns = (await http.get("/api/turns", params={"seller_id": shop.seller_id})).json()["turns"]
    assert "(Received ₹300 for order #1)" in [t["text"] for t in turns]        # the assistant can see what was done by hand
    missing = await http.post("/api/office/act", json={"seller_id": shop.seller_id, "action": "order_paid", "order": "#1"})
    assert missing.status_code == 422                                           # no amount: nothing is guessed


async def test_things_to_forward_come_back_ready(http, shop):
    bill = (await act(http, shop, action="bill", order="#1"))["shares"][0]
    assert bill["kind"] == "bill" and bill["image"].startswith("/bill/")
    nudge = (await act(http, shop, action="remind_payment", person="Lakshmi"))["shares"][0]
    assert "Lakshmi" in nudge["text"] and "₹500" in nudge["text"] and nudge["link"].startswith("https://wa.me/919812345678")
    task =(await screen(http, shop, "reminders"))["reminders"][0]
    closed = await http.post("/api/reminder", json={"seller_id": shop.seller_id, "commitment": task["id"], "action": "done",
                                                    "label": "Done: " + task["title"]})
    assert closed.status_code == 200 and closed.json()["ok"]
    assert (await screen(http, shop, "reminders"))["reminders"] == []


async def test_a_shared_list_opens_by_link_until_the_owner_stops_it(http, shop):
    share = (await act(http, shop, action="share", kind="price_list"))["shares"][0]
    assert share["kind"] == "list" and share["page"].startswith("/v/") and share["count"] == 2
    page = await http.get(share["page"])
    assert page.status_code == 200 and page.text.count("<script") == 1           # the shop page: one fixed script, hashed
    # the owner's language first (Telugu here): "Price list" is ధరల జాబితా
    assert "ధరల జాబితా" in page.text and "Sai Pickles" in page.text and "Avakaya" in page.text and "₹400" in page.text
    assert "https://wa.me/" in page.text                                        # the WhatsApp way to order stays
    policy = page.headers["content-security-policy"]
    from channels.storefront import SCRIPT_HASH
    assert "default-src 'none'" in policy and f"script-src {SCRIPT_HASH}" in policy and page.headers["x-robots-tag"] == "noindex"
    statement = (await act(http, shop, action="share", kind="statement", person="Lakshmi"))["shares"][0]
    text = (await http.get(statement["page"])).text
    assert "Statement: Lakshmi" in text and "Balance" in text and "₹500" in text

    links = (await screen(http, shop, "shared"))["links"]
    assert [link["title"] for link in links] == ["Statement: Lakshmi", "Price list"] and links[1]["opened"] == 1
    token = share["page"][3:]
    assert (await http.get("/v/" + token[:-3] + "abc")).status_code == 410      # altered
    assert (await http.get("/v/made-up.token")).status_code == 410
    stopped = await act(http, shop, action="stop_sharing", view=links[1]["id"], item=links[1]["title"])
    assert stopped["ok"] and stopped["text"] == "(Stop sharing: Price list)"
    gone = await http.get(share["page"])
    assert gone.status_code == 410 and "no longer works" in gone.text
    assert (await http.get(statement["page"])).status_code == 200               # the other link is untouched


# ---------- the pages and scripts agree with each other ----------

def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


async def test_every_element_a_script_reaches_for_is_on_the_page():
    page = read("chat.html")
    made_by_scripts = {"empty", "typing", "live", "opening"}
    for script in ("chat.js", "office.js"):
        for wanted in set(re.findall(r'\$\("#([\w-]+)"', read(script))) - made_by_scripts:
            assert f'id="{wanted}"' in page, f"{script} looks for #{wanted}"
    for style in re.findall(r'href="(/static/[^"]+)"', page) + re.findall(r'src="(/static/[^"]+)"', page):
        assert (STATIC / style.removeprefix("/static/")).exists(), style
    assert '<html lang="en">' in page and "emoji" not in page                   # the owner's app marks this exact tag


async def test_the_first_minutes_put_the_mic_in_the_middle_and_speak_the_owners_language():
    """A new owner meets one invitation and a big mic, not a chat box; and what the mic says while
    listening ("Listening… 0:04") is a translated word, not English in a Telugu screen."""
    html, js = read("chat.html"), read("chat.js")
    assert 'id="stage"' in html and 'id="stage-mic"' in html and 'id="stage-type"' in html and 'id="stage-skip"' in html
    assert "Listening…" not in js and 't("mic.listening"' in js and 't("mic.tap_again"' in js
    for english in ("Hold on a little longer", "Microphone permission", "cannot record audio", "could not use that recording",
                    "Could not read the reply aloud"):
        assert english not in js, english
    assert "refreshGetting({ aloud: true })" in js          # the owner's own tap lets the first question be spoken


async def test_the_mic_holds_like_whatsapp_and_reads_money_back():
    """Hold and let go sends, slide up locks, a tap starts and a second tap sends; a question with
    values shows them big with a speaker, and the reason is in the owner's language."""
    js = read("chat.js")
    assert "function talkButton" in js and '"pointerdown"' in js and '"pointerup"' in js and "setPointerCapture" in js
    assert 'holdMode = "locked"' in js and 't("mic.let_go")' in js and 't("mic.slide_lock")' in js
    assert "talkButton(micButton)" in js and "talkButton(stageMic)" in js
    assert "export function readbackRows" in js and 't("why." + code)' in js
    assert "readbackRows(q)" in read("office.js")


async def test_every_word_on_a_screen_exists_in_all_three_languages():
    source = read("i18n.js")
    ends = sorted(source.index(f"  {code}: {{") for code in ("en", "te", "hi")) + [len(source)]
    keys = {}
    for code in ("en", "te", "hi"):
        start = source.index(f"  {code}: {{")
        keys[code] = set(re.findall(r'"([a-z_]+\.[a-z_]+)": "', source[start:ends[ends.index(start) + 1]]))
    assert keys["en"] == keys["te"] == keys["hi"] and len(keys["en"]) > 120
    used = set()
    for name in ("chat.js", "office.js"):
        used |= set(re.findall(r'\bt\("([a-z_]+\.[a-z_]+)"[,)]', read(name)))
    used |= set(re.findall(r'data-t(?:-placeholder)?="([a-z_.]+)"', read("chat.html")))
    assert used and used <= keys["en"], sorted(used - keys["en"])
