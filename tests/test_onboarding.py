"""The first minutes with a new owner: nothing of theirs is taken in before their own yes, and
then the assistant leads a short conversation until it knows the basics of the business."""
from __future__ import annotations

import secrets

import httpx
import pytest
import pytest_asyncio

from channels.web.app import create_app
from mcp_server.tools.owner_tools import consent_version
from tests.conftest import Caller, purge_seller
from tests.fakes import FakeGenai, say, use

pytestmark = pytest.mark.asyncio(loop_scope="session")
PIN = "482915"          # a test value for a throwaway business


async def new_owner(brain, interview: bool = True) -> str:
    phone = "+9193" + "".join(secrets.choice("0123456789") for _ in range(8))
    made = await brain.call("seller_create", {"phone": phone, "display_name": "Uday", "business_name": "New Hostel",
                                              "language": "te", "interview": interview})
    return made["seller_id"]


@pytest_asyncio.fixture(loop_scope="session")
async def fresh(app, brain):
    """A business nobody has told anything yet, and a way to call its tools."""
    seller = await new_owner(brain)
    yield Caller(brain, seller)
    await purge_seller(app, seller)


@pytest_asyncio.fixture(loop_scope="session")
async def phone_app(app, brain):
    """The owner's app, signed in as a brand-new owner who has agreed to nothing yet."""
    seller = await new_owner(brain)
    fake = FakeGenai([])
    web = create_app(app.settings, brain, genai_client=fake, run_worker=False, mode="owner")
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://owner") as http:
            invite = (await brain.call("owner_invite", {"seller_id": seller}))["invite"]
            assert (await http.post("/api/join", json={"invite": invite, "pin": PIN})).status_code == 200
            yield http, fake, seller
    await purge_seller(app, seller)


async def context(call) -> str:
    return (await call("turn_begin", text="hello"))["context"]


async def test_nothing_is_taken_in_before_the_owner_agrees(app, phone_app):
    http, fake, seller = phone_app
    assert (await http.get("/api/me")).json()["consented"] is False
    assert (await http.get("/api/onboarding")).json()["consent"] is None          # reading is allowed
    for path, body in (("/api/turn", {"seller_id": seller, "text": "naadhi hostel business"}),
                       ("/api/office/act", {"action": "product", "item": "Room", "amount_inr": 5000}),
                       ("/api/onboarding/skip", {"seller_id": seller})):
        refused = await http.post(path, json=body)
        assert refused.status_code == 428 and "agree" in refused.json()["detail"], path
    assert fake.models.calls == []                                                 # no model saw their words
    async with app.db.seller_tx(seller) as conn:
        assert await conn.fetchval("select count(*) from events") == 0             # and nothing was written down


async def test_the_owners_own_yes_is_recorded_with_what_it_was_a_yes_to(app, phone_app):
    http, fake, seller = phone_app
    agreed = await http.post("/api/consent", json={"language": "te"})
    assert agreed.status_code == 200 and agreed.json()["version"] == consent_version(app.settings)
    assert (await http.get("/api/me")).json()["consented"] is True
    async with app.db.seller_tx(seller) as conn:
        row = await conn.fetchrow("select purpose, version, language, given_by, granted_at from consents")
    assert (row["purpose"], row["version"], row["language"], row["given_by"]) == ("owner_terms", consent_version(app.settings), "te", "owner_app")
    fake.models.script += [say("Namaste.\n")]
    assert (await http.post("/api/turn", json={"seller_id": seller, "text": "namaste"})).status_code == 200


async def test_a_business_made_for_someone_is_not_taken_as_their_consent(app, fresh):
    async with app.db.seller_tx(fresh.seller_id) as conn:
        assert await conn.fetchval("select count(*) from consents") == 0
    assert (await fresh("onboarding_state"))["consent"] is None


async def test_the_assistant_leads_until_it_knows_the_basics(app, fresh):
    state = await fresh("onboarding_state")
    assert state["finished"] is False and state["next"] == "business"
    assert [s["done"] for s in state["steps"]] == [False, False, False, False]
    seen = await context(fresh)
    assert "GETTING TO KNOW THIS BUSINESS" in seen and "Known so far: nothing yet." in seen
    assert "1) what the business does or makes" in seen and "ONE short question" in seen

    await fresh("remember_fact", subject="business", predicate="business_type", value="hostel")
    await fresh("set_item", name="Single share room", price_inr=10000, unit="month")
    state = await fresh("onboarding_state")
    assert state["next"] == "people" and [s["done"] for s in state["steps"]] == [True, True, False, False]
    seen = await context(fresh)
    assert "Known so far: what the business does or makes; what they sell or charge for, with the prices." in seen
    assert "1) the people they deal with regularly" in seen and "what the business does or makes (save" not in seen

    await fresh("remember_entity", kind="tenant", name="Ravi")
    await fresh("schedule_commitment", kind="collect", title="Ravi rent adagali", when="tomorrow", about="Ravi")
    done = await fresh("onboarding_state")
    assert done["finished"] is True and done["finished_now"] is True and done["next"] is None
    assert (await fresh("onboarding_state"))["finished_now"] is False              # said once
    assert "GETTING TO KNOW THIS BUSINESS" not in await context(fresh)             # from here the owner leads


