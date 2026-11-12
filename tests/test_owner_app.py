"""The owner's app: nothing without signing in, one business only once signed in, and none of
the things that belong to whoever runs the service. PINs are test values for throwaway businesses."""
from __future__ import annotations

import dataclasses
import secrets

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException

from channels import push as wp
from channels.web.app import create_app
from channels.web.owner import SIGNED_IN, Guarded
from tests.conftest import purge_seller
from tests.fakes import FakeGenai, say, use

pytestmark = pytest.mark.asyncio(loop_scope="session")
PIN = "482915"


async def new_business(brain, name: str) -> tuple[str, str]:
    phone = "9194" + "".join(secrets.choice("0123456789") for _ in range(8))
    made = await brain.call("seller_create", {"phone": "+" + phone, "display_name": "Owner",
                                              "business_name": name, "language": "te"})
    return made["seller_id"], phone


@pytest_asyncio.fixture(loop_scope="session")
async def rig(app, brain):
    """An owner app, a signed-out browser, the scripted model, and two businesses: mine and theirs."""
    mine, my_phone = await new_business(brain, "Mine Pickles")
    theirs, _ = await new_business(brain, "Theirs Tailors")
    fake = FakeGenai([])
    settings = dataclasses.replace(app.settings, vapid_private_key=wp.new_private_key())
    web = create_app(settings, brain, genai_client=fake, run_worker=False, mode="owner")
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://owner") as http:
            yield {"http": http, "fake": fake, "mine": mine, "phone": my_phone, "theirs": theirs, "web": web}
    await purge_seller(app, mine)
    await purge_seller(app, theirs)


async def sign_in(rig, brain) -> httpx.Response:
    """Join with an invite, and agree to what is kept: an owner who has not agreed can do nothing (test_onboarding)."""
    invite = (await brain.call("owner_invite", {"seller_id": rig["mine"]}))["invite"]
    joined = await rig["http"].post("/api/join", json={"invite": invite, "pin": PIN})
    await rig["http"].post("/api/consent", json={"language": "te"})
    return joined


async def test_nothing_is_reachable_without_signing_in(rig):
    http = rig["http"]
    home = await http.get("/")                   # a visitor sees the front page, with the way in
    assert home.status_code == 200 and "/login" in home.text and "Sahachar" in home.text
    policy = home.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in policy and "'unsafe-inline'" not in policy.split("style-src")[0]
    assert (await http.get("/login")).status_code == 200 and (await http.get("/static/app.css")).status_code == 200
    for path in ("/api/today?seller_id=" + rig["mine"], "/api/sellers", "/api/me", "/api/turns?seller_id=" + rig["mine"], "/graph"):
        assert (await http.get(path)).status_code == 401, path
    blocked = await http.post("/api/turn/stream", json={"seller_id": rig["mine"], "text": "hello"})
    assert blocked.status_code == 401 and rig["fake"].models.calls == []


async def test_an_invite_signs_the_owner_in_with_a_cookie_scripts_cannot_read(rig, brain):
    joined = await sign_in(rig, brain)
    assert joined.status_code == 200 and joined.json() == {"status": "ok", "business": "Mine Pickles"}
    cookie = joined.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "bb_session=" in cookie
    home = await rig["http"].get("/")
    # The page is marked as the owner's app before any script runs. The marker must not be "owner":
    # that class already styles the owner's own message bubbles.
    assert home.status_code == 200 and '<html lang="en" class="owner-app">' in home.text
    policy = home.headers["content-security-policy"]
    assert "script-src 'self'" in policy and "frame-ancestors 'none'" in policy and home.headers["x-frame-options"] == "DENY"
    listed = (await rig["http"].get("/api/sellers")).json()["sellers"]
    assert [s["business_name"] for s in listed] == ["Mine Pickles"]            # one business: their own
    me = (await rig["http"].get("/api/me")).json()
    assert me["seller"]["id"] == rig["mine"] and len(me["push"]) == 87          # the key a browser subscribes with


async def test_another_business_cannot_be_reached_by_naming_it(rig, brain):
    await sign_in(rig, brain)
    http, fake = rig["http"], rig["fake"]
    fake.models.script += [use("remember_entity", name="Intruder", kind="customer", confidence=1.0), say("Save chesanu.")]
    # The page claims to be the other business. The server uses the signed-in owner's own.
    done = await http.post("/api/turn", json={"seller_id": rig["theirs"], "text": "Intruder ane customer undi"})
    assert done.status_code == 200
    mine = await brain.call("inspect_graph", {}, seller_id=rig["mine"])
    theirs = await brain.call("inspect_graph", {}, seller_id=rig["theirs"])
    assert "Intruder" in [n["name"] for n in mine["nodes"]] and "Intruder" not in [n["name"] for n in theirs["nodes"]]
    today = (await http.get("/api/today", params={"seller_id": rig["theirs"]})).json()
    turns = (await http.get("/api/turns", params={"seller_id": rig["theirs"]})).json()["turns"]
    assert today["status"] == "ok" and [t["text"] for t in turns] == ["Intruder ane customer undi"]   # my own turns


