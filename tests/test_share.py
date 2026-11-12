"""Things to forward: a message with the customer's chat one tap away, a payment reminder
whose figures are the records' own, a bill, and the pages a customer opens from a link."""
from __future__ import annotations

from urllib.parse import unquote

import httpx
import pytest
import pytest_asyncio

from channels.agent import Agent
from channels.web.app import create_app
from mcp_server import sharing
from tests.fakes import FakeGenai, say, use

pytestmark = pytest.mark.asyncio(loop_scope="session")


def test_links_are_signed_and_cannot_be_altered_or_outlive_their_time():
    token = sharing.sign({"k": "pay", "am": "500"}, "secret")
    assert sharing.unsign(token, "secret")["am"] == "500"
    assert sharing.unsign(token, "another-secret") is None
    body, mark = token.split(".")
    assert sharing.unsign(body[:-2] + "AA." + mark, "secret") is None            # altered
    assert sharing.unsign(sharing.sign({"k": "pay"}, "secret", life=-1), "secret") is None   # expired
    assert sharing.unsign("", "secret") is None and sharing.unsign("garbage", "secret") is None


def test_the_links_themselves():
    link = sharing.whatsapp_link("919812345678", "Namaste, balance ₹500")
    assert link.startswith("https://wa.me/919812345678?text=") and unquote(link).endswith("Namaste, balance ₹500")
    assert sharing.whatsapp_link(None, "hi") == "https://wa.me/?text=hi"
    assert sharing.upi_link("sai@okaxis", "Sai Pickles", 500) == "upi://pay?pa=sai@okaxis&pn=Sai%20Pickles&am=500&cu=INR"
    assert sharing.rupee_amounts("Balance ₹1,050, 200 rupees advance, Rs. 50 off, 3 kg") == {"1050", "200", "50"}


