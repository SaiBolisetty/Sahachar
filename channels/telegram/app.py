"""The Telegram channel: the owner talks to the assistant from Telegram, the same way as on WhatsApp.

It is one more MCP client of the core. Telegram names a person by an account, not a phone number,
so the first time an owner writes, the bot asks them to tap "share my number". Telegram only lets
that button share the person's own number, and the channel checks the shared contact is the
sender's own. If the number belongs to a registered owner, the chat is tied to that business.
Nobody else is ever answered beyond that one request.

  POST /telegram/webhook   on the owner's app, when it has an https address (production)
  getUpdates polling       when it has none (a laptop), so a test bot works with no public address

Unlike WhatsApp there is no 24-hour window and no template: a linked owner can always be sent
their reminders and the morning brief.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException, Request

from mcp_server.config import Settings, get_settings
from mcp_server.state import make_chat_client

from ..agent import Agent
from ..brain_client import Brain
from ..speech import Speech
from ..whatsapp.app import CANNOT_READ, HEARD_NOTHING, MAX_PER_MINUTE, TROUBLE, said
from .client import MEDIA_LIMIT, Telegram, TelegramError

logger = logging.getLogger("channels")

WEBHOOK_PATH = "/telegram/webhook"

# Before the chat is tied to a business nobody knows the owner's language, so all three are said.
WELCOME = ("నమస్తే! ఇది సహచర్. మీ వ్యాపారంతో కలపడానికి కింద ఉన్న బటన్ నొక్కి మీ నంబర్ పంపండి.\n"
           "नमस्ते! यह सहचर है। अपने व्यापार से जोड़ने के लिए नीचे का बटन दबाकर अपना नंबर भेजिए।\n"
           "Namaste! This is Sahachar. Tap the button below to share your number and connect your business.")
SHARE_LABEL = "📱 Share my number · నంబర్ పంపండి"
NOT_OWN = ("కింద ఉన్న బటన్‌తోనే పంపండి, అది మీ సొంత నంబర్ పంపుతుంది.\n"
           "नीचे के बटन से ही भेजिए, वह आपका अपना नंबर भेजता है।\n"
           "Please use the button below. It shares your own number.")
NOT_REGISTERED = ("ఈ నంబర్ ఇంకా సహచర్‌లో లేదు. చేరడానికి: {url}\n"
                  "यह नंबर अभी सहचर पर नहीं है। जुड़ने के लिए: {url}\n"
                  "This number isn't set up on Sahachar yet. To join: {url}")
LINKED = {
    "te": "కలిపాను: {business}. ఇప్పుడు ఇక్కడే మాట్లాడండి లేదా టైప్ చేయండి. వాయిస్ నోట్, ఫోటో కూడా పంపొచ్చు. ఆపాలంటే /stop.",
    "hi": "जुड़ गया: {business}। अब यहीं बोलिए या लिखिए। वॉइस नोट और फोटो भी भेज सकते हैं। बंद करने के लिए /stop।",
    "en": "Connected: {business}. Talk or type here. Voice notes and photos work too. To disconnect, send /stop.",
}
ALREADY = {
    "te": "ఈ చాట్ {business}తో కలిసే ఉంది. చెప్పండి, ఏం చేయాలి?",
    "hi": "यह चैट {business} से जुड़ी है। बताइए, क्या करना है?",
    "en": "This chat is connected to {business}. What would you like to do?",
}
STOPPED = {
    "te": "ఈ చాట్‌ని మీ వ్యాపారం నుంచి తీసేశాను. మళ్ళీ కలపాలంటే /start పంపండి.",
    "hi": "यह चैट आपके व्यापार से हटा दी। फिर से जोड़ने के लिए /start भेजिए।",
    "en": "This chat is disconnected from your business. Send /start to connect again.",
}
LINK_TRIES_PER_HOUR = 6


class TelegramChannel:
    def __init__(self, settings: Settings | None = None, *, brain: Brain | None = None,
                 genai_client: Any | None = None, speech: Any | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings or get_settings()
        self._given = (brain, genai_client, speech)
        self._transport = transport
        self.client = Telegram(self.settings, transport)
        self.brain: Brain | None = None
        self.agent: Agent | None = None
        self.speech: Any = None
        self.username: str | None = None
        self._owns_brain = False
        self._started = asyncio.Event()
        self._tasks: set[asyncio.Future] = set()
        self._locks: dict[str, asyncio.Lock] = {}
        self._handled: OrderedDict[int, None] = OrderedDict()   # update ids: a webhook can be delivered twice
        self._recent: dict[int, deque[float]] = {}
        self._link_tries: dict[int, deque[float]] = {}
        self._terms: dict[str, tuple[float, list[str]]] = {}

    # ----- lifecycle --------------------------------------------------------

    async def start(self) -> None:
        brain, genai_client, speech = self._given
        if self.client.closed:                       # started again after a failure
            self.client = Telegram(self.settings, self._transport)
        self._owns_brain = brain is None
        self.brain = brain or Brain(
            url=self.settings.brain_url or f"http://{self.settings.mcp_host}:{self.settings.mcp_port}/mcp",
            token=self.settings.mcp_service_token)
        if self._owns_brain:
            await self.brain.start()
        try:
            genai_client = genai_client or make_chat_client(self.settings)
        except Exception:  # noqa: BLE001
            logger.exception("the chat model client could not be created")
        self.agent = Agent(self.settings, self.brain, genai_client)
        self.speech = speech or Speech(self.settings)
        self._started.set()

    async def stop(self) -> None:
        self._started.clear()
        await self.idle(5.0)
        await self.client.close()
        if self.speech is not None and hasattr(self.speech, "close"):
            await self.speech.close()
        if self._owns_brain and self.brain is not None:
            await self.brain.stop()

    def webhook_url(self) -> str | None:
        """Where Telegram should send updates, or None to fetch them by polling."""
        mode = self.settings.telegram_mode
        base = (self.settings.owner_url or self.settings.public_url or "").rstrip("/")
        if mode == "polling":
            return None
        if base.startswith("https://"):
            return base + WEBHOOK_PATH
        if mode == "webhook":
            logger.warning("TELEGRAM_MODE=webhook, but OWNER_URL is not an https address; polling instead")
        return None

    async def run_forever(self) -> None:
        """`run`, started again after anything goes wrong: Telegram being down must never take
        the owner's app down with it."""
        while True:
            try:
                await self.run()
                return
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("the Telegram channel stopped; starting it again in a minute")
                await asyncio.sleep(60)

    async def run(self) -> None:
        """The channel's whole life: connect, then either register the webhook and wait, or poll."""
        await self.start()
        try:
            try:
                self.username = (await self.client.me()).get("username")
                await self.client.call("setMyCommands", commands=[
                    {"command": "start", "description": "Connect your business"},
                    {"command": "stop", "description": "Disconnect this chat"}])
            except TelegramError as e:
                logger.warning("Telegram: %s", e)
            url = self.webhook_url()
            if url:
                await self.client.set_webhook(url)
                logger.info("Telegram     @%s, updates by webhook at %s", self.username or "?", WEBHOOK_PATH)
                await asyncio.Event().wait()
            else:
                await self.client.delete_webhook()
                logger.info("Telegram     @%s, fetching updates by polling", self.username or "?")
                await self.poll()
        finally:
            await self.stop()

    async def poll(self) -> None:
        offset: int | None = None
        pause = 1.0
        while True:
            try:
                updates = await self.client.updates(offset)
                pause = 1.0
            except TelegramError as e:
                logger.warning("Telegram polling: %s; trying again in %.0fs", e, pause)
                await asyncio.sleep(pause)
                pause = min(pause * 2, 60.0)
                continue
            for update in updates:
                offset = max(offset or 0, int(update.get("update_id") or 0) + 1)
                self.receive(update)

    def _spawn(self, work: Awaitable[Any]) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def idle(self, timeout: float = 30.0) -> None:
        while pending := [t for t in self._tasks if not t.done()]:
            _, waiting = await asyncio.wait(pending, timeout=timeout)
            if waiting:
                return

    # ----- incoming ---------------------------------------------------------

    def receive(self, update: dict[str, Any]) -> bool:
        """Take one update. It is answered in the background, so Telegram gets its 200 at once."""
        update_id = update.get("update_id")
        if not isinstance(update_id, int) or update_id in self._handled:
            return False
        self._handled[update_id] = None
        while len(self._handled) > 5000:
            self._handled.popitem(last=False)
        if update.get("message"):
            self._spawn(self._message(update["message"]))
        elif update.get("callback_query"):
            self._spawn(self._callback(update["callback_query"]))
        else:
            return False
        return True

    def _too_many(self, table: dict[int, deque[float]], chat_id: int, limit: int, window: float) -> bool:
        now = time.monotonic()
        recent = table.setdefault(chat_id, deque())
        while recent and now - recent[0] > window:
            recent.popleft()
        recent.append(now)
        return len(recent) > limit

    async def _owner(self, chat_id: int) -> dict[str, Any] | None:
        found = await self.brain.call("seller_by_telegram", {"chat_id": chat_id})
        return found["seller"] if found.get("status") == "ok" else None

    async def _message(self, message: dict[str, Any]) -> None:
        assert self.brain is not None and self.agent is not None
        chat, sender = message.get("chat") or {}, message.get("from") or {}
        if chat.get("type") != "private" or sender.get("is_bot"):
            return                       # groups and other bots: never
        chat_id = int(chat["id"])
        try:
            owner = await self._owner(chat_id)
        except Exception:  # noqa: BLE001
            logger.exception("could not look up the sender of a Telegram message")
            return
        text = str(message.get("text") or "").strip()
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        if owner is None:
            await self._stranger(chat_id, sender, message)
            return
        seller_id, language = owner["id"], owner.get("primary_language") or "en"
        if command == "/stop":
            await self.brain.call("telegram_unlink", {"chat_id": chat_id})
            await self.client.send_plain(chat_id, said(STOPPED, language))
            return
        if command in ("/start", "/help"):
            await self.client.send_plain(chat_id, said(ALREADY, language).format(business=owner["business_name"]))
            return
        if message.get("contact"):
            return
        if self._too_many(self._recent, chat_id, MAX_PER_MINUTE, 60):
            logger.warning("Telegram: more than %s messages a minute for business %s; dropped one",
                           MAX_PER_MINUTE, seller_id[:8])
            return
        async with self._locks.setdefault(seller_id, asyncio.Lock()):    # one turn at a time per business
            await self.client.typing(chat_id, "record_voice" if message.get("voice") else "typing")
            try:
                result = await self._turn(seller_id, language, message)
                if result is not None:
                    await self._answer(chat_id, result)
            except Exception:  # noqa: BLE001
                logger.exception("a Telegram turn failed for business %s", seller_id[:8])
                try:
                    await self.client.send_text(chat_id, said(TROUBLE, language))
                except Exception:  # noqa: BLE001
                    logger.exception("and the apology could not be sent either")

    async def _stranger(self, chat_id: int, sender: dict[str, Any], message: dict[str, Any]) -> None:
        """Someone whose chat is not tied to a business: they may link it by sharing their own
        number, and nothing else. No model is called and nothing is written down."""
        contact = message.get("contact")
        if not contact:
            await self.client.ask_for_number(chat_id, WELCOME, SHARE_LABEL)
            return
        if self._too_many(self._link_tries, chat_id, LINK_TRIES_PER_HOUR, 3600):
            return
        if contact.get("user_id") != sender.get("id") or not contact.get("phone_number"):
            # A contact card forwarded from someone else's phone book is not proof of anything.
            await self.client.ask_for_number(chat_id, NOT_OWN, SHARE_LABEL)
            return
        linked = await self.brain.call("telegram_link", {"chat_id": chat_id, "phone": str(contact["phone_number"])})
        if linked.get("status") != "done":
            base = (self.settings.public_url or self.settings.owner_url or "").rstrip("/")
            logger.info("Telegram: a number that is not a registered owner tried to link; refused")
            await self.client.send_plain(chat_id, NOT_REGISTERED.format(url=(base + "/#join") if base else "sahachar"))
            return
        seller = linked["seller"]
        logger.info("Telegram chat linked to business %s", seller["id"][:8])
        await self.client.send_plain(chat_id, said(LINKED, seller.get("primary_language") or "en")
                                     .format(business=seller["business_name"]))

    async def _speech_terms(self, seller_id: str) -> list[str]:
        cached = self._terms.get(seller_id)
        if cached and time.monotonic() - cached[0] < 300:
            return cached[1]
        try:
            found = list((await self.brain.call("speech_terms", {}, seller_id=seller_id)).get("terms") or [])
        except Exception:  # noqa: BLE001
            logger.exception("speech terms could not be fetched")
            found = cached[1] if cached else []
        self._terms[seller_id] = (time.monotonic(), found)
        return found

    async def _turn(self, seller_id: str, language: str, message: dict[str, Any]) -> dict[str, Any] | None:
        run = self.agent.run_turn
        if message.get("text"):
            text = str(message["text"]).strip()
            return await run(seller_id, text[:4000], channel="telegram") if text else None
        sound = message.get("voice") or message.get("audio")
        if sound:
            if int(sound.get("file_size") or 0) > MEDIA_LIMIT:
                return {"reply": said(CANNOT_READ, language)}
            data = await self.client.media(str(sound["file_id"]))
            mime = str(sound.get("mime_type") or "audio/ogg")
            name = "voice.ogg" if "ogg" in mime else "voice." + (mime.split("/")[-1] or "audio")
            heard = await self.speech.transcribe(data, name, mime, language, keyterms=await self._speech_terms(seller_id))
            if not heard.get("text"):
                return {"reply": said(HEARD_NOTHING, language)}
            return await run(seller_id, heard["text"], channel="telegram", stt=heard)
        picture = self._picture(message)
        if picture:
            file_id, mime = picture
            data = await self.client.media(file_id)
            return await run(seller_id, str(message.get("caption") or "").strip()[:2000], channel="telegram",
                             image=(data, mime))
        if message.get("sticker") or message.get("new_chat_members") or message.get("pinned_message"):
            return None
        return {"reply": said(CANNOT_READ, language)}

    @staticmethod
    def _picture(message: dict[str, Any]) -> tuple[str, str] | None:
        """A photo (the largest size that is not too big), or an image sent as a file."""
        sizes = [p for p in message.get("photo") or [] if int(p.get("file_size") or 0) <= MEDIA_LIMIT]
        if sizes:
            best = max(sizes, key=lambda p: int(p.get("width") or 0) * int(p.get("height") or 0))
            return str(best["file_id"]), "image/jpeg"
        doc = message.get("document") or {}
        mime = str(doc.get("mime_type") or "")
        if mime.startswith("image/") and int(doc.get("file_size") or 0) <= MEDIA_LIMIT:
            return str(doc["file_id"]), mime
        return None

    async def _callback(self, query: dict[str, Any]) -> None:
        """A button tap is a turn too: logged and traced, with no model call. The data on the
        button says what it answers; the business comes from the chat it was tapped in, so a
        made-up button can never reach another business."""
        assert self.brain is not None
        chat_id = int(((query.get("message") or {}).get("chat") or {}).get("id") or 0)
        owner = await self._owner(chat_id) if chat_id else None
        if owner is None:
            await self.client.answer_tap(str(query.get("id")))
            return
        seller_id = owner["id"]
        kind, _, rest = str(query.get("data") or "").partition(":")
        ref, _, choice = rest.rpartition(":")
        if kind == "c" and choice in ("yes", "no"):
            tool, args = "confirm", {"proposal_id": ref, "answer": choice}
        elif kind == "r" and choice in ("done", "snooze"):
            tool, args = "update_commitment", {"commitment": ref, "confidence": 1.0,
                                               **({"status": "done"} if choice == "done" else {"snooze": "tomorrow"})}
        else:
            await self.client.answer_tap(str(query.get("id")))
            return
        label = next((b.get("text") for row in ((query.get("message") or {}).get("reply_markup") or {})
                      .get("inline_keyboard") or [] for b in row if b.get("callback_data") == query.get("data")), choice)
        async with self._locks.setdefault(seller_id, asyncio.Lock()):
            bind = {"seller_id": seller_id, "channel": "telegram", "thread_key": f"telegram:{seller_id}"}
            started = time.perf_counter()
            begin = await self.brain.call("turn_begin", {"text": f"({label})"}, **bind)
            result = await self.brain.call(tool, args, turn_id=begin["turn_id"], **bind)
            reply = ("✓ " + (result.get("summary") or "Done.")) if result.get("status") == "done" else \
                "; ".join(result.get("problems") or ["That did not work."])
            await self.brain.call("turn_end", {"turn_id": begin["turn_id"], "reply": reply,
                                               "ms": int((time.perf_counter() - started) * 1000)}, **bind)
        await self.client.answer_tap(str(query.get("id")))
        message_id = (query.get("message") or {}).get("message_id")
        if message_id:                   # the buttons go once used, so the same answer is not given twice
            try:
                await self.client.call("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id,
                                       reply_markup={"inline_keyboard": []})
            except TelegramError:
                pass
        await self.client.send_text(chat_id, reply)

    # ----- outgoing ---------------------------------------------------------

    async def _answer(self, chat_id: int, result: dict[str, Any]) -> None:
        reply = result.get("reply") or ""
        sources = result.get("sources") or {}
        if reply and sources.get("links"):
            reply += "\n\n🔎 " + ", ".join(link["title"] for link in sources["links"][:4])
            if sources.get("searched"):
                reply += "\nhttps://www.google.com/search?q=" + quote(sources["searched"][0], safe="")
        questions = result.get("confirmations") or []
        if not questions:
            if reply:
                await self.client.send_text(chat_id, reply)
            # Something to forward goes as a message of its own, so the owner can forward exactly that.
            # When the customer's number is known, a link that opens their WhatsApp chat follows.
            for share in result.get("shares") or []:
                await self.client.send_text(chat_id, share["text"] + (f"\n{share['page']}" if share.get("page") else ""))
                if share.get("phone"):
                    await self.client.send_text(chat_id, f"{share['to']}: {share['link']}")
            return
        for n, q in enumerate(questions):
            labels = {o["id"]: o["label"] for o in q.get("options") or []}
            await self.client.send_buttons(chat_id, reply if n == 0 else q["question"], [
                {"id": f"c:{q['proposal_id']}:yes", "title": labels.get("yes", "Yes")},
                {"id": f"c:{q['proposal_id']}:no", "title": labels.get("no", "No")}])

    async def push(self, seller_id: str, text: str, buttons: list[dict[str, str]] | None = None) -> dict[str, Any]:
        """Send the owner something they did not just ask for: a reminder, the morning brief."""
        if not self.client.ready or self.brain is None:
            return {"sent": False, "reason": "Telegram is not configured"}
        chat_id = (await self.brain.call("owner_reach", {}, seller_id=seller_id)).get("telegram_chat_id")
        if not chat_id:
            return {"sent": False, "reason": "this owner has not connected Telegram"}
        if buttons:
            await self.client.send_buttons(int(chat_id), text, buttons)
        else:
            await self.client.send_text(int(chat_id), text)
        return {"sent": True, "as": "message"}

    async def notify(self, seller_id: str, sent: dict[str, Any]) -> dict[str, Any]:
        """What the scheduler hands over: a reminder (with its buttons) or the morning brief."""
        if sent.get("commitment"):
            labels = {b["id"]: b["label"] for b in sent.get("buttons") or []}
            return await self.push(seller_id, sent["text"], [
                {"id": f"r:{sent['commitment']}:done", "title": labels.get("done", "Done")},
                {"id": f"r:{sent['commitment']}:snooze", "title": labels.get("snooze", "Tomorrow")}])
        return await self.push(seller_id, sent["text"])

    # ----- the webhook, on whichever app is public ---------------------------

    def mount(self, app: FastAPI) -> None:
        @app.post(WEBHOOK_PATH, include_in_schema=False)
        async def telegram_webhook(request: Request) -> dict[str, Any]:
            if not self.client.from_telegram(request.headers.get("x-telegram-bot-api-secret-token")):
                raise HTTPException(403, "not from Telegram")
            if not self._started.is_set():
                raise HTTPException(503, "starting")             # Telegram tries again
            body = await request.body()
            if len(body) > 1_000_000:
                raise HTTPException(413, "too large")
            try:
                update = json.loads(body)
            except ValueError as e:
                raise HTTPException(400, "not JSON") from e
            return {"ok": True, "accepted": self.receive(update if isinstance(update, dict) else {})}


def notify_all(*senders: Any) -> Any:
    """One `notify` for the scheduler that tells every channel that is running. A channel that
    fails does not stop the others."""
    live = [s for s in senders if s is not None]
    if not live:
        return None

    async def notify(seller_id: str, sent: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for send in live:
            name = type(getattr(send, "__self__", send)).__name__.replace("Channel", "").lower() or "channel"
            try:
                out[name] = await send(seller_id, sent)
            except Exception as e:  # noqa: BLE001
                logger.exception("could not reach the owner by %s", name)
                out[name] = {"sent": False, "reason": type(e).__name__}
        return out

    return notify