async def test_the_back_office_is_the_signed_in_owners_own(rig, brain):
    await sign_in(rig, brain)
    http = rig["http"]
    await brain.call("set_item", {"name": "Their Blouse", "price_inr": 500, "unit": "pc", "confidence": 1.0}, seller_id=rig["theirs"])
    await brain.call("remember_entity", {"kind": "customer", "name": "Their Customer"}, seller_id=rig["theirs"])
    person = (await brain.call("compute", {"kind": "people"}, seller_id=rig["theirs"]))["people"][0]
    # The page names the other business. Both the tap and the screen land on the owner's own.
    made = await http.post("/api/office/act", json={"seller_id": rig["theirs"], "action": "product", "item": "My Avakaya",
                                                    "amount_inr": 400, "unit": "kg"})
    assert made.status_code == 200 and made.json()["ok"]
    shown = (await http.get("/api/office/products", params={"seller_id": rig["theirs"]})).json()["products"]
    assert [p["name"] for p in shown] == ["My Avakaya"]
    theirs = await brain.call("compute", {"kind": "products"}, seller_id=rig["theirs"])
    assert [p["name"] for p in theirs["products"]] == ["Their Blouse"]
    assert (await http.get(f"/api/node/{person['id']}", params={"seller_id": rig["theirs"]})).status_code == 404
    home = await http.get("/")
    assert "/static/ui.css" in home.text and "/static/office.js" in home.text
    assert "https://fonts.gstatic.com" in home.headers["content-security-policy"]     # the app's typefaces load


async def test_the_guard_on_the_core_refuses_what_a_route_might_let_through(brain):
    guarded = Guarded(brain)
    mark = SIGNED_IN.set("11111111-1111-1111-1111-111111111111")
    try:
        with pytest.raises(HTTPException) as other:
            await guarded.call("inspect_graph", {}, seller_id="22222222-2222-2222-2222-222222222222")
        with pytest.raises(HTTPException) as everything:
            await guarded.call("sellers_list")
        assert other.value.status_code == everything.value.status_code == 403
        SIGNED_IN.set("")
        with pytest.raises(HTTPException):
            await guarded.call("push_targets", {"seller_id": "22222222-2222-2222-2222-222222222222"})
        assert (await guarded.call("owner_session", {"session": "made-up"}))["status"] == "not_found"   # sign-in itself is open
    finally:
        SIGNED_IN.reset(mark)
    assert (await guarded.call("sellers_list"))["status"] == "ok"      # outside an owner's request: the worker


async def test_what_belongs_to_whoever_runs_the_service_is_not_here(rig, brain):
    await sign_in(rig, brain)
    http = rig["http"]
    for path, body in (("/api/sellers", {"phone": "+919000000009", "display_name": "x", "business_name": "x"}),
                       ("/api/token", {"seller_id": rig["mine"]}), ("/api/invite", {"seller_id": rig["theirs"]}),
                       ("/api/episode", {"seller_id": rig["mine"]})):
        assert (await http.post(path, json=body)).status_code == 403, path
    assert (await http.get("/api/docs")).status_code == 404 and (await http.get("/api/openapi.json")).status_code == 404
    assert (await http.get("/api/config")).json()["mcp_url"] is None


async def test_a_request_from_another_site_is_refused(rig, brain):
    await sign_in(rig, brain)
    http = rig["http"]
    forged = await http.post("/api/turn", json={"seller_id": rig["mine"], "text": "hello"}, headers={"Origin": "https://evil.example"})
    assert forged.status_code == 403 and rig["fake"].models.calls == []
    rig["fake"].models.script += [say("Namaste.")]
    own = await http.post("/api/turn", json={"seller_id": rig["mine"], "text": "hello"}, headers={"Origin": "http://owner"})
    assert own.status_code == 200 and own.json()["reply"] == "Namaste."


