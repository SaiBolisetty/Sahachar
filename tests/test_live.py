"""Live voice: a spoken conversation is the same turns, the same tools and the same checks as a typed
one. The model here is a stand-in that plays a script; no live model is called."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import pytest_asyncio

from channels.live import LiveSession, LiveSettings, read_message
from channels.web.app import create_app
from tests.conftest import Caller, make_seller, purge_seller
from tests.fakes import FakeGenai

pytestmark = pytest.mark.asyncio(loop_scope="session")
LIVE = LiveSettings(enabled=True, model="stand-in-live", location=None, voice=None, usd_in_per_mtok=0, usd_out_per_mtok=0)
PIN = "482915"


def heard(text: str) -> dict[str, Any]:
    return {"type": "heard", "text": text}


def said(text: str) -> dict[str, Any]:
    return {"type": "said", "text": text}


def use(tool: str, _id: str = "c1", **args: Any) -> dict[str, Any]:
    return {"type": "tool_calls", "calls": [{"id": _id, "name": tool, "args": args}]}


AUDIO, DONE, CUT = {"type": "audio", "data": b"\x01\x02" * 240}, {"type": "turn_complete"}, {"type": "interrupted"}


class StandIn:
    """A live model that plays a script. After a tool call it waits for the answer, as the real one does.
    A callable in the script is given the answers so far and returns the next event."""

    def __init__(self, script: list[Any]) -> None:
        self.script, self.answers, self.audio, self.texts = script, [], [], []
        self._answered = asyncio.Event()

    async def send_audio(self, pcm: bytes) -> None:
        self.audio.append(pcm)

    async def send_text(self, text: str) -> None:
        self.texts.append(text)

    async def send_tool_results(self, results: list[dict[str, Any]]) -> None:
        self.answers.extend(results)
        self._answered.set()

    async def events(self):
        for item in self.script:
            event = item(self.answers) if callable(item) else item
            if event["type"] == "tool_calls":
                self._answered.clear()
                yield event
                await asyncio.wait_for(self._answered.wait(), 15)
            else:
                yield event


class Page:
    """What the owner's page would have been sent."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.audio = 0

    async def __call__(self, item: Any) -> None:
        if isinstance(item, (bytes, bytearray)):
            self.audio += len(item)
        else:
            self.events.append(item)

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["type"] == kind]


@pytest_asyncio.fixture(loop_scope="session")
async def shop(app, brain):
    seller = await make_seller(brain, business="Live Test Pickles")
    call = Caller(brain, seller)
    await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=0.95)
    for name in ("Ravi", "Lakshmi"):
        await call("remember_entity", kind="customer", name=name, confidence=0.95)
    yield seller
    await purge_seller(app, seller)


async def talk(brain, seller: str, script: list[Any]) -> tuple[Page, StandIn, LiveSession]:
    page, model = Page(), StandIn(script)
    session = LiveSession(brain=brain, seller_id=seller, send=page, live=LIVE)
    opened = await session.open()
    assert "YOU ARE SPEAKING ALOUD" in opened["instruction"] and "Avakaya" in opened["instruction"]
    assert any(t["name"] == "record_order" for t in opened["tools"])
    await session.run(model)
    return page, model, session