def test_a_bill_escapes_whatever_names_it_is_given():
    bill = {"business": "Sai <b>Pickles</b> & Co", "order_no": 2, "date": "05 Nov 2026", "customer": '"><script>x</script>',
            "lines": [{"qty": "3 kg", "name": "Gongura", "unit_price": 350, "total": 1050}],
            "discount": 0, "delivery": 0, "total": 1050, "paid": 300, "balance": 750, "upi_id": "sai@okaxis"}
    svg = sharing.bill_svg(bill)
    assert "<script" not in svg and "&lt;b&gt;Pickles" in svg
    text = sharing.bill_text(bill)
    assert "3 kg Gongura × ₹350 = ₹1,050" in text and "Balance ₹750" in text and "UPI: sai@okaxis" in text


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def shop(call):
    """Lakshmi (with a phone number) owes 500 on order #1. Sunitha has no number and owes nothing."""
    await call("set_item", name="Avakaya", price_inr=400, unit="kg")
    await call("remember_entity", kind="customer", name="Lakshmi", phone="98123 45678")
    await call("remember_entity", kind="customer", name="Sunitha")
    await call("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}])
    await call("record_money", direction="in", amount_inr=300, counterparty="Lakshmi", order="1")
    return call


async def test_a_message_opens_the_right_chat(shop):
    res = await shop("share_message", to="Lakshmi", text="Lakshmi garu, mee order ready ga undi.")
    share = res["share"]
    assert res["status"] == "ok" and share["to"] == "Lakshmi" and share["phone"] == "919812345678"
    assert share["link"].startswith("https://wa.me/919812345678?text=Lakshmi%20garu")
    no_number = await shop("share_message", to="Sunitha", text="Sunitha garu, namaste.")
    assert no_number["share"]["link"].startswith("https://wa.me/?text=") and "No phone number" in " ".join(no_number["notes"])
    to_many = await shop("share_message", text="Sankranti ki fresh Avakaya ready!")
    assert to_many["share"]["to"] is None and to_many["share"]["link"].startswith("https://wa.me/?text=")


async def test_a_payment_reminder_takes_its_figures_from_the_records(shop):
    res = await shop("share_message", to="Lakshmi", text="Lakshmi garu, mee payment pending undi.", ask_payment=True)
    assert "Balance: ₹500" in res["share"]["text"] and float(res["share"]["payment"]["amount_inr"]) == 500
    assert "No UPI id is saved" in " ".join(res["notes"]) and "UPI:" not in res["share"]["text"]
    await shop("remember_fact", subject="business", predicate="upi_id", value="sai@okaxis")
    res = await shop("share_message", to="Lakshmi", text="Lakshmi garu, mee payment pending undi.", ask_payment=True)
    text = res["share"]["text"]
    assert text.endswith("upi://pay?pa=sai@okaxis&pn=Sai%20Pickles&am=500&cu=INR") and "UPI: sai@okaxis" in text
    assert res["share"]["payment"]["page"].startswith("/pay/")
    nothing = await shop("share_message", to="Sunitha", text="Payment pampandi.", ask_payment=True)
    assert nothing["status"] == "invalid" and "owes nothing" in nothing["problems"][0]
    nobody = await shop("share_message", text="Payment pampandi.", ask_payment=True)
    assert nobody["status"] == "invalid"


async def test_a_message_to_one_customer_may_not_state_an_invented_amount(shop):
    turn = (await shop("turn_begin", text="Lakshmi ki payment reminder rayi"))["turn_id"]
    bad = await shop("share_message", _turn=turn, to="Lakshmi", text="Lakshmi garu, mee balance ₹950 pampandi.")
    assert bad["status"] == "invalid" and "₹950" in bad["problems"][0] and "ask_payment" in bad["problems"][0]
    good = await shop("share_message", _turn=turn, to="Lakshmi", text="Lakshmi garu, mee balance ₹500 pampandi.")
    assert good["status"] == "ok"                                  # 500 is what the records say she owes
    turn = (await shop("turn_begin", text="sankranti offer message rayi"))["turn_id"]
    offer = await shop("share_message", _turn=turn, text="Sankranti offer: 1 kg Avakaya meeda ₹50 off!")
    assert offer["status"] == "ok" and offer["share"]["check"] == ["₹50"]      # allowed, and flagged to the owner
    assert "suggestion" in " ".join(offer["notes"])


async def test_a_bill_is_drawn_from_the_saved_order(shop):
    by_number = await shop("make_bill", order="#1")
    by_customer = await shop("make_bill", customer="Lakshmi")
    assert by_number["status"] == by_customer["status"] == "ok"
    share = by_number["share"]
    assert share["kind"] == "bill" and share["order"] == "#1" and share["phone"] == "919812345678"
    assert "2 kg Avakaya × ₹400 = ₹800" in share["text"]
    assert "Total ₹800" in share["text"] and "Paid ₹300" in share["text"] and "Balance ₹500" in share["text"]
    assert share["image"].startswith("/bill/") and share["image"].endswith(".svg")
    assert by_number["says"] == "Invoice INV/26-27/0001 for order #1 (Lakshmi): total ₹800, paid ₹300, balance ₹500."
    assert (await shop("make_bill", order="99"))["status"] == "not_found"
    assert (await shop("make_bill"))["status"] == "invalid"


@pytest_asyncio.fixture(loop_scope="session")
async def console(app, brain):
    fake = FakeGenai([])
    web = create_app(app.settings, brain, genai_client=fake, run_worker=False)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://console") as http:
            yield http, fake


async def test_a_customer_opens_the_bill_and_the_payment_page_by_link_only(shop, console):
    http, _ = console
    picture = (await shop("make_bill", order="1"))["share"]["image"]
    svg = await http.get(picture)
    assert svg.status_code == 200 and svg.headers["content-type"].startswith("image/svg+xml")
    assert "Sai Pickles" in svg.text and "₹500" in svg.text
    assert "default-src 'none'" in svg.headers["content-security-policy"]
    html = await http.get(picture.removesuffix(".svg"))
    assert html.status_code == 200 and "Invoice" in html.text and "<script" not in html.text     # the page is the invoice itself

    reminder = await shop("share_message", to="Lakshmi", text="Payment pending undi.", ask_payment=True)
    pay = await http.get(reminder["share"]["payment"]["page"])
    assert pay.status_code == 200 and "₹500" in pay.text and "sai@okaxis" in pay.text
    assert 'href="upi://pay?pa=sai@okaxis&amp;pn=Sai%20Pickles&amp;am=500&amp;cu=INR"' in pay.text

    token = picture.removeprefix("/bill/").removesuffix(".svg")
    assert (await http.get(f"/pay/{token}")).status_code == 404          # a bill link is not a payment link
    assert (await http.get(f"/bill/{token[:-3]}abc.svg")).status_code == 404
    assert (await http.get("/bill/made-up.token")).status_code == 404
    forged = sharing.sign({"k": "pay", "pa": "thief@upi", "pn": "Sai Pickles", "am": "500"}, "not-the-server-secret")
    assert (await http.get(f"/pay/{forged}")).status_code == 404


async def test_the_assistant_hands_over_a_card_and_says_it_is_ready(app, brain, shop):
    agent = Agent(app.settings, brain, FakeGenai([
        use("share_message", to="Lakshmi", text="Lakshmi garu, mee Avakaya order ready ga undi."),
        say("Lakshmi gariki message ready, okasari chusi pampandi.")]))
    result = await agent.run_turn(shop.seller_id, "Lakshmi ki order ready ani message rayi", channel="test")
    [share] = result["shares"]
    assert share["text"] == "Lakshmi garu, mee Avakaya order ready ga undi." and share["link"].startswith("https://wa.me/919812345678")
    assert result["steps"][0]["summary"] == "A message for Lakshmi is ready to send."


async def test_the_console_streams_the_card_with_the_result(shop, console):
    http, fake = console
    fake.models.script += [use("make_bill", order="1"), say("Lakshmi gari bill ready.")]
    response = await http.post("/api/turn/stream", json={"seller_id": shop.seller_id, "text": "Lakshmi bill ivvu"})
    assert '"kind": "bill"' in response.text and '"type": "final"' in response.text