async def test_signing_in_with_the_pin_and_what_guessing_gets(rig, brain):
    await sign_in(rig, brain)
    http = rig["http"]
    assert (await http.post("/api/logout")).status_code == 200
    assert (await http.get("/api/me")).status_code == 401                   # the cookie is gone and the session ended
    wrong = await http.post("/api/login", json={"phone": rig["phone"], "pin": "730164"})
    assert wrong.status_code == 401 and "not right" in wrong.json()["detail"]
    right = await http.post("/api/login", json={"phone": rig["phone"], "pin": PIN})
    assert right.status_code == 200 and (await http.get("/api/me")).status_code == 200
    await http.post("/api/logout")
    codes = [(await http.post("/api/login", json={"phone": rig["phone"], "pin": "730164"})).status_code for _ in range(10)]
    assert codes[:4] == [401, 401, 401, 401] and 423 in codes       # five wrong in all: locked
    assert codes[-1] == 429                                         # and one address cannot keep trying


async def test_a_streamed_turn_and_notifications_for_the_signed_in_owner(rig, brain):
    await sign_in(rig, brain)
    http, fake = rig["http"], rig["fake"]
    fake.models.script += [say("Cheppandi.\n", "Emi kavali?")]
    stream = await http.post("/api/turn/stream", json={"seller_id": rig["mine"], "text": "hello"})
    assert stream.status_code == 200 and '"type": "final"' in stream.text
    saved = await http.post("/api/push/subscribe", json={
        "endpoint": "https://fcm.googleapis.com/fcm/send/phone1", "p256dh": "key", "auth": "secret"})
    assert saved.status_code == 200
    assert len((await brain.call("push_targets", {"seller_id": rig["mine"]}))["targets"]) == 1
    assert (await brain.call("push_targets", {"seller_id": rig["theirs"]}))["targets"] == []
    elsewhere = await http.post("/api/push/subscribe", json={"endpoint": "https://internal.example/x", "p256dh": "k", "auth": "s"})
    assert elsewhere.status_code == 400


async def test_a_customer_opens_a_bill_without_any_account(rig, brain):
    await brain.call("set_item", {"name": "Avakaya", "price_inr": 400, "unit": "kg"}, seller_id=rig["mine"])
    await brain.call("record_order", {"customer": "Lakshmi", "lines": [{"item": "Avakaya", "qty": 2}]}, seller_id=rig["mine"])
    picture = (await brain.call("make_bill", {"order": "1"}, seller_id=rig["mine"]))["share"]["image"]
    bill = await rig["http"].get(picture)                              # nobody is signed in on this browser
    assert bill.status_code == 200 and "Mine Pickles" in bill.text and "₹800" in bill.text


async def test_on_https_the_cookie_is_marked_secure(app, brain):
    seller, _ = await new_business(brain, "Secure Sweets")
    settings = dataclasses.replace(app.settings, owner_url="https://app.example.in")
    web = create_app(settings, brain, genai_client=FakeGenai([]), run_worker=False, mode="owner")
    try:
        async with web.router.lifespan_context(web):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="https://app.example.in") as http:
                made = await brain.call("owner_invite", {"seller_id": seller})
                joined = await http.post("/api/join", json={"invite": made["invite"], "pin": PIN})
                assert "secure" in joined.headers["set-cookie"].lower()
    finally:
        await purge_seller(app, seller)


async def test_a_customer_order_form_posts_with_a_null_origin(rig, brain):
    """The shop page is sent with no-referrer, so its own form post says Origin: null. That is this app's own
    page (Sec-Fetch-Site says so) and must not be refused; a post from another site still is."""
    call = lambda tool, **a: brain.call(tool, a, seller_id=rig["mine"])   # noqa: E731
    await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=1.0)
    page = (await call("share_list", kind="price_list", confidence=1.0))["share"]["page"]
    token = page.split("/v/")[1]
    item = next(c for c in (await rig["http"].get(page)).text.split('name="q:')[1:])[:36]
    same = {"origin": "null", "sec-fetch-site": "same-origin"}
    sent = await rig["http"].post(f"/v/{token}/order", headers=same,
                                  data={f"q:{item}": "1", "name": "Lakshmi", "phone": "9848012345"})
    assert sent.status_code == 303 and sent.headers["location"].startswith("/o/")
    mine = await rig["http"].get(sent.headers["location"])                # no sign-in for the customer's own page
    assert mine.status_code == 200 and "Lakshmi" in mine.text
    foreign = {"origin": "null", "sec-fetch-site": "cross-site"}
    refused = await rig["http"].post(f"/v/{token}/order", headers=foreign,
                                     data={f"q:{item}": "1", "name": "Lakshmi", "phone": "9848012345"})
    assert refused.status_code == 403