async def test_a_spoken_order_is_a_turn_like_any_other(app, brain, shop):
    page, model, _ = await talk(brain, shop, [
        heard("Lakshmi garu ki rendu kilo "), heard("avakaya"),
        use("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 2}], confidence=0.95),
        AUDIO, said("Lakshmi garu, rendu kilo avakaya, ₹800. Save cheyyana?"), DONE,
        heard("avunu"),
        lambda answers: use("confirm", "c2", proposal_id=answers[0]["response"]["proposal_id"], answer="yes"),
        AUDIO, said("Save ayyindi."), DONE])
    step, yes = page.of("step")
    # Heard, not typed: the core reads the order back before it saves it, here as everywhere.
    assert step["tool"] == "record_order" and step["status"] == "needs_confirmation" and "₹800" in step["ask"]["question"]
    assert model.answers[0]["id"] == "c1" and model.answers[0]["response"]["status"] == "needs_confirmation"
    assert yes["tool"] == "confirm" and yes["status"] == "done"
    turn = page.of("turn")[0]
    assert turn["heard"] == "Lakshmi garu ki rendu kilo avakaya" and "₹800" in turn["said"]
    assert turn["flag"] is None                      # ₹800 is what the tool worked out
    assert turn["first_audio_ms"] is not None and page.audio == 960
    assert page.of("speaking") and page.of("heard")[1]["text"] == "Lakshmi garu ki rendu kilo avakaya"
    async with app.db.seller_tx(shop) as conn:
        row = await conn.fetchrow("select channel, thread_key, payload from events where id = $1", turn["turn_id"])
        reply = await conn.fetchrow("select payload, model from events where parent_event_id = $1 and kind = 'reply_out'",
                                    turn["turn_id"])
        orders = await conn.fetchval("select count(*) from orders")
    assert row["channel"] == "live" and row["thread_key"] == f"web:{shop}"
    assert row["payload"]["stt"]["provider"] == "gemini-live"       # so the core knows it was heard, not typed
    assert reply["model"] == "stand-in-live" and reply["payload"]["live"] is True and orders == 1


async def test_money_heard_aloud_is_read_back_and_a_spoken_yes_saves_it(app, brain, shop):
    page, model, _ = await talk(brain, shop, [
        heard("Ravi 1200 ichadu"),
        use("record_money", direction="in", amount_inr=1200, counterparty="Ravi", confidence=0.95),
        AUDIO, said("Ravi, ₹1,200 vachayi. Avuna?"), DONE,
        heard("avunu"),
        lambda answers: use("confirm", "c2", proposal_id=answers[0]["response"]["proposal_id"], answer="yes"),
        AUDIO, said("Save chesanu."), DONE])
    asked, confirmed = page.of("step")
    assert asked["status"] == "needs_confirmation" and asked["ask"]["proposal_id"]
    assert "voice" in asked["ask"]["why_codes"]
    assert confirmed["tool"] == "confirm" and confirmed["status"] == "done"
    assert len(page.of("turn")) == 2
    async with app.db.seller_tx(shop) as conn:
        paid = await conn.fetchval("select coalesce(sum(amount_inr), 0) from ledger_live where direction = 'in'")
    assert float(paid) == 1200


async def test_an_amount_that_is_in_no_record_is_flagged(brain, shop):
    page, _, _ = await talk(brain, shop, [heard("Ravi entha ivvali"), AUDIO, said("Ravi ₹7,350 ivvali."), DONE])
    turn = page.of("turn")[0]
    assert turn["steps"] == [] and turn["flag"]["invented_amounts"] == ["7350"]


async def test_being_cut_off_before_anything_was_done_joins_the_two_halves(app, brain, shop):
    page, _, _ = await talk(brain, shop, [
        heard("Ravi ki oka kilo "), AUDIO, said("Ravi ki oka"), CUT, DONE,
        heard("kaadu, moodu kilo avakaya"),
        use("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 3}], confidence=0.95),
        AUDIO, said("Ravi, moodu kilo."), DONE])
    assert page.of("interrupted")
    turns = page.of("turn")
    assert len(turns) == 1 and turns[0]["heard"] == "Ravi ki oka kilo kaadu, moodu kilo avakaya"
    assert turns[0]["said"] == "Ravi, moodu kilo."


async def test_talk_with_no_tool_is_still_on_record_and_noise_is_not(app, brain, shop):
    page, _, session = await talk(brain, shop, [
        AUDIO, said("Namaskaram."), DONE,                               # the model spoke unasked
        heard("ela unnav"), AUDIO, said("Bagunnanu."), DONE])
    assert [t["heard"] for t in page.of("turn")] == ["ela unnav"] and session.turns == 1


async def test_a_tool_that_fails_is_told_to_the_model_and_the_turn_still_closes(brain, shop):
    page, model, _ = await talk(brain, shop, [
        heard("Suresh order"), use("no_such_tool", x=1), AUDIO, said("Adi kudaradu."), DONE])
    assert model.answers[0]["response"]["status"] in ("error", "invalid", "not_found")
    assert len(page.of("turn")) == 1


async def test_the_reply_that_follows_a_tool_call_belongs_to_the_same_turn(brain, shop):
    # What the real model does: its turn ends at the tool call, and it speaks in the turn after.
    page, _, _ = await talk(brain, shop, [
        heard("Sunitha ki oka kilo avakaya"),
        use("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 1}], confidence=0.95), DONE,
        {"type": "usage", "tokens_in": 900, "tokens_out": 40},
        AUDIO, said("Lakshmi garu, oka kilo avakaya, ₹400. Save cheyyana?"), DONE])
    turns = page.of("turn")
    assert len(turns) == 1 and turns[0]["said"].endswith("Save cheyyana?")
    assert turns[0]["steps"][0]["status"] == "needs_confirmation" and turns[0]["first_audio_ms"] is not None
    assert turns[0]["usage"]["tokens_in"] == 900


async def test_the_count_that_arrives_just_after_the_last_word_is_in_that_turn(brain, shop):
    page, _, _ = await talk(brain, shop, [
        heard("ela unnav"), AUDIO, said("Bagunnanu."), DONE, {"type": "usage", "tokens_in": 15_000, "tokens_out": 60},
        heard("sare"), AUDIO, said("Sare."), DONE])
    first, second = page.of("turn")
    assert first["usage"]["tokens_in"] == 15_000 and first["usage"]["tokens_out"] == 60
    assert second["usage"]["tokens_in"] == 0 and LiveSettings.load({"LIVE_TOOLS": "confirm, undo_last"}).tools == ("confirm", "undo_last")


async def test_the_response_time_of_speech_is_the_one_the_owners_device_measured(app, brain, shop):
    page, model = Page(), StandIn([heard("ela unnav"), AUDIO, said("Bagunnanu."), DONE])
    session = LiveSession(brain=brain, seller_id=shop, send=page, live=LIVE)
    await session.open()
    session.heard_to_voice(1840)
    session.heard_to_voice("nonsense")              # a page that sends rubbish changes nothing
    await session.run(model)
    turn = page.of("turn")[0]
    assert turn["timing"]["voice_ms"] == 1840
    async with app.db.seller_tx(shop) as conn:
        kept = await conn.fetchval("select payload->'timing'->>'voice_ms' from events where parent_event_id = $1"
                                   " and kind = 'reply_out'", turn["turn_id"])
    assert kept == "1840"


async def test_an_order_from_someone_who_already_owes_says_so(brain, shop):
    call = Caller(brain, shop)
    first = await call("record_order", customer="Sunitha", lines=[{"item": "Avakaya", "qty": 3}], confidence=1.0)
    assert first["status"] == "done" and "customer_owes" not in first          # nothing owed before the first order
    await call("record_money", direction="in", amount_inr=500, counterparty="Sunitha", confidence=1.0)
    second = await call("record_order", customer="Sunitha", lines=[{"item": "Avakaya", "qty": 1}], confidence=1.0)
    # 3 kg at ₹400 less ₹500 paid: ₹700 owed before; the new ₹400 makes ₹1,100. Code's sum, not the model's.
    assert float(second["customer_owes"]["before_this_order_inr"]) == 700
    assert float(second["customer_owes"]["now_inr"]) == 1100
    assert any("already owed ₹700" in n and "₹1,100" in n for n in second["notes"])


async def test_a_tap_on_the_screen_is_told_to_the_model(brain, shop):
    page, model = Page(), StandIn([])
    session = LiveSession(brain=brain, seller_id=shop, send=page, live=LIVE)
    session.model = model
    await session.tapped("The owner tapped Yes: Ravi, ₹1,200 received.")
    assert model.texts == ["[screen] The owner tapped Yes: Ravi, ₹1,200 received."]


async def test_gemini_messages_become_the_same_events():
    from google.genai import types

    message = types.LiveServerMessage(server_content=types.LiveServerContent(
        input_transcription=types.Transcription(text="rendu kilo"),
        output_transcription=types.Transcription(text="sare"),
        model_turn=types.Content(role="model", parts=[types.Part(inline_data=types.Blob(data=b"\x00\x01", mime_type="audio/pcm"))]),
        turn_complete=True))
    assert [e["type"] for e in read_message(message)] == ["heard", "audio", "said", "turn_complete"]
    call = types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[
        types.FunctionCall(id="x1", name="record_order", args={"customer": "Ravi"})]))
    assert read_message(call) == [{"type": "tool_calls", "calls": [{"id": "x1", "name": "record_order", "args": {"customer": "Ravi"}}]}]
    cut = types.LiveServerMessage(server_content=types.LiveServerContent(interrupted=True))
    assert read_message(cut) == [{"type": "interrupted"}]


async def test_settings_are_off_unless_asked_for():
    assert LiveSettings.load({}).enabled is False and LiveSettings.load({}).model == "gemini-3.8-live"
    on = LiveSettings.load({"LIVE_VOICE": "1", "LIVE_MODEL": "m", "LIVE_LOCATION": "us-central1"})
    assert on.enabled and on.model == "m" and on.location == "us-central1"


# -- the socket -------------------------------------------------------------------------------


async def serve(web: Any) -> tuple[Any, asyncio.Task, str]:
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(web, host="127.0.0.1", port=0, log_level="warning", lifespan="on"))
    task = asyncio.ensure_future(server.serve())
    for _ in range(200):
        if server.started:
            break
        await asyncio.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    return server, task, f"127.0.0.1:{port}"


