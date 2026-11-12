"""The WhatsApp channel against a stand-in for Meta's Graph API, a scripted model and a fake
speech service. Everything except Meta's own servers is real: the webhook app, the signature
check, the core, the database."""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import json
import secrets
from typing import Any

import httpx
import pytest
import pytest_asyncio

from channels.whatsapp import app as wa_app
from channels.whatsapp.app import WhatsAppChannel
from channels.whatsapp.client import pieces
from tests.conftest import purge_seller
from tests.fakes import FakeGenai, say, use

pytestmark = pytest.mark.asyncio(loop_scope="session")
SECRET, VERIFY, NUMBER_ID = "app-secret-for-tests", "verify-token-for-tests", "100200300"


class Graph:
    """Meta's side: remembers what the channel sent, and serves one voice note."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.voice = b"OggS" + b"\x00" * 4000

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer token-for-tests"
        if request.method == "POST" and request.url.path.endswith(f"/{NUMBER_ID}/messages"):
            self.sent.append(json.loads(request.content))
            return httpx.Response(200, json={"messages": [{"id": "wamid.out"}]})
        if request.method == "GET" and request.url.path.endswith("/VOICE1"):
            return httpx.Response(200, json={"url": "https://media.example/v1", "mime_type": "audio/ogg; codecs=opus",
                                             "file_size": len(self.voice)})
        if request.url.host == "media.example":
            return httpx.Response(200, content=self.voice)
        return httpx.Response(404, json={"error": {"message": "unknown"}})

    @property
    def messages(self) -> list[dict[str, Any]]:
        return [m for m in self.sent if "status" not in m]      # without the read receipts


class FakeSpeech:
    heard = "Lakshmi ane customer undi"

    keyterms: list[str] | None = None

    async def transcribe(self, audio: bytes, filename: str, content_type: str, language: str | None = None,
                         seconds: float | None = None, keyterms: list[str] | None = None) -> dict[str, Any]:
        assert audio.startswith(b"OggS") and content_type.startswith("audio/ogg")
        self.keyterms = keyterms                     # the owner's names, fetched from the core for the recogniser
        return {"text": self.heard, "model": "fake-stt", "ms": 1, "language": language}

    async def close(self) -> None:
        pass


@dataclasses.dataclass
class Rig:
    http: httpx.AsyncClient
    channel: WhatsAppChannel
    graph: Graph
    model: FakeGenai
    seller: str
    phone: str          # digits only, the way WhatsApp spells a sender

    async def webhook(self, payload: dict[str, Any], secret: str = SECRET) -> httpx.Response:
        body = json.dumps(payload).encode()
        signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        response = await self.http.post("/webhook", content=body, headers={"x-hub-signature-256": signature})
        await self.channel.idle()
        return response

    def incoming(self, sender: str | None = None, number_id: str = NUMBER_ID, **message: Any) -> dict[str, Any]:
        message = {"from": sender or self.phone, "id": "wamid." + secrets.token_hex(8), "timestamp": "1762300000", **message}
        return {"object": "whatsapp_business_account", "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp", "metadata": {"phone_number_id": number_id}, "messages": [message]}}]}]}

    def text(self, body: str, **kwargs: Any) -> dict[str, Any]:
        return self.incoming(type="text", text={"body": body}, **kwargs)


@pytest_asyncio.fixture(loop_scope="session")
async def rig(app, brain):
    settings = dataclasses.replace(
        app.settings, whatsapp_token="token-for-tests", whatsapp_phone_number_id=NUMBER_ID,
        whatsapp_app_secret=SECRET, whatsapp_verify_token=VERIFY, whatsapp_template=None)
    phone = "9198" + "".join(secrets.choice("0123456789") for _ in range(8))
    seller = (await brain.call("seller_create", {"phone": "+" + phone, "display_name": "Sai",
                                                 "business_name": "Sai Pickles", "language": "te"}))["seller_id"]
    graph, model = Graph(), FakeGenai([])
    channel = WhatsAppChannel(settings, brain=brain, genai_client=model, speech=FakeSpeech(),
                              transport=httpx.MockTransport(graph))
    await channel.start()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=channel.app()), base_url="http://wa") as http:
        yield Rig(http, channel, graph, model, seller, phone)
    await channel.stop()
    await purge_seller(app, seller)


async def test_meta_can_verify_the_webhook_and_nobody_else_can(rig):
    ok = await rig.http.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": VERIFY, "hub.challenge": "12345"})
    assert ok.status_code == 200 and ok.text == "12345"
    bad = await rig.http.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "guess", "hub.challenge": "1"})
    assert bad.status_code == 403


async def test_a_body_not_signed_by_meta_is_refused(rig):
    rig.model.models.script += [say("should never be used")]
    assert (await rig.webhook(rig.text("hello"), secret="someone-elses-secret")).status_code == 403
    assert (await rig.http.post("/webhook", json=rig.text("hello"))).status_code == 403     # no signature at all
    assert rig.graph.sent == [] and len(rig.model.models.script) == 1
    rig.model.models.script.clear()


async def test_the_owner_writes_and_gets_the_reply_on_their_number(rig):
    rig.model.models.script += [say("Namaste Sai garu, cheppandi.")]
    response = await rig.webhook(rig.text("hello"))
    assert response.status_code == 200 and response.json()["accepted"] == 1
    [message] = rig.graph.messages
    assert message["to"] == rig.phone and message["type"] == "text"
    assert message["text"]["body"] == "Namaste Sai garu, cheppandi." and message["messaging_product"] == "whatsapp"
    assert any(m.get("status") == "read" for m in rig.graph.sent)        # blue ticks while it works


async def test_meta_delivering_the_same_message_twice_is_answered_once(rig):
    rig.model.models.script += [say("Okasari matrame.")]
    payload = rig.text("hello again")
    assert (await rig.webhook(payload)).json()["accepted"] == 1
    assert (await rig.webhook(payload)).json()["accepted"] == 0
    assert len(rig.graph.messages) == 1


async def test_only_a_registered_owner_is_answered(rig):
    rig.model.models.script += [say("should never be used")]
    await rig.webhook(rig.text("hi, do you sell pickles?", sender="919000000001"))        # a stranger
    await rig.webhook(rig.text("hello", number_id="999"))                                  # another number's webhook
    assert rig.graph.sent == [] and len(rig.model.models.script) == 1
    rig.model.models.script.clear()


async def test_a_question_arrives_with_buttons_and_a_tap_answers_it(rig, brain):
    await brain.call("set_item", {"name": "Avakaya", "price_inr": 400, "unit": "kg"}, seller_id=rig.seller)
    rig.model.models.script += [
        use("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 80}], confidence=0.95),
        say("Lakshmi gariki 80 kg Avakaya, idi pedda order. Save cheyyana?")]
    await rig.webhook(rig.text("Lakshmi ki 80 kg avakaya kavali"))
    [asked] = rig.graph.messages
    assert asked["type"] == "interactive" and "Save cheyyana?" in asked["interactive"]["body"]["text"]
    yes, no = [b["reply"] for b in asked["interactive"]["action"]["buttons"]]
    assert yes["id"].startswith("c:") and yes["id"].endswith(":yes") and no["id"].endswith(":no")
    assert yes["title"] == "Avunu, save chey"                       # the owner's language, from the core

    rig.graph.sent.clear()
    await rig.webhook(rig.incoming(type="interactive", interactive={
        "type": "button_reply", "button_reply": {"id": yes["id"], "title": yes["title"]}}))
    [done] = rig.graph.messages
    assert done["text"]["body"].startswith("✓ ")
    plan = await brain.call("compute", {"kind": "orders"}, seller_id=rig.seller)
    assert len(plan["orders"]) == 1                                  # saved by the tap, with no model call
    assert rig.model.models.script == []


async def test_a_made_up_button_id_does_nothing(rig):
    await rig.webhook(rig.incoming(type="interactive", interactive={
        "type": "button_reply", "button_reply": {"id": "c:00000000:yes", "title": "Yes"}}))
    [reply] = rig.graph.messages
    assert not reply["text"]["body"].startswith("✓")
    await rig.webhook(rig.incoming(type="interactive", interactive={
        "type": "button_reply", "button_reply": {"id": "drop table", "title": "x"}}))
    assert len(rig.graph.messages) == 1                              # nothing more was sent


async def test_a_voice_note_is_heard_and_answered(rig):
    rig.model.models.script += [say("Lakshmi garini gurthu pettukunnanu.")]
    await rig.webhook(rig.incoming(type="audio", audio={"id": "VOICE1", "mime_type": "audio/ogg; codecs=opus", "voice": True}))
    [reply] = rig.graph.messages
    assert reply["text"]["body"] == "Lakshmi garini gurthu pettukunnanu."
    asked = rig.model.models.calls[-1]["contents"][0].parts[0].text
    assert FakeSpeech.heard in asked                                 # what was heard is what the model was given


async def test_a_message_it_cannot_read_gets_a_plain_answer(rig):
    await rig.webhook(rig.incoming(type="location", location={"latitude": 17.4, "longitude": 78.5}))
    assert "Text, voice note leda photo" in rig.graph.messages[0]["text"]["body"]
    rig.graph.sent.clear()
    await rig.webhook(rig.incoming(type="reaction", reaction={"emoji": "👍"}))
    assert rig.graph.sent == []


async def test_when_the_model_is_down_the_owner_is_still_answered(rig):
    await rig.webhook(rig.text("hello"))                             # the script is empty: the model call fails
    assert "busy" in rig.graph.messages[0]["text"]["body"]


async def test_a_flood_from_one_number_is_capped(rig, monkeypatch):
    monkeypatch.setattr(wa_app, "MAX_PER_MINUTE", 2)
    rig.channel._recent.clear()
    rig.model.models.script += [say("okati"), say("rendu"), say("should never be used")]
    for n in range(3):
        await rig.webhook(rig.text(f"message {n}"))
    assert len(rig.graph.messages) == 2 and len(rig.model.models.script) == 1
    rig.model.models.script.clear()
    rig.channel._recent.clear()


async def test_a_reminder_reaches_the_phone_with_buttons_that_work(rig, brain):
    made = await brain.call("schedule_commitment", {"kind": "call", "title": "Ramesh ki call cheyali", "when": "repu"},
                            seller_id=rig.seller)
    sent = {"text": "Gurthu chestunnanu: Ramesh ki call cheyali", "commitment": made["reminder"]["id"],
            "buttons": [{"id": "done", "label": "Aipoyindi"}, {"id": "snooze", "label": "Repu gurthu chey"}]}
    assert (await rig.channel.push_reminder(rig.seller, sent))["sent"] is False   # has never written here
    rig.model.models.script += [say("Sare.")]
    await rig.webhook(rig.text("hello"))
    rig.graph.sent.clear()
    assert await rig.channel.push_reminder(rig.seller, sent) == {"sent": True, "as": "message"}   # wrote just now
    [message] = rig.graph.messages
    done = message["interactive"]["action"]["buttons"][0]["reply"]
    assert done["title"] == "Aipoyindi" and message["to"] == rig.phone
    rig.graph.sent.clear()
    await rig.webhook(rig.incoming(type="interactive", interactive={"type": "button_reply", "button_reply": done}))
    assert rig.graph.messages[0]["text"]["body"].startswith("✓ ")
    graph = await brain.call("inspect_graph", {}, seller_id=rig.seller)
    assert "Ramesh ki call cheyali" not in [c["title"] for c in graph["commitments"]]   # done, so no longer open


class Reach:
    """A core that only answers owner_reach, to try the cases time makes hard to stage."""

    def __init__(self, **reach: Any) -> None:
        self.reach = {"status": "ok", "phone": "919812345678", "language": "te", **reach}

    async def call(self, tool: str, args: dict | None = None, **_: Any) -> dict[str, Any]:
        assert tool == "owner_reach"
        return self.reach


async def test_what_whatsapp_allows_outside_the_24_hours(rig, monkeypatch):
    late = Reach(whatsapp_last_in="2026-11-01T09:00:00+05:30", whatsapp_window_open=False)
    monkeypatch.setattr(rig.channel, "brain", late)
    assert (await rig.channel.push(rig.seller, "Ee roju 2 orders"))["sent"] is False     # no template: nothing goes
    assert rig.graph.sent == []
    with_template = dataclasses.replace(rig.channel.settings, whatsapp_template="daily_update")
    monkeypatch.setattr(rig.channel, "settings", with_template)
    monkeypatch.setattr(rig.channel.client, "settings", with_template)
    assert await rig.channel.push(rig.seller, "Ee roju 2 orders\nLakshmi ₹500 ivvali") == {"sent": True, "as": "template"}
    template = rig.graph.sent[0]["template"]
    assert template["name"] == "daily_update"
    assert template["components"][0]["parameters"][0]["text"] == "Ee roju 2 orders · Lakshmi ₹500 ivvali"
    rig.graph.sent.clear()
    monkeypatch.setattr(rig.channel, "brain", Reach(whatsapp_last_in=None, whatsapp_window_open=False))
    assert (await rig.channel.push(rig.seller, "hello"))["sent"] is False                # never wrote here: never messaged
    assert rig.graph.sent == []


def test_a_long_reply_is_cut_at_line_ends():
    text = "\n".join(f"line {n} " + "x" * 90 for n in range(100))
    parts = pieces(text)
    assert len(parts) > 1 and all(len(p) <= 4096 for p in parts)
    assert "\n".join(parts) == text


async def test_a_photo_sent_on_whatsapp_is_read_and_checked_before_saving(rig, monkeypatch):
    async def media(media_id: str) -> tuple[bytes, str]:
        assert media_id == "PHOTO1"
        return b"\xff\xd8\xff\xe0" + b"\x00" * 600, "image/jpeg"

    monkeypatch.setattr(rig.channel.client, "media", media)
    rig.model.models.plain += ["A supplier bill.\nRamesh Traders\nTotal 1200\nPaid"]
    rig.model.models.script += [
        use("record_money", direction="out", amount_inr=1200, counterparty="Ramesh Traders", counterparty_kind="shop",
            category="purchase", confidence=0.99),
        say("Ramesh Traders bill ₹1,200 chusanu. Save cheyyana?")]
    await rig.webhook(rig.incoming(type="image", image={"id": "PHOTO1", "mime_type": "image/jpeg", "caption": "ee bill kattanu"}))
    [asked] = rig.graph.messages
    assert asked["type"] == "interactive" and "₹1,200" in asked["interactive"]["body"]["text"]
    first = rig.model.models.calls[-2]["contents"][0]
    assert first.parts[0].inline_data.mime_type == "image/jpeg" and "ee bill kattanu" in first.parts[1].text


async def test_something_to_forward_arrives_as_a_message_of_its_own(rig, brain):
    await brain.call("remember_entity", {"kind": "customer", "name": "Lakshmi", "phone": "9812345678"}, seller_id=rig.seller)
    rig.model.models.script += [
        use("share_message", to="Lakshmi", text="Lakshmi garu, mee order ready ga undi."),
        say("Lakshmi gariki message ready, forward cheyandi.")]
    await rig.webhook(rig.text("Lakshmi ki order ready ani message rayi"))
    said, draft, link = [m["text"]["body"] for m in rig.graph.messages]
    assert said == "Lakshmi gariki message ready, forward cheyandi."
    assert draft == "Lakshmi garu, mee order ready ga undi."               # exactly what the customer should get
    assert link.startswith("Lakshmi: https://wa.me/919812345678?text=")


async def test_a_web_answer_on_whatsapp_names_its_sources(rig):
    await rig.channel._answer(rig.phone, {
        "reply": "GST limit goods ki ₹40 lakh (web search).",
        "sources": {"links": [{"title": "taxguru.in", "url": "https://redirect.example/1"}],
                    "searched": ["gst limit goods india"]}})
    body = rig.graph.messages[0]["text"]["body"]
    assert body.startswith("GST limit goods ki ₹40 lakh") and "🔎 taxguru.in" in body
    assert body.endswith("https://www.google.com/search?q=gst%20limit%20goods%20india")
