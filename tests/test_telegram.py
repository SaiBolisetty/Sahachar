"""The Telegram channel against a stand-in for the Bot API, a scripted model and a fake speech
service. Everything except Telegram's own servers is real: the webhook on the owner's app, the
secret check, the linking by the owner's own number, the core, the database."""
from __future__ import annotations

import dataclasses
import json
import secrets
from itertools import count
from typing import Any

import httpx
import pytest
import pytest_asyncio

from channels.telegram import app as tg_app
from channels.telegram.app import TelegramChannel, notify_all
from channels.telegram.client import webhook_secret
from channels.web.app import create_app
from tests.conftest import purge_seller
from tests.fakes import FakeGenai, say, use

pytestmark = pytest.mark.asyncio(loop_scope="session")
TOKEN = "123456:token-for-tests"
CHAT = 7000000000 + secrets.randbelow(99999999)      # the owner's private chat
OTHER = CHAT + 1                                     # somebody else
UPDATE = count(1000 + secrets.randbelow(10**6))


class BotApi:
    """Telegram's side: remembers what the channel sent, and serves one voice note and one photo."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.files = {"VOICE1": ("voice/file_1.oga", b"OggS" + b"\x00" * 4000),
                      "PHOTO1": ("photos/file_2.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 600)}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith(f"/file/bot{TOKEN}/"):
            for name, data in self.files.values():
                if path.endswith(name):
                    return httpx.Response(200, content=data)
            return httpx.Response(404)
        assert path.startswith(f"/bot{TOKEN}/"), path
        method = path.rsplit("/", 1)[1]
        body = json.loads(request.content or b"{}")
        self.calls.append((method, body))
        if method == "getFile":
            name, data = self.files[body["file_id"]]
            return httpx.Response(200, json={"ok": True, "result": {"file_id": body["file_id"], "file_path": name,
                                                                      "file_size": len(data)}})
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 1, "is_bot": True, "username": "sahachar_test_bot"}})
        if method == "sendMessage":
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
        return httpx.Response(200, json={"ok": True, "result": True})

    @property
    def sent(self) -> list[dict[str, Any]]:
        return [body for method, body in self.calls if method == "sendMessage"]

    def texts(self) -> list[str]:
        return [m["text"] for m in self.sent]

    def clear(self) -> None:
        self.calls.clear()


class FakeSpeech:
    heard = "Lakshmi ane customer undi"

    async def transcribe(self, audio: bytes, filename: str, content_type: str, language: str | None = None,
                         seconds: float | None = None, keyterms: list[str] | None = None) -> dict[str, Any]:
        assert audio.startswith(b"OggS") and content_type.startswith("audio/ogg")
        return {"text": self.heard, "model": "fake-stt", "ms": 1, "language": language}

    async def close(self) -> None:
        pass


@dataclasses.dataclass
class Rig:
    http: httpx.AsyncClient
    channel: TelegramChannel
    api: BotApi
    model: FakeGenai
    seller: str
    phone: str

    async def webhook(self, update: dict[str, Any], secret: str | None = None) -> httpx.Response:
        secret = webhook_secret(self.channel.settings) if secret is None else secret
        response = await self.http.post("/telegram/webhook", json=update,
                                        headers={"x-telegram-bot-api-secret-token": secret} if secret else {})
        await self.channel.idle()
        return response

    def message(self, chat: int = CHAT, sender: int | None = None, **fields: Any) -> dict[str, Any]:
        sender = chat if sender is None else sender
        return {"update_id": next(UPDATE), "message": {
            "message_id": next(UPDATE), "date": 1762300000, "chat": {"id": chat, "type": "private"},
            "from": {"id": sender, "is_bot": False, "first_name": "Sai"}, **fields}}

    def text(self, body: str, **kwargs: Any) -> dict[str, Any]:
        return self.message(text=body, **kwargs)

    def contact(self, phone: str, chat: int = CHAT, user_id: int | None = None) -> dict[str, Any]:
        return self.message(chat=chat, contact={"phone_number": phone, "first_name": "Sai",
                                                "user_id": chat if user_id is None else user_id})

    def tap(self, data: str, chat: int = CHAT, label: str = "Yes") -> dict[str, Any]:
        return {"update_id": next(UPDATE), "callback_query": {
            "id": str(next(UPDATE)), "from": {"id": chat, "is_bot": False}, "data": data,
            "message": {"message_id": 9, "chat": {"id": chat, "type": "private"},
                        "reply_markup": {"inline_keyboard": [[{"text": label, "callback_data": data}]]}}}}

    async def link(self) -> None:
        await self.webhook(self.contact("+" + self.phone))
        self.api.clear()


@pytest_asyncio.fixture(loop_scope="session")
async def rig(app, brain):
    settings = dataclasses.replace(app.settings, telegram_bot_token=TOKEN, telegram_webhook_secret=None,
                                   telegram_api_base="https://tg.example")
    phone = "9197" + "".join(secrets.choice("0123456789") for _ in range(8))
    seller = (await brain.call("seller_create", {"phone": "+" + phone, "display_name": "Sai",
                                                 "business_name": "Sai Pickles", "language": "te"}))["seller_id"]
    api, model = BotApi(), FakeGenai([])
    channel = TelegramChannel(settings, brain=brain, genai_client=model, speech=FakeSpeech(),
                              transport=httpx.MockTransport(api))
    await channel.start()
    web = create_app(settings, brain, genai_client=FakeGenai([]), run_worker=False, mode="owner")
    channel.mount(web)
    async with web.router.lifespan_context(web):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://owner") as http:
            yield Rig(http, channel, api, model, seller, phone)
    await channel.stop()
    async with app.db.admin_tx() as conn:
        await conn.execute("update sellers set telegram_chat_id = null where telegram_chat_id in ($1, $2)", CHAT, OTHER)
    await purge_seller(app, seller)


async def test_only_telegram_can_call_the_webhook(rig):
    rig.model.models.script += [say("should never be used")]
    assert (await rig.webhook(rig.text("hello"), secret="guess")).status_code == 403
    assert (await rig.webhook(rig.text("hello"), secret="")).status_code == 403          # no header at all
    assert rig.api.calls == [] and len(rig.model.models.script) == 1
    rig.model.models.script.clear()


async def test_a_stranger_is_asked_for_their_number_and_nothing_else(rig):
    rig.model.models.script += [say("should never be used")]
    response = await rig.webhook(rig.text("hi, do you sell pickles?", chat=OTHER))
    assert response.status_code == 200 and response.json()["accepted"] is True
    [asked] = rig.api.sent
    assert asked["chat_id"] == OTHER and "Share" in asked["reply_markup"]["keyboard"][0][0]["text"]
    assert asked["reply_markup"]["keyboard"][0][0]["request_contact"] is True
    assert len(rig.model.models.script) == 1                       # no model saw a stranger's words
    rig.model.models.script.clear()


async def test_someone_elses_contact_card_does_not_link(rig, app):
    await rig.webhook(rig.contact("+" + rig.phone, chat=OTHER, user_id=CHAT))            # the owner's card, forwarded
    assert "own number" in rig.api.texts()[-1]
    async with app.db.admin_tx() as conn:
        assert await conn.fetchval("select telegram_chat_id from sellers where id = $1", rig.seller) is None


async def test_a_number_that_is_not_an_owner_is_told_how_to_join(rig, app):
    await rig.webhook(rig.contact("+919000000001", chat=OTHER))
    assert "isn't set up on Sahachar" in rig.api.texts()[-1]
    async with app.db.admin_tx() as conn:
        assert await conn.fetchval("select count(*) from sellers where telegram_chat_id = $1", OTHER) == 0


async def test_the_owner_links_by_sharing_their_own_number_then_talks(rig, app):
    await rig.webhook(rig.contact("+" + rig.phone))
    linked = rig.api.texts()[-1]
    assert "Sai Pickles" in linked and "/stop" in linked
    assert rig.api.sent[-1]["reply_markup"] == {"remove_keyboard": True}
    async with app.db.admin_tx() as conn:
        assert await conn.fetchval("select telegram_chat_id from sellers where id = $1", rig.seller) == CHAT
    rig.api.clear()
    rig.model.models.script += [say("Namaste Sai garu, cheppandi.")]
    await rig.webhook(rig.text("hello"))
    assert rig.api.texts() == ["Namaste Sai garu, cheppandi."]
    assert ("sendChatAction", {"chat_id": CHAT, "action": "typing"}) in rig.api.calls
    async with app.db.seller_tx(rig.seller) as conn:
        assert await conn.fetchval("select count(*) from events where kind = 'message_in' and channel = 'telegram'") == 1


async def test_telegram_delivering_the_same_update_twice_is_answered_once(rig):
    await rig.link()
    rig.model.models.script += [say("Okasari matrame.")]
    update = rig.text("hello again")
    assert (await rig.webhook(update)).json()["accepted"] is True
    assert (await rig.webhook(update)).json()["accepted"] is False
    assert rig.api.texts() == ["Okasari matrame."]


async def test_groups_and_bots_are_never_answered(rig):
    await rig.link()
    group = rig.text("hello")
    group["message"]["chat"]["type"] = "group"
    bot = rig.text("hello")
    bot["message"]["from"]["is_bot"] = True
    await rig.webhook(group)
    await rig.webhook(bot)
    assert rig.api.calls == []


async def test_a_question_arrives_with_buttons_and_a_tap_answers_it(rig, brain):
    await rig.link()
    await brain.call("set_item", {"name": "Avakaya", "price_inr": 400, "unit": "kg"}, seller_id=rig.seller)
    rig.model.models.script += [
        use("record_order", customer="Lakshmi", lines=[{"item": "Avakaya", "qty": 80}], confidence=0.95),
        say("Lakshmi gariki 80 kg Avakaya, idi pedda order. Save cheyyana?")]
    await rig.webhook(rig.text("Lakshmi ki 80 kg avakaya kavali"))
    [asked] = rig.api.sent
    assert "Save cheyyana?" in asked["text"]
    yes, no = asked["reply_markup"]["inline_keyboard"][0]
    assert yes["callback_data"].startswith("c:") and yes["callback_data"].endswith(":yes") and no["callback_data"].endswith(":no")
    assert yes["text"] == "Avunu, save chey" and len(yes["callback_data"].encode()) <= 64

    rig.api.clear()
    await rig.webhook(rig.tap(yes["callback_data"], label=yes["text"]))
    assert rig.api.texts()[-1].startswith("✓ ")
    methods = [m for m, _ in rig.api.calls]
    assert "answerCallbackQuery" in methods and "editMessageReplyMarkup" in methods   # the buttons go once used
    plan = await brain.call("compute", {"kind": "orders"}, seller_id=rig.seller)
    assert len(plan["orders"]) == 1                                  # saved by the tap, with no model call
    assert rig.model.models.script == []


async def test_a_tap_from_another_chat_or_a_made_up_button_does_nothing(rig):
    await rig.link()
    await rig.webhook(rig.tap("c:00000000-0000-0000-0000-000000000000:yes", chat=OTHER))
    assert rig.api.sent == []                                        # not this chat's business: only the tap is acknowledged
    await rig.webhook(rig.tap("drop table"))
    assert rig.api.sent == []


async def test_a_voice_note_is_heard_and_answered(rig):
    await rig.link()
    rig.model.models.script += [say("Lakshmi garini gurthu pettukunnanu.")]
    await rig.webhook(rig.message(voice={"file_id": "VOICE1", "duration": 3, "mime_type": "audio/ogg", "file_size": 4004}))
    assert rig.api.texts() == ["Lakshmi garini gurthu pettukunnanu."]
    asked = rig.model.models.calls[-1]["contents"][0].parts[0].text
    assert FakeSpeech.heard in asked


async def test_a_photo_is_read_and_checked_before_saving(rig):
    await rig.link()
    rig.model.models.plain += ["A supplier bill.\nRamesh Traders\nTotal 1200\nPaid"]
    rig.model.models.script += [
        use("record_money", direction="out", amount_inr=1200, counterparty="Ramesh Traders", counterparty_kind="shop",
            category="purchase", confidence=0.99),
        say("Ramesh Traders bill ₹1,200 chusanu. Save cheyyana?")]
    await rig.webhook(rig.message(caption="ee bill kattanu", photo=[
        {"file_id": "SMALL", "width": 90, "height": 90, "file_size": 900},
        {"file_id": "PHOTO1", "width": 1280, "height": 960, "file_size": 604}]))
    [asked] = rig.api.sent
    assert "₹1,200" in asked["text"] and asked["reply_markup"]["inline_keyboard"]
    assert ("getFile", {"file_id": "PHOTO1"}) in rig.api.calls           # the largest size, not the thumbnail
    first = rig.model.models.calls[-2]["contents"][0]
    assert first.parts[0].inline_data.mime_type == "image/jpeg" and "ee bill kattanu" in first.parts[1].text


async def test_a_message_it_cannot_read_gets_a_plain_answer(rig):
    await rig.link()
    await rig.webhook(rig.message(location={"latitude": 17.4, "longitude": 78.5}))
    assert "Text, voice note leda photo" in rig.api.texts()[0]
    rig.api.clear()
    await rig.webhook(rig.message(sticker={"file_id": "S1"}))
    assert rig.api.sent == []


async def test_something_to_forward_arrives_as_a_message_of_its_own(rig, brain):
    await rig.link()
    await brain.call("remember_entity", {"kind": "customer", "name": "Lakshmi", "phone": "9812345678"}, seller_id=rig.seller)
    rig.model.models.script += [
        use("share_message", to="Lakshmi", text="Lakshmi garu, mee order ready ga undi."),
        say("Lakshmi gariki message ready, forward cheyandi.")]
    await rig.webhook(rig.text("Lakshmi ki order ready ani message rayi"))
    said, draft, link = rig.api.texts()
    assert said == "Lakshmi gariki message ready, forward cheyandi."
    assert draft == "Lakshmi garu, mee order ready ga undi."
    assert link.startswith("Lakshmi: https://wa.me/919812345678?text=")


async def test_a_reminder_reaches_telegram_any_time_with_buttons_that_work(rig, brain, app):
    async with app.db.admin_tx() as conn:
        await conn.execute("update sellers set telegram_chat_id = null where id = $1", rig.seller)
    made = await brain.call("schedule_commitment", {"kind": "call", "title": "Ramesh ki call cheyali", "when": "repu"},
                            seller_id=rig.seller)
    sent = {"text": "Gurthu chestunnanu: Ramesh ki call cheyali", "commitment": made["reminder"]["id"],
            "buttons": [{"id": "done", "label": "Aipoyindi"}, {"id": "snooze", "label": "Repu gurthu chey"}]}
    assert (await rig.channel.notify(rig.seller, sent))["sent"] is False          # not connected: nothing goes
    await rig.link()
    assert await rig.channel.notify(rig.seller, sent) == {"sent": True, "as": "message"}   # no 24-hour rule here
    [message] = rig.api.sent
    done = message["reply_markup"]["inline_keyboard"][0][0]
    assert done["text"] == "Aipoyindi" and message["chat_id"] == CHAT
    rig.api.clear()
    await rig.webhook(rig.tap(done["callback_data"], label=done["text"]))
    assert rig.api.texts()[-1].startswith("✓ ")
    graph = await brain.call("inspect_graph", {}, seller_id=rig.seller)
    assert "Ramesh ki call cheyali" not in [c["title"] for c in graph["commitments"]]


async def test_stop_disconnects_and_the_chat_is_a_stranger_again(rig, app):
    await rig.link()
    rig.model.models.script += [say("should never be used")]
    await rig.webhook(rig.text("/stop"))
    assert "/start" in rig.api.texts()[-1]
    async with app.db.admin_tx() as conn:
        assert await conn.fetchval("select telegram_chat_id from sellers where id = $1", rig.seller) is None
    rig.api.clear()
    await rig.webhook(rig.text("hello"))
    assert rig.api.sent[0]["reply_markup"]["keyboard"][0][0]["request_contact"] is True
    rig.model.models.script.clear()


async def test_a_flood_from_one_chat_is_capped(rig, monkeypatch):
    await rig.link()
    monkeypatch.setattr(tg_app, "MAX_PER_MINUTE", 2)
    rig.channel._recent.clear()
    rig.model.models.script += [say("okati"), say("rendu"), say("should never be used")]
    for n in range(3):
        await rig.webhook(rig.text(f"message {n}"))
    assert rig.api.texts() == ["okati", "rendu"] and len(rig.model.models.script) == 1
    rig.model.models.script.clear()
    rig.channel._recent.clear()


async def test_webhook_on_https_polling_on_a_laptop(app):
    def channel(**changes: Any) -> TelegramChannel:
        return TelegramChannel(dataclasses.replace(app.settings, telegram_bot_token=TOKEN, **changes))

    assert channel(owner_url="https://shop.example", telegram_mode="auto").webhook_url() == "https://shop.example/telegram/webhook"
    assert channel(owner_url="http://127.0.0.1:8630", public_url=None, telegram_mode="auto").webhook_url() is None
    assert channel(owner_url="https://shop.example", telegram_mode="polling").webhook_url() is None


async def test_one_failing_channel_does_not_stop_the_others():
    told: list[str] = []

    class Broken:
        async def notify(self, seller_id: str, sent: dict[str, Any]) -> dict[str, Any]:
            raise RuntimeError("down")

    class Fine:
        async def notify(self, seller_id: str, sent: dict[str, Any]) -> dict[str, Any]:
            told.append(seller_id)
            return {"sent": True}

    out = await notify_all(Broken().notify, None, Fine().notify)("s1", {"text": "hi"})
    assert told == ["s1"] and out["broken"]["sent"] is False and out["fine"] == {"sent": True}
    assert notify_all(None, None) is None