async def test_the_socket_needs_the_owner_and_carries_a_conversation(app, brain, monkeypatch):
    import websockets

    from channels.web.live_routes import install

    monkeypatch.setenv("LIVE_VOICE", "0")       # the app must not add its own routes to the real model
    seller = await make_seller(brain, business="Live Socket Pickles")
    call = Caller(brain, seller)
    models: list[StandIn] = []

    @asynccontextmanager
    async def connect(opened: dict[str, Any]):
        models.append(StandIn([
            heard("Ravi ki rendu kilo avakaya"),
            use("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 2}], confidence=0.95),
            AUDIO, said("Ravi, rendu kilo avakaya. Save cheyyana?"), DONE,
            {"type": "going_away", "seconds": "0"}]))
        yield models[-1]

    try:
        await call("set_item", name="Avakaya", price_inr=400, unit="kg", confidence=0.95)
        await call("remember_entity", kind="customer", name="Ravi", confidence=0.95)
        web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False, mode="owner")
        assert "/api/live" not in {getattr(r, "path", "") for r in web.routes}     # nothing real to reach
        install(web, app.settings, "owner", live=LIVE, connect=connect)
        server, task, host = await serve(web)
        try:
            # Nobody signed in: no conversation. Another site's page: none either.
            with pytest.raises(websockets.exceptions.ConnectionClosed) as refused:
                async with websockets.connect(f"ws://{host}/api/live") as ws:
                    await ws.recv()
            assert refused.value.rcvd.code == 4401
            async with httpx.AsyncClient(base_url=f"http://{host}") as owner:
                invite = (await brain.call("owner_invite", {"seller_id": seller}))["invite"]
                assert (await owner.post("/api/join", json={"invite": invite, "pin": PIN})).status_code == 200
                cookie = "; ".join(f"{k}={v}" for k, v in owner.cookies.items())
                with pytest.raises(websockets.exceptions.ConnectionClosed) as early:
                    async with websockets.connect(f"ws://{host}/api/live", additional_headers={"Cookie": cookie}) as ws:
                        await ws.recv()
                assert early.value.rcvd.code == 4428                  # signed in, but has not agreed yet
                assert (await owner.post("/api/consent", json={"language": "te"})).status_code == 200
                assert (await owner.get("/live")).status_code == 200
                with pytest.raises(websockets.exceptions.InvalidStatus) as foreign:
                    async with websockets.connect(f"ws://{host}/api/live", origin="https://elsewhere.example",
                                                  additional_headers={"Cookie": cookie}) as ws:
                        await ws.recv()
                assert foreign.value.response.status_code == 403

                got: list[dict[str, Any]] = []
                sound = 0
                async with websockets.connect(f"ws://{host}/api/live", additional_headers={"Cookie": cookie}) as ws:
                    await ws.send(b"\x00\x00" * 320)                  # a little of the owner's microphone
                    try:
                        async for frame in ws:
                            if isinstance(frame, bytes):
                                sound += len(frame)
                            else:
                                got.append(json.loads(frame))
                    except websockets.exceptions.ConnectionClosed:
                        pass
                kinds = [e["type"] for e in got]
                assert kinds[0] == "ready" and "step" in kinds and "turn" in kinds and sound == 480
                turn = next(e for e in got if e["type"] == "turn")
                assert turn["steps"][0]["status"] == "needs_confirmation" and turn["heard"] == "Ravi ki rendu kilo avakaya"
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 15)
        async with app.db.seller_tx(seller) as conn:
            assert await conn.fetchval("select count(*) from orders") == 0      # asked, not yet answered: nothing saved
    finally:
        await purge_seller(app, seller)