async def test_an_owner_who_would_rather_just_start_can(fresh):
    assert (await fresh("onboarding_skip"))["status"] == "done"
    state = await fresh("onboarding_state")
    assert state["finished"] is True and state["next"] == "business"               # nothing known, and nobody asking
    assert "GETTING TO KNOW THIS BUSINESS" not in await context(fresh)


async def test_a_business_set_up_by_hand_is_not_interviewed(app, brain):
    seller = await new_owner(brain, interview=False)
    try:
        call = Caller(brain, seller)
        assert (await call("onboarding_state"))["finished"] is True
        assert "GETTING TO KNOW THIS BUSINESS" not in await context(call)
    finally:
        await purge_seller(app, seller)


async def test_a_customer_opens_a_shared_list_on_the_owners_address_without_signing_in(app, brain, phone_app):
    http, fake, seller = phone_app
    call = Caller(brain, seller)
    await call("set_item", name="Avakaya", price_inr=400, unit="kg")
    page = (await call("share_list", kind="price_list"))["share"]["page"]
    async with httpx.AsyncClient(transport=http._transport, base_url="http://owner") as stranger:     # no cookie
        shown = await stranger.get(page)
        assert shown.status_code == 200 and "Avakaya" in shown.text
        assert (await stranger.get("/api/me")).status_code == 401


async def test_the_interview_runs_through_the_assistant(app, brain, phone_app):
    """One turn of it, with a scripted model: what it is told, and that what it saves moves the steps on."""
    http, fake, seller = phone_app
    await http.post("/api/consent", json={"language": "te"})
    fake.models.script += [use("remember_fact", subject="business", predicate="business_type", value="hostel", confidence=1.0),
                           say("Hostel ani gurthu pettukunnanu.\n", "Rooms ki entha teesukuntaru?\n")]
    turn = await http.post("/api/turn", json={"seller_id": seller, "text": "naadhi hostel business"})
    assert turn.status_code == 200 and turn.json()["reply"].endswith("Rooms ki entha teesukuntaru?")
    told = fake.models.calls[0]["contents"][0].parts[0].text
    assert "GETTING TO KNOW THIS BUSINESS" in told
    state = (await http.get("/api/onboarding")).json()
    assert state["next"] == "sells" and state["consent"]["version"] == consent_version(app.settings)
    assert (await http.post("/api/onboarding/skip", json={"seller_id": seller})).json()["status"] == "done"


async def test_a_change_of_service_asks_the_owner_again(app, brain, phone_app):
    """A yes is a yes to one set of services. Switch the chat model and it no longer counts."""
    import dataclasses
    http, fake, seller = phone_app
    await http.post("/api/consent", json={"language": "te"})
    assert (await http.get("/api/me")).json()["consented"] is True
    before = app.settings
    app.settings = dataclasses.replace(before, ai_provider="deepseek")
    try:
        invite = (await brain.call("owner_invite", {"seller_id": seller}))["invite"]     # a fresh sign-in reads it anew
        await http.post("/api/join", json={"invite": invite, "pin": PIN})
        assert (await http.get("/api/me")).json()["consented"] is False
        assert (await http.post("/api/turn", json={"seller_id": seller, "text": "namaste"})).status_code == 428
        assert consent_version(app.settings).endswith(":deepseek")
    finally:
        app.settings = before


async def test_a_question_put_off_waits_until_tomorrow(app, fresh):
    seen = await context(fresh)
    assert "1) what the business does or makes" in seen and "call setup_later" in seen
    later = await fresh("setup_later", step="business")
    assert later["status"] == "done"
    seen = await context(fresh)
    assert "what the business does or makes (save" not in seen                     # not asked again today
    assert "1) what they sell or charge for" in seen
    assert (await fresh("setup_later", step="weather"))["status"] == "invalid"
    async with app.db.admin_tx() as conn:                                          # a day later it comes back
        await conn.execute("update sellers set settings = jsonb_set(settings, '{setup_later,business}', '\"2000-01-01\"')"
                           " where id = $1", fresh.seller_id)
    assert "1) what the business does or makes" in await context(fresh)


async def test_a_small_question_let_pass_twice_is_not_raised_again(app, fresh):
    asked = await fresh("remember_fact", subject="business", predicate="has_daily_workers", value="yes", confidence=0.3)
    assert asked["status"] == "needs_confirmation"
    assert "has_daily_workers" in (await context(fresh)) or "QUESTIONS WAITING" in await context(fresh)
    assert "never repeat or re-ask it" in await context(fresh)
    for text in ("ivvala business enthaa", "profit yentha"):                       # the owner talks about other things
        turn = await fresh("turn_begin", text=text)
        await fresh("turn_end", turn_id=turn["turn_id"], reply="₹0", model="test", tokens_in=1, tokens_out=1)
    assert "QUESTIONS WAITING" not in await context(fresh)