async def test_with_the_switch_off_the_app_has_no_live_route(app, brain, monkeypatch):
    monkeypatch.setenv("LIVE_VOICE", "0")
    web = create_app(app.settings, brain, genai_client=FakeGenai([]), run_worker=False, mode="owner")
    paths = {getattr(r, "path", "") for r in web.routes}
    assert "/api/live" not in paths and "/live" not in paths


# -- a helper speaking -------------------------------------------------------------------------


async def test_what_a_helper_may_not_do_alone_waits_for_the_owner(app, brain, shop):
    from channels.web.owner import HELPER, SIGNED_IN, Guarded

    kumar = {"id": "h1", "name": "Kumar", "powers": ["orders"]}
    told: list[tuple[str, dict[str, Any]]] = []

    async def notify(seller_id: str, sent: dict[str, Any]) -> None:
        told.append((seller_id, sent))

    marks = SIGNED_IN.set(shop), HELPER.set(kumar)
    try:
        page, model = Page(), StandIn([
            heard("Ravi 900 ichadu"),
            use("record_money", direction="in", amount_inr=900, counterparty="Ravi", confidence=0.95),
            AUDIO, said("Idi owner ki pampanu. Vaaru avunu ante save avutundi."), DONE])
        session = LiveSession(brain=Guarded(brain), seller_id=shop, send=page, live=LIVE, helper=kumar, notify=notify)
        await session.open()
        await session.run(model)
        step = page.of("step")[0]
        # Money is not among Kumar's powers. It is not refused and not saved: it waits for the owner.
        assert step["status"] == "waiting_for_owner" and "ask" not in step
        answer = model.answers[0]["response"]
        assert answer["status"] == "waiting_for_owner" and answer["question"].startswith("Kumar: ")
        assert told == [(shop, {"title": "Kumar needs your yes", "text": answer["question"]})]
        async with app.db.seller_tx(shop) as conn:
            before = await conn.fetchval("select coalesce(sum(amount_inr), 0) from ledger_live where direction = 'in'")
            waiting = await conn.fetchval("select question from pending_questions where proposal_id::text like $1 || '%'",
                                          answer["proposal_id"])
            heard_as = await conn.fetchval("select payload->>'text' from events where kind = 'message_in'"
                                           " order by occurred_at desc limit 1")
        assert waiting == answer["question"] and heard_as.startswith("[Kumar, helper]")
        # Kumar cannot say yes to it himself.
        own = await Guarded(brain).call("confirm", {"proposal_id": answer["proposal_id"], "answer": "yes"}, seller_id=shop)
        assert own["status"] == "not_allowed"
    finally:
        SIGNED_IN.reset(marks[0])
        HELPER.reset(marks[1])
    # The owner can, and then it is saved.
    yes = await brain.call("confirm", {"proposal_id": answer["proposal_id"], "answer": "yes"}, seller_id=shop)
    assert yes["status"] == "done"
    async with app.db.seller_tx(shop) as conn:
        after = await conn.fetchval("select coalesce(sum(amount_inr), 0) from ledger_live where direction = 'in'")
    assert float(after) - float(before) == 900


async def test_holding_for_the_owner_never_saves_and_never_widens_what_can_be_asked(app, brain, shop):
    async def hold(tool: str, **args: Any) -> dict[str, Any]:
        return await brain.call("hold_for_owner", {"tool": tool, "asked_by": "Kumar", "args": args}, seller_id=shop)

    async with app.db.seller_tx(shop) as conn:
        before = await conn.fetchval("select count(*) from orders")
    held = await hold("record_order", customer="Ravi", lines=[{"item": "Avakaya", "qty": 1}], confidence=1.0)
    assert held["status"] == "waiting_for_owner"        # full confidence, typed: still only a question
    async with app.db.seller_tx(shop) as conn:
        assert await conn.fetchval("select count(*) from orders") == before
    for tool in ("confirm", "seller_create", "helper_invite", "no_such_tool"):
        refused = await hold(tool)
        assert refused["status"] == "not_allowed", tool
    unclear = await hold("record_order", customer="Ravi")
    assert unclear["status"] in ("invalid", "not_found", "ambiguous")


# -- what it cost, and what it added up to -----------------------------------------------------


async def test_a_spoken_turn_is_priced_at_the_live_rates_and_counted_in_the_month(app, brain, shop):
    from datetime import datetime, timezone

    from scripts.live_report import show, summarise

    priced = LiveSettings(enabled=True, model="stand-in-live", location=None, voice=None,
                          usd_in_per_mtok=3.0, usd_out_per_mtok=12.0)
    async with app.db.seller_tx(shop) as conn:
        before = float(await conn.fetchval("select coalesce(sum(cost_inr), 0) from usage_monthly"))
    began = datetime.now(timezone.utc)
    page, model = Page(), StandIn([
        heard("Lakshmi ki oka kilo avakaya"),
        use("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 1}], confidence=0.95),
        {"type": "usage", "tokens_in": 20_000, "tokens_out": 500},
        AUDIO, said("Lakshmi garu, oka kilo avakaya, ₹400. Save cheyyana?"), DONE,
        heard("avunu"),
        lambda answers: use("confirm", "c2", proposal_id=answers[0]["response"]["proposal_id"], answer="yes"),
        {"type": "usage", "tokens_in": 21_000, "tokens_out": 300},
        AUDIO, said("Save ayyindi."), DONE])
    session = LiveSession(brain=brain, seller_id=shop, send=page, live=priced, usd_inr=90.0)
    await session.open()
    await session.run(model)
    first, second = page.of("turn")
    # 20,000 in at $3 and 500 out at $12 per million, at ₹90 to the dollar.
    assert first["usage"] == {"tokens_in": 20_000, "tokens_out": 500, "priced": True, "cost_inr": 5.94}
    assert second["usage"]["cost_inr"] == 5.994
    async with app.db.seller_tx(shop) as conn:
        after = float(await conn.fetchval("select coalesce(sum(cost_inr), 0) from usage_monthly"))
        found = await summarise(conn, shop, began)
    assert round(after - before, 2) >= 11.93            # both turns are in the month's total
    assert found["turns"] == 2 and found["entries_saved_by_voice"] == 1 and found["answered_by_voice"] == 1
    assert found["questions_asked"] == 1 and found["priced"] and found["cost_inr"] == 11.93
    assert found["cost_per_entry_inr"] == 11.93 and found["first_word_ms"]["measured_turns"] == 2
    assert "100% without a touch" in show(found)


async def test_a_conversation_that_uses_up_the_months_budget_ends_there(app, brain, shop):
    priced = LiveSettings(enabled=True, model="stand-in-live", location=None, voice=None,
                          usd_in_per_mtok=3.0, usd_out_per_mtok=12.0)
    page, model = Page(), StandIn([
        heard("Ravi ki enta baaki?"),
        {"type": "usage", "tokens_in": 20_000, "tokens_out": 500},
        AUDIO, said("Ravi garu emi baaki levu."), DONE])
    session = LiveSession(brain=brain, seller_id=shop, send=page, live=priced, usd_inr=90.0)
    await session.open()                         # the month's row exists from here
    async with app.db.admin_tx() as conn:
        await conn.execute("update usage_monthly set budget_inr = 5 where seller_id = $1", shop)
    assert not session.over_budget.is_set()
    await session.run(model)
    # One turn at ₹5.94 passes a ₹5 budget: the socket is told to end the conversation.
    assert page.of("turn")[0]["usage"]["cost_inr"] == 5.94
    assert session.over_budget.is_set()
    with pytest.raises(Exception, match="budget"):
        await LiveSession(brain=brain, seller_id=shop, send=Page(), live=priced).open()
